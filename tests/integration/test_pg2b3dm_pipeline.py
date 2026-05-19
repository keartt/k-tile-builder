"""Phase 5 3D Tiles (pg2b3dm) 파이프라인 통합 스모크.

Docker daemon / PostgreSQL (SFCGAL) / pg2b3dm 이미지가 모두 가용한 경우에만 실행된다.
미가용 시 자동 skip — Phase 4 mago 통합 테스트 패턴을 그대로 따른다.

흐름:
1. 4 폴리곤 GeoJSON (EPSG:4326, HEIGHT 컬럼) → `worker.runner.build_tile`
   ('3dtiles_pg2b3dm') 호출
2. 산출물 디렉토리에 ``tileset.json`` + ``content/*.glb`` 1개 이상 존재 확인
   (pg2b3dm 2.27 + `--use_implicit_tiling=true` 기본 — `_workspace/infra_phase5_notes.md` §5)
3. buildings_3d 테이블에 해당 tileset_id row 가 보존되어 있는지 확인 (pg2b3dm 가
   읽은 뒤 worker 가 stage 테이블만 DROP, buildings_3d row 는 후속 빌드 캐시로 유지)
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
GEOJSON_FIXTURE = (
    PROJECT_ROOT / "tests" / "fixtures" / "3dtiles_pg2b3dm" / "sample_buildings.geojson"
)
SMOKE_OUT = PROJECT_ROOT / "storage" / "tiles" / "_pytest_pg2b3dm"


# ---------------------------------------------------------------------------
# 가용성 체크 — Docker / PostgreSQL / SFCGAL
# ---------------------------------------------------------------------------


def _docker_available() -> bool:
    try:
        subprocess.run(
            ["docker", "info"],
            capture_output=True,
            timeout=3,
            check=True,
        )
        return True
    except Exception:  # noqa: BLE001
        return False


def _db_with_sfcgal_available() -> bool:
    """``backend.config.settings.database_url`` 로 접속해 SFCGAL ``ST_Extrude`` 가
    정의되어 있는지 확인. 어떤 단계에서 실패하든 False."""
    try:
        from backend.config import settings

        from worker.pg2b3dm import _open_psycopg2_connection

        conn = _open_psycopg2_connection(settings.database_url)
    except Exception:  # noqa: BLE001 — psycopg2 미설치 / DB 다운 / 인증 실패 등
        return False

    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM pg_proc WHERE proname = 'st_extrude' LIMIT 1"
            )
            row = cur.fetchone()
        return row is not None
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# 통합 스모크
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _docker_available(), reason="docker not available")
@pytest.mark.skipif(
    not _db_with_sfcgal_available(),
    reason="host DB unreachable or SFCGAL ST_Extrude missing",
)
def test_pg2b3dm_build_geojson_smoke() -> None:
    """4 폴리곤 GeoJSON → pg2b3dm 3D Tiles 빌드 + tileset.json/.glb 검증."""
    if not GEOJSON_FIXTURE.exists():
        pytest.skip(f"missing geojson fixture: {GEOJSON_FIXTURE}")

    if SMOKE_OUT.exists():
        shutil.rmtree(SMOKE_OUT)

    from backend.config import settings

    from worker.pg2b3dm import _open_psycopg2_connection
    from worker.runner import build_tile

    ts_id = uuid4()

    # buildings_3d.tileset_id 가 tilesets.id 를 FK 로 참조하므로 사전에 row 가 있어야
    # 함. 실제 빌드 흐름에서는 backend 가 upload 시점에 row 를 만든 뒤 worker 를
    # 호출하지만, 본 단위 통합 테스트는 worker 만 직접 호출하므로 fixture 단계에서
    # 동등한 row 를 직접 만든다.
    fixture_conn = _open_psycopg2_connection(settings.database_url)
    try:
        with fixture_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO tilesets (id, name, tile_type, status) "
                "VALUES (%s::uuid, %s, %s, %s)",
                (str(ts_id), f"_pytest_pg2b3dm_{ts_id.hex[:8]}", "3dtiles_pg2b3dm", "building"),
            )
        fixture_conn.commit()
    finally:
        try:
            fixture_conn.close()
        except Exception:  # noqa: BLE001
            pass

    result = build_tile(
        tileset_id=ts_id,
        tile_type="3dtiles_pg2b3dm",
        source_file_path=GEOJSON_FIXTURE,
        output_path=SMOKE_OUT,
        source_crs="EPSG:4326",
        params={
            "height_column": "HEIGHT",
            "height_scale": 1.0,
            "height_default": 5.0,
        },
    )

    if result.status != "done":
        # 정리 — 실패해도 fixture tileset row 는 제거 후 fail
        _delete_fixture_tileset(ts_id)
        pytest.fail(
            f"pg2b3dm build failed: {result.error_message}\n"
            f"log tail:\n{result.log}"
        )

    # 산출물 — tileset.json + 적어도 1개의 .b3dm
    tileset_json = SMOKE_OUT / "tileset.json"
    assert tileset_json.exists(), "tileset.json must exist after pg2b3dm build"
    payload = json.loads(tileset_json.read_text(encoding="utf-8"))
    assert "root" in payload
    assert "boundingVolume" in payload["root"]

    # pg2b3dm 2.27 + `--use_implicit_tiling=true` 기본 → `content/*.glb` 출력.
    # `.b3dm` 이 아니라 `.glb` 임에 주의 (3D Tiles 1.1 implicit tiling).
    glbs = list(SMOKE_OUT.rglob("*.glb"))
    assert len(glbs) >= 1, f"no .glb files produced under {SMOKE_OUT}"
    # implicit tiling 기본 활성 — subtree 메타데이터 파일도 함께 떨어진다.
    subtrees = list(SMOKE_OUT.rglob("*.subtree"))
    assert len(subtrees) >= 1, f"no .subtree files produced under {SMOKE_OUT}"

    # buildings_3d 의 해당 tileset_id row 가 4개 INSERT 되었는지 (4 폴리곤)
    conn = _open_psycopg2_connection(settings.database_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM buildings_3d WHERE tileset_id = %s::uuid",
                (str(ts_id),),
            )
            (cnt,) = cur.fetchone()
        assert cnt == 4, (
            f"expected 4 extruded rows for tileset_id={ts_id}, got {cnt}"
        )

        # stage 테이블이 정리되었는지 — pg2b3dm_stage_* 패턴이 남아 있지 않아야 함.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM pg_tables WHERE tablename LIKE 'pg2b3dm_stage_%'"
            )
            (stage_cnt,) = cur.fetchone()
        assert stage_cnt == 0, (
            f"stage table not cleaned up, found {stage_cnt} pg2b3dm_stage_* tables"
        )

        # 테스트 후 정리 — buildings_3d row 제거 (tileset row 는 CASCADE 로 함께 제거)
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM buildings_3d WHERE tileset_id = %s::uuid",
                (str(ts_id),),
            )
        conn.commit()
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    # fixture tileset row 정리
    _delete_fixture_tileset(ts_id)

    # 파일 정리
    if SMOKE_OUT.exists():
        shutil.rmtree(SMOKE_OUT, ignore_errors=True)


def _delete_fixture_tileset(ts_id) -> None:
    """테스트 fixture 로 만든 tilesets row 정리 (buildings_3d 는 CASCADE)."""
    from backend.config import settings

    from worker.pg2b3dm import _open_psycopg2_connection

    try:
        conn = _open_psycopg2_connection(settings.database_url)
    except Exception:  # noqa: BLE001
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM tilesets WHERE id = %s::uuid", (str(ts_id),)
            )
        conn.commit()
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
