"""Phase 4 3D Tiles (mago) 파이프라인 단위 + 통합 스모크.

단위 테스트(``extract_3dtiles_metadata``)는 외부 의존성 없이 동작 — Docker 미가용
환경에서도 통과해야 한다. ``test_mago_build_geojson_smoke`` 만 Docker daemon +
``gaia3d/mago-3d-tiler:latest`` 이미지가 있어야 실행되며, 미가용 시 자동 skip.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
GEOJSON_FIXTURE = (
    PROJECT_ROOT / "tests" / "fixtures" / "3dtiles_mago" / "sample_buildings.geojson"
)
SMOKE_OUT = PROJECT_ROOT / "storage" / "tiles" / "_pytest_mago"


# ---------------------------------------------------------------------------
# 단위 — extract_3dtiles_metadata
# ---------------------------------------------------------------------------


def test_mago_metadata_parses_region(tmp_path: Path) -> None:
    """region (radians) → degrees Polygon 변환이 위경도 범위 내인지 검증."""
    from worker.metadata import extract_3dtiles_metadata

    # 인천 부근 영역 — degrees: [126.9, 37.5, 127.0, 37.6] → radians 로 환산
    west_deg, south_deg = 126.9, 37.5
    east_deg, north_deg = 127.0, 37.6
    region = [
        math.radians(west_deg),
        math.radians(south_deg),
        math.radians(east_deg),
        math.radians(north_deg),
        0.0,
        50.0,
    ]
    tileset = {
        "asset": {"version": "1.0"},
        "geometricError": 100.0,
        "root": {
            "boundingVolume": {"region": region},
            "geometricError": 100.0,
        },
    }
    (tmp_path / "tileset.json").write_text(json.dumps(tileset), encoding="utf-8")

    meta = extract_3dtiles_metadata(tmp_path)

    assert meta["zoom_min"] is None
    assert meta["zoom_max"] is None
    bbox = meta["bbox"]
    assert bbox is not None
    assert bbox["type"] == "Polygon"

    ring = bbox["coordinates"][0]
    assert len(ring) == 5
    # closed ring
    assert ring[0] == ring[-1]

    xs = [pt[0] for pt in ring]
    ys = [pt[1] for pt in ring]
    west_actual, east_actual = min(xs), max(xs)
    south_actual, north_actual = min(ys), max(ys)

    assert math.isclose(west_actual, west_deg, abs_tol=1e-6)
    assert math.isclose(east_actual, east_deg, abs_tol=1e-6)
    assert math.isclose(south_actual, south_deg, abs_tol=1e-6)
    assert math.isclose(north_actual, north_deg, abs_tol=1e-6)


def test_mago_metadata_handles_missing_tileset_json(tmp_path: Path) -> None:
    """output_path 가 비어 있으면 모든 키 None."""
    from worker.metadata import extract_3dtiles_metadata

    meta = extract_3dtiles_metadata(tmp_path)
    assert meta == {"bbox": None, "zoom_min": None, "zoom_max": None}


def test_mago_metadata_handles_box_only(tmp_path: Path) -> None:
    """region 없이 box (ECEF) 만 있는 tileset.json → bbox None (zoom 도 None)."""
    from worker.metadata import extract_3dtiles_metadata

    tileset = {
        "asset": {"version": "1.0"},
        "geometricError": 100.0,
        "root": {
            "boundingVolume": {
                # ECEF 중심 + 3축. Phase 4 범위 밖이라 None 반환 기대.
                "box": [
                    -2706013.2, 4267354.0, 3892543.5,
                    50.0, 0.0, 0.0,
                    0.0, 50.0, 0.0,
                    0.0, 0.0, 30.0,
                ],
            },
            "geometricError": 100.0,
        },
    }
    (tmp_path / "tileset.json").write_text(json.dumps(tileset), encoding="utf-8")

    meta = extract_3dtiles_metadata(tmp_path)
    assert meta["bbox"] is None
    assert meta["zoom_min"] is None
    assert meta["zoom_max"] is None


# ---------------------------------------------------------------------------
# 통합 스모크 — Docker daemon + mago 이미지 가용 시에만 실행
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
    except Exception:  # noqa: BLE001 — daemon 미가용 / docker CLI 부재 모두 skip
        return False


@pytest.mark.skipif(not _docker_available(), reason="docker not available")
def test_mago_build_geojson_smoke() -> None:
    """합성 GeoJSON → mago 3D Tiles 빌드 → tileset.json + content 디렉토리 확인."""
    if not GEOJSON_FIXTURE.exists():
        pytest.skip(f"missing geojson fixture: {GEOJSON_FIXTURE}")

    if SMOKE_OUT.exists():
        shutil.rmtree(SMOKE_OUT)

    from worker.runner import build_tile

    result = build_tile(
        tileset_id="pytest-mago",
        tile_type="3dtiles_mago",
        source_file_path=GEOJSON_FIXTURE,
        output_path=SMOKE_OUT,
        source_crs="EPSG:4326",
        params={"height_column": "HEIGHT"},
    )

    if result.status != "done":
        pytest.fail(
            f"mago build failed: {result.error_message}\n"
            f"log tail:\n{result.log}"
        )

    tileset_json = SMOKE_OUT / "tileset.json"
    assert tileset_json.exists(), "tileset.json must exist after mago build"
    payload = json.loads(tileset_json.read_text(encoding="utf-8"))
    assert "root" in payload
    assert "boundingVolume" in payload["root"]

    # mago 산출물은 보통 ``data/`` 또는 ``content/`` 하위에 .b3dm 을 둠. 정확한
    # 디렉토리명은 mago 버전에 따라 다를 수 있으므로 .b3dm 존재만 검증.
    b3dms = list(SMOKE_OUT.rglob("*.b3dm"))
    assert len(b3dms) >= 1, f"no .b3dm files produced under {SMOKE_OUT}"

    # 정리 — 다음 실행이 깨끗하게 시작하도록.
    if SMOKE_OUT.exists():
        shutil.rmtree(SMOKE_OUT, ignore_errors=True)
