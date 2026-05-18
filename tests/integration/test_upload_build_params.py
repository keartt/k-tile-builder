"""Phase 4 보강 — POST /api/tilesets/upload 의 inspect_token + build_params.

전제:
- conda env ``k_tile_builder``
- PostgreSQL + PostGIS 가용 (alembic head 적용)
- worker.runner.build_tile 은 stub 으로 차단 — 실제 Docker 빌드 X
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


PROJECT_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# build_tile stub — BackgroundTasks 시점에 실제 mago Docker 호출 막기.
# ---------------------------------------------------------------------------


def _build_tile_stub(*args, **kwargs):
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
    import worker.runner as runner_mod

    monkeypatch.setattr(runner_mod, "build_tile", _build_tile_stub)
    yield


def _cleanup_sources(tileset_id: str) -> None:
    from backend.config import settings

    target = settings.sources_dir / tileset_id
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


def _cleanup_inspect_tmp(token: str) -> None:
    from backend.config import settings

    target = settings.inspect_tmp_dir / token
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


# ---------------------------------------------------------------------------
# inspect_token + build_params 정상 흐름.
# ---------------------------------------------------------------------------


def test_upload_with_inspect_token_persists_build_params(
    client: TestClient, sample_shp_zip_bytes: bytes, stub_worker
) -> None:
    """inspect → token + build_params 로 upload → DB 에 build_params 보존."""
    from backend.config import settings

    # 1) inspect 토큰 발급.
    r = client.post(
        "/api/tilesets/inspect",
        files={"file": ("sample_buildings.zip", sample_shp_zip_bytes, "application/zip")},
    )
    assert r.status_code == 200, r.text
    token = r.json()["inspect_token"]

    build_params_json = (
        '{"height_column":"HEIGHT","height_scale":1.5,"height_default":3.0}'
    )

    # 2) upload — inspect_token + build_params 로.
    r2 = client.post(
        "/api/tilesets/upload",
        data={
            "name": "build-params-test",
            "tile_type": "3dtiles_mago",
            "source_crs": "EPSG:4326",
            "inspect_token": token,
            "build_params": build_params_json,
        },
    )
    assert r2.status_code == 202, r2.text
    body = r2.json()

    tileset_id = body["id"]
    try:
        # 응답에 build_params 가 그대로 보여야 함.
        assert body.get("build_params") == {
            "height_column": "HEIGHT",
            "height_scale": 1.5,
            "height_default": 3.0,
        }, body.get("build_params")

        # 정식 위치(sources/{id}/) 로 디렉토리가 이동했는지.
        src_dir = settings.sources_dir / tileset_id
        assert src_dir.is_dir(), src_dir
        shp_files = list(src_dir.rglob("*.shp"))
        assert len(shp_files) == 1, shp_files

        # inspect_tmp 의 token 디렉토리는 사라져야 함 (move).
        assert not (settings.inspect_tmp_dir / token).exists()

        # /api/tilesets/{id} 로도 동일 build_params 조회 가능.
        get_r = client.get(f"/api/tilesets/{tileset_id}")
        assert get_r.status_code == 200
        assert get_r.json().get("build_params") == {
            "height_column": "HEIGHT",
            "height_scale": 1.5,
            "height_default": 3.0,
        }
    finally:
        client.delete(f"/api/tilesets/{tileset_id}")
        _cleanup_sources(tileset_id)
        _cleanup_inspect_tmp(token)


# ---------------------------------------------------------------------------
# 만료된 토큰 → 400.
# ---------------------------------------------------------------------------


def test_upload_with_missing_inspect_token_returns_400(
    client: TestClient, stub_worker
) -> None:
    """존재하지 않는 토큰으로 upload 호출 → 400."""
    r = client.post(
        "/api/tilesets/upload",
        data={
            "name": "missing-token",
            "tile_type": "3dtiles_mago",
            "source_crs": "EPSG:4326",
            "inspect_token": "00000000-0000-0000-0000-000000000000",
        },
    )
    assert r.status_code == 400, r.text
    detail = r.json().get("detail", "")
    assert "inspect_token" in detail.lower(), detail


# ---------------------------------------------------------------------------
# file 도 inspect_token 도 없음 → 400.
# ---------------------------------------------------------------------------


def test_upload_without_file_or_token_returns_400(
    client: TestClient, stub_worker
) -> None:
    r = client.post(
        "/api/tilesets/upload",
        data={
            "name": "no-input",
            "tile_type": "wmts",
            "source_crs": "EPSG:5186",
        },
    )
    assert r.status_code == 400, r.text
    detail = r.json().get("detail", "")
    assert (
        "file or inspect_token required" in detail.lower()
        or "file missing" in detail.lower()
    ), detail


# ---------------------------------------------------------------------------
# 잘못된 JSON build_params → 400.
# ---------------------------------------------------------------------------


def test_upload_with_invalid_build_params_json_returns_400(
    client: TestClient, sample_shp_zip_bytes: bytes, stub_worker
) -> None:
    """build_params 가 JSON 파싱 실패하는 문자열 → 400, DB row 없음."""
    files = {
        "file": ("sample_buildings.zip", sample_shp_zip_bytes, "application/zip"),
    }
    r = client.post(
        "/api/tilesets/upload",
        data={
            "name": "invalid-params",
            "tile_type": "3dtiles_mago",
            "source_crs": "EPSG:5186",
            "build_params": "{not valid json",
        },
        files=files,
    )
    assert r.status_code == 400, r.text
    detail = r.json().get("detail", "")
    assert "build_params" in detail.lower(), detail
    assert "json" in detail.lower() or "invalid" in detail.lower(), detail
