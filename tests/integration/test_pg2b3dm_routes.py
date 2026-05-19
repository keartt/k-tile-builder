"""Phase 5 — pg2b3dm 파이프라인 API 라우터 정합 검증.

본 테스트는 **라우터/스키마/DB 정합** 만 검증한다 — worker 의 실제 pg2b3dm 빌드
(SHP→PostGIS→ST_Extrude→pg2b3dm Docker 호출) 는 stub 으로 차단한다. worker 영역은
별도 `tests/integration/test_pg2b3dm_pipeline.py` (worker-engineer 담당) 에서 다룬다.

검증 대상 (contract §11):
1. `POST /api/tilesets/upload` 가 `tile_type=3dtiles_pg2b3dm` 을 수용 → 202 + DB row 생성.
2. 응답의 `viewer_url_template` 이 `/tiles/{id}/tileset.json` 으로 채워짐 (mago 와 동일).
3. `build_params` (height_column/scale/default/altitude_column) 가 DB 에 보존되고
   응답에 그대로 반영됨 — pg2b3dm worker 가 SQL ST_Extrude 단계에서 동일 의미로 해석.
4. `DELETE /api/tilesets/{id}` 시 `buildings_3d` 의 동일 tileset_id row 가 CASCADE 로 함께 삭제됨.

전제:
- conda env ``k_tile_builder``
- PostgreSQL + PostGIS 가용 (alembic head 적용)
- worker.runner.build_tile 은 stub 으로 차단 — 실제 Docker/pg2b3dm 호출 X
"""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text


PROJECT_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# build_tile stub — BackgroundTasks 시점에 실제 pg2b3dm Docker 호출 막기.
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
    """worker.runner.build_tile 을 stub 으로 교체. backend.services.queue 가
    함수 내부 import 로 가져오므로 모듈 속성 패치로 충분히 가로챈다."""
    import worker.runner as runner_mod

    monkeypatch.setattr(runner_mod, "build_tile", _build_tile_stub)
    yield


def _cleanup_sources(tileset_id: str) -> None:
    from backend.config import settings

    target = settings.sources_dir / tileset_id
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


def _cleanup_tiles(tileset_id: str) -> None:
    from backend.config import settings

    target = settings.tiles_dir / tileset_id
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


# ---------------------------------------------------------------------------
# 1) 라우터가 3dtiles_pg2b3dm tile_type 을 수용 + viewer_url_template 자동 채움.
# ---------------------------------------------------------------------------


def test_upload_accepts_pg2b3dm_tile_type(
    client: TestClient, stub_worker
) -> None:
    """`tile_type=3dtiles_pg2b3dm` + 더미 .geojson → 202 + DB row + viewer_url_template."""
    # 더미 GeoJSON (실 빌드 안 함 — stub 차단).
    geojson_bytes = (
        b'{"type":"FeatureCollection","features":['
        b'{"type":"Feature","properties":{"HEIGHT":12.0},'
        b'"geometry":{"type":"Polygon","coordinates":[[[126.96,37.56],'
        b'[126.965,37.56],[126.965,37.565],[126.96,37.565],[126.96,37.56]]]}}'
        b']}'
    )

    r = client.post(
        "/api/tilesets/upload",
        data={
            "name": "pg2b3dm-route-test",
            "tile_type": "3dtiles_pg2b3dm",
            "source_crs": "EPSG:4326",
        },
        files={
            "file": ("sample_buildings.geojson", geojson_bytes, "application/geo+json"),
        },
    )
    assert r.status_code == 202, r.text
    body = r.json()

    tileset_id = body["id"]
    try:
        assert body["tile_type"] == "3dtiles_pg2b3dm"
        # contract §6: 3dtiles_pg2b3dm 의 viewer URL 은 mago 와 동일하게 tileset.json.
        assert body["viewer_url_template"] == f"/tiles/{tileset_id}/tileset.json", body
        # 업로드 직후 status 는 pending (BackgroundTasks 큐만 등록된 상태) 또는
        # stub 이 이미 실행되어 done 일 수도 있음 — 둘 다 허용.
        assert body["status"] in ("pending", "building", "done"), body
    finally:
        client.delete(f"/api/tilesets/{tileset_id}")
        _cleanup_sources(tileset_id)
        _cleanup_tiles(tileset_id)


# ---------------------------------------------------------------------------
# 2) build_params 가 DB 에 보존되고 응답에 반영됨 (mago 와 동일 키, pg2b3dm 도 동일 의미).
# ---------------------------------------------------------------------------


