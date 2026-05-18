"""Phase 4 보강 — SHP + build_params (height_column/scale/default) 통합.

3개 케이스:
1. SHP + height_column 흐름이 GeoJSON pre-process → mago 호출 → tileset.json 까지
   정상 통과 (Docker daemon + mago 이미지 미가용 시 skip).
2. height_column 미존재 → BuildResult(status="failed", error_message 친화적).
   Docker 무관 — pre-process 단계에서 실패한다.
3. height_scale=2.0 / height_default=10.0 시 변환된 GeoJSON 의 ``__effective_height``
   가 기대값과 일치. Docker 무관 — transform 함수만 검증해도 통과.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SMOKE_OUT_ROOT = PROJECT_ROOT / "storage" / "tiles"


# ---------------------------------------------------------------------------
# Docker 가용성 — test_mago_pipeline.py 와 동일 패턴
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


# ---------------------------------------------------------------------------
# 1) Docker 무관 — height_column 미존재 시 BuildResult(failed)
# ---------------------------------------------------------------------------


def test_mago_shp_missing_height_column_returns_failed(
    sample_buildings_shp: Path, tmp_path: Path
) -> None:
    """height_column 미존재 → mago 진입 없이 BuildResult(failed, friendly msg)."""
    from worker.runner import build_tile

    out_dir = tmp_path / "out_missing"
    result = build_tile(
        tileset_id="pytest-mago-missing-col",
        tile_type="3dtiles_mago",
        source_file_path=sample_buildings_shp,
        output_path=out_dir,
        source_crs="EPSG:4326",
        params={"height_column": "NONEXISTENT_COL"},
    )

    assert result.status == "failed"
    assert result.error_message is not None
    # backend 가 그대로 표시할 메시지 — 사용자에게 친화적인지 검증
    assert "NONEXISTENT_COL" in result.error_message
    assert "height_column" in result.error_message
    # mago 가 호출되었더라면 tileset.json 이 있을 텐데 없어야 한다.
    assert not (out_dir / "tileset.json").exists()


# ---------------------------------------------------------------------------
# 2) Docker 무관 — scale=2.0 / default=10 변환 결과 검증 (transform 함수 직결)
# ---------------------------------------------------------------------------


def test_mago_shp_height_scale_and_default_in_preprocessed_geojson(
    sample_buildings_shp_with_nulls: Path, tmp_path: Path
) -> None:
    """build_mago 가 mago 호출 직전 생성하는 ``_preprocessed/input.geojson`` 의
    ``__effective_height`` 값을 검증.

    Docker 가용 여부와 무관 — mago 가 없거나 실패해도 변환 GeoJSON 은 이미
    만들어진 상태이므로 그것만 검증하면 충분.
    """
    from worker.runner import build_tile
    from worker.services.shp_to_geojson import EFFECTIVE_HEIGHT_COLUMN

    out_dir = tmp_path / "out_scale_default"
    build_tile(
        tileset_id="pytest-mago-scale-default",
        tile_type="3dtiles_mago",
        source_file_path=sample_buildings_shp_with_nulls,
        output_path=out_dir,
        source_crs="EPSG:4326",
        params={
            "height_column": "HEIGHT_RAW",
            "height_scale": 2.0,
            "height_default": 10.0,
        },
    )
    # 결과 status 는 Docker 가용 여부에 따라 done/failed 둘 다 가능 — 검증 대상은
    # 변환 GeoJSON 자체.

    pre_geojson = out_dir / "_preprocessed" / "input.geojson"
    assert pre_geojson.exists(), (
        f"preprocessed geojson must exist at {pre_geojson}"
    )

    payload = json.loads(pre_geojson.read_text(encoding="utf-8"))
    features = payload["features"]
    assert len(features) == 4

    # HEIGHT_RAW = [12.0, None, 0.0, 30.0], scale=2.0, default=10 →
    # __effective_height = [24.0, 20.0, 20.0, 60.0]
    effective = [feat["properties"][EFFECTIVE_HEIGHT_COLUMN] for feat in features]
    assert effective[0] == pytest.approx(24.0)
    assert effective[1] == pytest.approx(20.0)
    assert effective[2] == pytest.approx(20.0)
    assert effective[3] == pytest.approx(60.0)


# ---------------------------------------------------------------------------
# 3) Docker 필요 — SHP + height_column 흐름 end-to-end
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _docker_available(), reason="docker not available")
def test_mago_shp_with_height_column_smoke(
    sample_buildings_shp: Path,
) -> None:
    """SHP + build_params 흐름이 GeoJSON pre-process → mago 호출 →
    tileset.json + .b3dm 생성까지 통과.
    """
    from worker.runner import build_tile
    from worker.services.shp_to_geojson import EFFECTIVE_HEIGHT_COLUMN

    smoke_out = SMOKE_OUT_ROOT / "_pytest_mago_shp_height"
    if smoke_out.exists():
        shutil.rmtree(smoke_out, ignore_errors=True)

    try:
        result = build_tile(
            tileset_id="pytest-mago-shp",
            tile_type="3dtiles_mago",
            source_file_path=sample_buildings_shp,
            output_path=smoke_out,
            source_crs="EPSG:4326",
            params={"height_column": "HEIGHT", "height_scale": 1.0},
        )

        if result.status != "done":
            pytest.fail(
                f"mago SHP build failed: {result.error_message}\n"
                f"log tail:\n{result.log}"
            )

        # pre-process 산출물 검증 — __effective_height 가 mago 에게 넘어갔어야 함
        pre_geojson = smoke_out / "_preprocessed" / "input.geojson"
        assert pre_geojson.exists()
        payload = json.loads(pre_geojson.read_text(encoding="utf-8"))
        for feat in payload["features"]:
            assert EFFECTIVE_HEIGHT_COLUMN in feat["properties"]

        # mago 산출물 검증
        tileset_json = smoke_out / "tileset.json"
        assert tileset_json.exists(), "tileset.json must exist after mago build"
        meta_payload = json.loads(tileset_json.read_text(encoding="utf-8"))
        assert "root" in meta_payload
        assert "boundingVolume" in meta_payload["root"]

        b3dms = list(smoke_out.rglob("*.b3dm"))
        assert len(b3dms) >= 1, f"no .b3dm files produced under {smoke_out}"
    finally:
        if smoke_out.exists():
            shutil.rmtree(smoke_out, ignore_errors=True)
