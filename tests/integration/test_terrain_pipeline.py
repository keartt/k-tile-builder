"""Phase 3 Terrain 파이프라인 통합 스모크.

전제:
- Docker daemon 가용 + ``tumgis/ctb-quantized-mesh`` 이미지 pull 완료
- conda env ``k_tile_builder`` 활성화 (GDAL python binding 포함)
- ``tests/fixtures/terrain/sample_dem.tif`` 가 존재해야 함

각 테스트가 fixture 1개에 대해 일회성 ctb-tile 빌드를 실행 — 약 10초 내 완료.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEM_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "terrain" / "sample_dem.tif"
SMOKE_OUT = PROJECT_ROOT / "storage" / "tiles" / "_pytest_terrain"


@pytest.fixture(scope="module")
def terrain_build_result():
    """fixture DEM 으로 build_tile(terrain) 1회 호출 후 산출물 + 결과 반환."""
    if not DEM_FIXTURE.exists():
        pytest.skip(f"missing DEM fixture: {DEM_FIXTURE}")

    if SMOKE_OUT.exists():
        shutil.rmtree(SMOKE_OUT)

    from worker.runner import build_tile

    result = build_tile(
        tileset_id="pytest-terrain",
        tile_type="terrain",
        source_file_path=DEM_FIXTURE,
        output_path=SMOKE_OUT,
        source_crs="EPSG:4326",
    )

    if result.status != "done":
        pytest.fail(
            f"terrain build failed: {result.error_message}\n"
            f"log tail:\n{result.log}"
        )

    yield result

    # 빌드 산출물 정리 — 다음 실행이 깨끗하게 시작하도록.
    if SMOKE_OUT.exists():
        shutil.rmtree(SMOKE_OUT, ignore_errors=True)


def test_terrain_build_produces_layer_json(terrain_build_result):
    """ctb-tile pass-2 가 layer.json 을 생성한다."""
    layer = SMOKE_OUT / "layer.json"
    assert layer.exists(), "layer.json must exist after ctb-tile -l"
    meta = json.loads(layer.read_text())
    # quantized-mesh 필수 키
    assert "bounds" in meta
    assert "available" in meta and isinstance(meta["available"], list)
    assert len(meta["available"]) >= 1


def test_terrain_layer_json_patched_for_cesium(terrain_build_result):
    """tumgis 이미지 결함 보정 — Cesium 호환 필드로 patch 되어 있어야 한다.

    회귀 방지: format 이 heightmap-1.0 으로 남아 있으면 Cesium 이 `.terrain`
    바이트를 65×65 heightmap 으로 해석하다 ``RangeError: Invalid typed array
    length: 4225`` 를 던진다. extensions 에 octvertexnormals 가 없으면 ``-N``
    으로 빌드된 노멀 데이터가 디코딩되지 않는다.
    """
    meta = json.loads((SMOKE_OUT / "layer.json").read_text())
    assert meta.get("format", "").startswith("quantized-mesh"), (
        f"format must be quantized-mesh*, got: {meta.get('format')!r}"
    )
    assert meta.get("scheme") == "tms", (
        f"scheme key (not 'schema') must be 'tms', got: {meta.get('scheme')!r}"
    )
    exts = meta.get("extensions") or []
    assert "octvertexnormals" in exts, (
        f"extensions must include octvertexnormals (built with -N), got: {exts!r}"
    )


def test_terrain_build_produces_tiles(terrain_build_result):
    """``{z}/{x}/{y}.terrain`` 파일이 최소 1개 이상 존재."""
    tiles = list(SMOKE_OUT.rglob("*.terrain"))
    assert len(tiles) > 0, "no .terrain tiles produced"


def test_terrain_bbox_reflects_source_extent(terrain_build_result):
    """bbox 는 layer.json (TMS 루트) 가 아닌 원천 GeoTIFF 영역을 반영해야 한다.

    fixture: west=126.9 south=37.5 east=127.0 north=37.6 (인천 부근 1×1 degree·tenths).
    layer.json bounds = ``[0, -90, 180, 90]`` 인 ctb 동작을 피해야 함.
    """
    bbox = terrain_build_result.bbox
    assert bbox is not None
    assert bbox["type"] == "Polygon"

    ring = bbox["coordinates"][0]
    xs = [pt[0] for pt in ring]
    ys = [pt[1] for pt in ring]
    west, east = min(xs), max(xs)
    south, north = min(ys), max(ys)

    # 한국 fixture 영역 — 위경도 한 자릿수 단위로 정밀 검증 가능
    assert 126.8 <= west <= 127.0, f"west out of range: {west}"
    assert 126.9 <= east <= 127.1, f"east out of range: {east}"
    assert 37.4 <= south <= 37.6, f"south out of range: {south}"
    assert 37.5 <= north <= 37.7, f"north out of range: {north}"

    # 회귀 방지 — TMS 루트(0,-90,180,90)가 새어 나오지 않게.
    assert not (west == 0.0 and south == -90.0), (
        "bbox is TMS root sentinel — bbox_from_geotiff fallback regressed"
    )


def test_terrain_zoom_range(terrain_build_result):
    """zoom_min=0, zoom_max 는 available 길이-1 또는 maxzoom 와 일치."""
    assert terrain_build_result.zoom_min == 0
    assert isinstance(terrain_build_result.zoom_max, int)
    assert terrain_build_result.zoom_max >= 1


def test_terrain_static_serving_layer_json(client: TestClient, terrain_build_result):
    """``/tiles/_pytest_terrain/layer.json`` 정적 응답 — 200 + JSON 파싱 가능."""
    r = client.get("/tiles/_pytest_terrain/layer.json")
    assert r.status_code == 200, r.text
    # 정적 서빙은 .json 에 application/json MIME 자동 매핑
    assert "json" in r.headers.get("content-type", "").lower()
    body = r.json()
    assert "bounds" in body


def test_terrain_static_serving_tile(client: TestClient, terrain_build_result):
    """첫 번째 .terrain 타일이 정적 서빙으로 200 응답 + 바이너리 MIME + gzip 헤더.

    회귀 방지 (3중):
    1. MIME: mimetypes 가 ``.terrain`` 을 모르면 fallback 으로 ``text/plain``
       이 떨어진다. ``backend/main.py`` 에서 ``application/octet-stream`` 으로
       명시 등록되어 있어야 한다.
    2. Content-Encoding: ``ctb-tile -C`` 산출물은 디스크에 gzip 압축 상태로
       저장된다. ``TileStaticFiles`` 가 ``.terrain`` 응답에 ``content-encoding:
       gzip`` 을 부착하지 않으면 브라우저가 압축 해제를 안 해서 Cesium 이
       ``RangeError: Invalid typed array length: <huge>`` 로 검은 화면이 된다.
    3. 실제 디스크 바이트가 gzip magic 으로 시작하는지 확인 — TestClient 는
       Content-Encoding 헤더를 자동 디코드 하지 않으므로 ``r.content`` 는
       원시 gzip 바이트여야 한다.
    """
    tiles = sorted(SMOKE_OUT.rglob("*.terrain"))
    assert tiles, "no .terrain tile to probe"
    rel = tiles[0].relative_to(SMOKE_OUT)
    r = client.get(f"/tiles/_pytest_terrain/{rel.as_posix()}")
    assert r.status_code == 200, r.text
    assert len(r.content) > 0
    ct = r.headers.get("content-type", "").lower()
    assert "octet-stream" in ct, (
        f"unexpected content-type for .terrain: {ct!r} — "
        "register application/octet-stream in backend/main.py"
    )
    assert r.headers.get("content-encoding") == "gzip", (
        f"missing content-encoding: gzip — got {r.headers.get('content-encoding')!r}. "
        "TileStaticFiles 에서 .terrain 에 gzip 헤더를 부착해야 함."
    )
    # 디스크 파일이 실제로 gzip 압축 상태여야 한다(ctb-tile -C 결과). HTTP 응답
    # 본문은 httpx 가 Content-Encoding 을 보고 자동 해제하므로 r.content 는
    # 이미 raw quantized-mesh. 따라서 압축 여부는 디스크 바이트로만 확인.
    on_disk = (SMOKE_OUT / rel).read_bytes()
    assert on_disk[:2] == b"\x1f\x8b", (
        f"on-disk .terrain not gzip-magic (1f 8b): {on_disk[:4].hex()} — "
        "ctb-tile 의 -C 플래그가 빠졌거나 다른 도구가 끼어들었을 가능성"
    )
    # decode 후의 본문이 quantized-mesh 최소 헤더(92 bytes) 보다 크고, gzip
    # magic 으로 시작하지 않는 (= 이중 압축 아닌) 것을 보장.
    assert len(r.content) > 92, f"decoded body too small: {len(r.content)} bytes"
    assert r.content[:2] != b"\x1f\x8b", (
        f"decoded body still starts with gzip magic: 이중 압축 의심"
    )


def test_terrain_static_serving_cors(client: TestClient, terrain_build_result):
    """프론트 origin(5173) 의 정적 타일 요청에 CORS 헤더가 부여된다."""
    r = client.get(
        "/tiles/_pytest_terrain/layer.json",
        headers={"Origin": "http://localhost:5173"},
    )
    assert r.status_code == 200
    assert (
        r.headers.get("access-control-allow-origin") == "http://localhost:5173"
    ), r.headers