def test_upload_pg2b3dm_preserves_build_params(
    client: TestClient, stub_worker
) -> None:
    """pg2b3dm + build_params(height_column/scale/default/altitude_column) → DB 보존 확인."""
    geojson_bytes = (
        b'{"type":"FeatureCollection","features":['
        b'{"type":"Feature","properties":{"HEIGHT":12.0,"ALT":5.0},'
        b'"geometry":{"type":"Polygon","coordinates":[[[126.96,37.56],'
        b'[126.965,37.56],[126.965,37.565],[126.96,37.565],[126.96,37.56]]]}}'
        b']}'
    )

    build_params_json = (
        '{"height_column":"HEIGHT","height_scale":3.0,'
        '"height_default":4.0,"altitude_column":"ALT"}'
    )

    r = client.post(
        "/api/tilesets/upload",
        data={
            "name": "pg2b3dm-build-params",
            "tile_type": "3dtiles_pg2b3dm",
            "source_crs": "EPSG:4326",
            "build_params": build_params_json,
        },
        files={
            "file": ("sample_buildings.geojson", geojson_bytes, "application/geo+json"),
        },
    )
    assert r.status_code == 202, r.text
    body = r.json()

    tileset_id = body["id"]
    expected = {
        "height_column": "HEIGHT",
        "height_scale": 3.0,
        "height_default": 4.0,
        "altitude_column": "ALT",
    }
    try:
        assert body.get("build_params") == expected, body.get("build_params")

        # /api/tilesets/{id} GET 으로도 동일 값 조회 가능.
        get_r = client.get(f"/api/tilesets/{tileset_id}")
        assert get_r.status_code == 200, get_r.text
        assert get_r.json().get("build_params") == expected
    finally:
        client.delete(f"/api/tilesets/{tileset_id}")
        _cleanup_sources(tileset_id)
        _cleanup_tiles(tileset_id)


# ---------------------------------------------------------------------------
# 3) DELETE 시 buildings_3d CASCADE 검증.
# ---------------------------------------------------------------------------


def test_delete_pg2b3dm_cascades_buildings_3d(
    client: TestClient, stub_worker
) -> None:
    """동일 tileset_id 로 buildings_3d 에 INSERT 한 row 가 DELETE 시 함께 사라져야 한다.

    contract §11 — pg2b3dm 파이프라인은 SHP→PostGIS 단계에서 `buildings_3d` 테이블에
    피처별 row 를 적재한다. tileset 삭제 시 ondelete=CASCADE 로 자동 정리되어야 한다.
    """
    from backend.db.session import SessionLocal

    geojson_bytes = (
        b'{"type":"FeatureCollection","features":['
        b'{"type":"Feature","properties":{"HEIGHT":12.0},'
        b'"geometry":{"type":"Polygon","coordinates":[[[126.96,37.56],'
        b'[126.965,37.56],[126.965,37.565],[126.96,37.565],[126.96,37.56]]]}}'
        b']}'
    )

    # 1) tileset row 생성 (pg2b3dm).
    r = client.post(
        "/api/tilesets/upload",
        data={
            "name": "pg2b3dm-cascade-test",
            "tile_type": "3dtiles_pg2b3dm",
            "source_crs": "EPSG:4326",
        },
        files={
            "file": ("sample_buildings.geojson", geojson_bytes, "application/geo+json"),
        },
    )
    assert r.status_code == 202, r.text
    tileset_id = r.json()["id"]
    tileset_uuid = uuid.UUID(tileset_id)

    # 2) buildings_3d 에 더미 row 2건 INSERT (실 PolyhedralSurfaceZ 빌드는 생략 —
    #    geom 컬럼은 nullable 이므로 NULL 로 두고 attributes 만 채운다).
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO buildings_3d (tileset_id, attributes) "
                "VALUES (:tid, CAST(:attrs AS jsonb))"
            ),
            {"tid": str(tileset_uuid), "attrs": '{"HEIGHT": 12.0}'},
        )
        db.execute(
            text(
                "INSERT INTO buildings_3d (tileset_id, attributes) "
                "VALUES (:tid, CAST(:attrs AS jsonb))"
            ),
            {"tid": str(tileset_uuid), "attrs": '{"HEIGHT": 8.0}'},
        )
        db.commit()

        # 사전 검증 — 정확히 2건 보임.
        pre = db.execute(
            text(
                "SELECT COUNT(*) FROM buildings_3d WHERE tileset_id = :tid"
            ),
            {"tid": str(tileset_uuid)},
        ).scalar_one()
        assert pre == 2, f"expected 2 buildings_3d rows pre-delete, got {pre}"
    finally:
        db.close()

    # 3) tileset 삭제.
    del_r = client.delete(f"/api/tilesets/{tileset_id}")
    assert del_r.status_code == 204, del_r.text

    # 4) CASCADE 동작 검증 — buildings_3d 의 동일 tileset_id row 가 모두 사라져야 한다.
    db = SessionLocal()
    try:
        post = db.execute(
            text(
                "SELECT COUNT(*) FROM buildings_3d WHERE tileset_id = :tid"
            ),
            {"tid": str(tileset_uuid)},
        ).scalar_one()
        assert post == 0, (
            f"buildings_3d rows NOT cascade-deleted: still {post} row(s) for "
            f"tileset {tileset_uuid}"
        )
    finally:
        db.close()

    # 파일시스템 정리 (DELETE 가 best-effort 로 처리하지만 sources 는 라우터 후 cleanup).
    _cleanup_sources(tileset_id)
    _cleanup_tiles(tileset_id)
