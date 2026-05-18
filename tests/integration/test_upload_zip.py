"""Phase 4 — POST /api/tilesets/upload 의 ZIP 자동 해제 동작.

전제:
- conda env ``k_tile_builder``
- PostgreSQL+PostGIS 가용 (alembic upgrade head 완료)
- worker 는 ``monkeypatch`` 로 차단 — 실제 mago Docker 호출 X

backend 측 zip 해제만 검증한다. SHP/glTF 파싱 의미는 worker 영역.
"""
from __future__ import annotations

import io
import shutil
import zipfile
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient


PROJECT_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# build_tile stub — worker 가 실제 빌드를 시도하지 못하게 차단.
# queue.run_build 내부에서 ``from worker.runner import build_tile`` 로 import 하므로
# worker.runner.build_tile 자체를 stub 으로 치환.
# ---------------------------------------------------------------------------


def _build_tile_stub(*args, **kwargs):
    """BackgroundTask 시점에 호출되어도 부작용 없는 done 결과 반환."""
    from worker.runner import BuildResult

    return BuildResult(
        status="done",
        bbox=None,
        zoom_min=None,
        zoom_max=None,
        log="stub: no real build",
        error_message=None,
    )


@pytest.fixture
def stub_worker(monkeypatch):
    """``worker.runner.build_tile`` 을 stub 으로 치환.

    queue.run_build 가 함수 내부에서 ``from worker.runner import build_tile`` 하므로
    ``worker.runner`` 모듈 attribute 를 패치하면 충분.
    """
    import worker.runner as runner_mod

    monkeypatch.setattr(runner_mod, "build_tile", _build_tile_stub)
    yield


# ---------------------------------------------------------------------------
# ZIP 합성 — 메모리에서 즉석 생성. 외부 fixture 파일 의존 제거.
# ---------------------------------------------------------------------------


def _inline_zip_fixture(members: dict[str, bytes]) -> bytes:
    """주어진 (relpath -> bytes) 매핑으로 zip 바이트를 생성."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _shp_zip_bytes() -> bytes:
    """`.shp + .shx + .dbf + .prj + .cpg` 5종 dummy 파일을 담은 zip.

    실제 shapefile 파싱은 worker 가 하므로 페이로드는 임의 바이트로 충분.
    backend 의 zip 해제 + primary 파일 선택 동작만 확인한다.
    """
    return _inline_zip_fixture(
        {
            "buildings.shp": b"SHPDUMMY\x00\x00",
            "buildings.shx": b"SHXDUMMY",
            "buildings.dbf": b"DBFDUMMY",
            "buildings.prj": b'PROJCS["dummy",GEOGCS["WGS 84"]]',
            "buildings.cpg": b"UTF-8",
        }
    )


def _traversal_zip_bytes() -> bytes:
    """`../evil.txt` 멤버를 포함한 path traversal zip — backend 가 거부해야 함."""
    return _inline_zip_fixture(
        {
            "buildings.shp": b"OK",
            "../evil.txt": b"PWNED",
        }
    )


# ---------------------------------------------------------------------------
# 테스트 본체
# ---------------------------------------------------------------------------


def _cleanup_sources(tileset_id: str) -> None:
    """테스트 종료 시 sources/{id}/ 정리 — 누적 방지."""
    from backend.config import settings

    target = settings.sources_dir / tileset_id
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


def test_upload_zip_extracts_shp_sidecars(client: TestClient, stub_worker) -> None:
    """SHP zip 업로드 → 5개 사이드카 풀려 있고 source_file_path 는 .shp."""
    from backend.config import settings

    zip_bytes = _shp_zip_bytes()
    files = {"file": ("buildings_shp.zip", zip_bytes, "application/zip")}
    data = {
        "name": "강남구_빌딩_LOD1",
        "tile_type": "3dtiles_mago",
        "source_crs": "EPSG:5186",
    }

    r = client.post("/api/tilesets/upload", data=data, files=files)
    assert r.status_code == 202, r.text
    body = r.json()

    tileset_id = body["id"]
    try:
        # primary 파일이 .shp 로 끝나야 함 (우선순위 1위).
        assert body["source_file_path"], "source_file_path missing"
        assert body["source_file_path"].lower().endswith(".shp"), body[
            "source_file_path"
        ]

        # 디스크 검증.
        src_dir = settings.sources_dir / tileset_id
        assert src_dir.exists(), src_dir

        # 원본 .zip 은 삭제되어야 함.
        zips = list(src_dir.rglob("*.zip"))
        assert zips == [], f"zip should be removed after extraction: {zips}"

        # SHP 사이드카 4종이 모두 존재 (.cpg 포함 시 5종이지만 최소 4종 확인).
        for ext in (".shp", ".shx", ".dbf", ".prj"):
            matches = list(src_dir.rglob(f"*{ext}"))
            assert matches, f"missing sidecar with ext {ext} in {src_dir}"

        # DB row — tile_type 정확히 저장 + status 는 pending/building/done 중 하나.
        # stub_worker 가 BackgroundTask 에서 done 으로 갱신할 수 있으므로 폭넓게 허용.
        assert body["tile_type"] == "3dtiles_mago"
        assert body["status"] in {"pending", "building", "done"}, body["status"]

        # DB 조회 — /api/tilesets/{id} 로도 동일 정보 가져올 수 있어야 한다.
        get_r = client.get(f"/api/tilesets/{tileset_id}")
        assert get_r.status_code == 200
        assert get_r.json()["source_file_path"].lower().endswith(".shp")
    finally:
        # 폴링/삭제 API 로 정리.
        client.delete(f"/api/tilesets/{tileset_id}")
        _cleanup_sources(tileset_id)


def test_upload_zip_rejects_path_traversal(client: TestClient, stub_worker) -> None:
    """`../evil.txt` 멤버 zip → 500 + sources/{id}/ 빈 상태."""
    from backend.config import settings

    zip_bytes = _traversal_zip_bytes()
    files = {"file": ("evil.zip", zip_bytes, "application/zip")}
    data = {
        "name": "evil",
        "tile_type": "3dtiles_mago",
        "source_crs": "EPSG:5186",
    }

    # 라우터는 OSError 를 잡아 sources/{id}/ 를 통째로 정리하고 500 응답.
    r = client.post("/api/tilesets/upload", data=data, files=files)
    assert r.status_code == 500, r.text
    detail = r.json().get("detail", "")
    assert "upload failed" in detail.lower(), detail
    assert "unsafe" in detail.lower() or "zip" in detail.lower(), detail

    # 어떤 id 가 만들어졌는지 응답에서 알 수 없으므로 sources/ 전체에 evil.txt 가
    # 새어 나오지 않았는지만 확인 — strongest 검사.
    leaked = list(settings.sources_dir.rglob("evil.txt"))
    assert leaked == [], f"evil.txt leaked outside dest: {leaked}"

    # parent escape 도 확인 (storage/ 상위로 빠지지 않았는지).
    storage_parent_leak = list(settings.storage_root.parent.glob("evil.txt"))
    assert storage_parent_leak == [], (
        f"evil.txt escaped to project root: {storage_parent_leak}"
    )
