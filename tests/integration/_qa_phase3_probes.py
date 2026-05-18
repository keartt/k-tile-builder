"""Phase 3 QA — 경계면 교차 검증 probes (read-only, NEW file).

이 스크립트는 **integration-qa** 에이전트가 수행하는 일회성 검증이다.
한 번에 모든 경계면(worker→backend, worker→static, metadata edge cases,
좌표계 변환)을 자체 검증하고 PASS/FAIL을 stdout에 보고한다.

실행:
    conda run -n k_tile_builder --no-capture-output \
        python -m tests.integration._qa_phase3_probes

산출물:
- 임시 빌드: ``storage/tiles/_qa_terrain_<uuid>/`` (스크립트 종료 시 자동 정리)
- 임시 fixture: ``tests/fixtures/terrain/_qa_5186_64x64.tif`` (정리)
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import traceback
from pathlib import Path
from uuid import uuid4


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEM_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "terrain" / "sample_dem.tif"


class Probe:
    """단순 PASS/FAIL 수집기."""

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def record(self, name: str, ok: bool, detail: str = "") -> None:
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
        self.results.append((name, ok, detail))

    def summary(self) -> int:
        total = len(self.results)
        passed = sum(1 for _, ok, _ in self.results if ok)
        failed = total - passed
        print(f"\n=== summary: {passed}/{total} passed, {failed} failed ===")
        return 0 if failed == 0 else 1


# ---------------------------------------------------------------------------
# 1) Worker → Backend 산출물 동기성 (build_tile + _apply_result 시뮬)
# ---------------------------------------------------------------------------

def probe_worker_backend_shape(probe: Probe) -> Path | None:
    """build_tile(terrain) → BuildResult → _apply_result 가 모든 필드를 매핑."""
    from worker.runner import build_tile  # type: ignore[import-not-found]

    if not DEM_FIXTURE.exists():
        probe.record("worker.build_tile terrain", False, f"DEM fixture missing: {DEM_FIXTURE}")
        return None

    tid = f"_qa_terrain_{uuid4().hex[:8]}"
    out_dir = PROJECT_ROOT / "storage" / "tiles" / tid

    result = build_tile(
        tileset_id=tid,
        tile_type="terrain",
        source_file_path=DEM_FIXTURE,
        output_path=out_dir,
        source_crs="EPSG:4326",
    )

    if result.status != "done":
        probe.record(
            "worker.build_tile terrain → status=done",
            False,
            f"got status={result.status}, error={result.error_message!r}, log_tail={result.log[-200:]!r}",
        )
        # 산출물이 있을 수도 있으니 정리 시도 후 None 반환
        if out_dir.exists():
            shutil.rmtree(out_dir, ignore_errors=True)
        return None
    probe.record("worker.build_tile terrain → status=done", True)

    # 모든 필드가 채워졌는지
    probe.record(
        "BuildResult.bbox populated",
        result.bbox is not None and result.bbox.get("type") == "Polygon",
        f"bbox={result.bbox!r}",
    )
    probe.record(
        "BuildResult.zoom_min == 0",
        result.zoom_min == 0,
        f"zoom_min={result.zoom_min}",
    )
    probe.record(
        "BuildResult.zoom_max is int >= 1",
        isinstance(result.zoom_max, int) and result.zoom_max >= 1,
        f"zoom_max={result.zoom_max}",
    )
    probe.record(
        "BuildResult.error_message is None on success",
        result.error_message is None,
        f"error_message={result.error_message!r}",
    )
    probe.record(
        "BuildResult.log is str (subprocess capture)",
        isinstance(result.log, str),
        f"log type={type(result.log).__name__}, len={len(result.log)}",
    )

    # _result_getter 가 dataclass 도 잘 다루는지 (queue.py 가 의존하는 동작)
    from backend.services.queue import _result_getter  # type: ignore[import-not-found]
    get = _result_getter(result)
    probe.record(
        "queue._result_getter on dataclass returns same values",
        get("status") == result.status
        and get("bbox") == result.bbox
        and get("zoom_min") == result.zoom_min
        and get("zoom_max") == result.zoom_max
        and get("log") == result.log
        and get("error_message") == result.error_message,
        "all 6 fields match",
    )

    # shapely conversion (queue._apply_result 가 bbox 를 적재하는 경로)
    try:
        from shapely.geometry import shape as shapely_shape  # type: ignore
        geom = shapely_shape(result.bbox)
        is_valid = bool(geom.is_valid) and geom.geom_type == "Polygon"
        probe.record(
            "bbox → shapely Polygon valid",
            is_valid,
            f"area={geom.area:.6f}, valid={geom.is_valid}",
        )
    except Exception as exc:  # noqa: BLE001
        probe.record("bbox → shapely Polygon valid", False, f"raised: {exc}")

    return out_dir


# ---------------------------------------------------------------------------
# 2) 정적 서빙 (Worker 산출물 ↔ Frontend 로드)
# ---------------------------------------------------------------------------

def probe_static_serving(probe: Probe, out_dir: Path) -> None:
    """FastAPI StaticFiles 가 layer.json + .terrain 을 올바른 MIME 으로 응답한다."""
    from fastapi.testclient import TestClient  # type: ignore[import-not-found]
    from backend.main import app  # type: ignore[import-not-found]

    client = TestClient(app)
    tid = out_dir.name

    # layer.json
    r = client.get(f"/tiles/{tid}/layer.json")
    ct = r.headers.get("content-type", "")
    probe.record(
        "GET /tiles/{id}/layer.json status=200",
        r.status_code == 200,
        f"status={r.status_code}, body[:80]={r.text[:80]!r}",
    )
    probe.record(
        "GET /tiles/{id}/layer.json MIME contains 'json'",
        "json" in ct.lower(),
        f"content-type={ct!r}",
    )
    try:
        body = r.json()
        probe.record(
            "/layer.json JSON valid, has 'bounds' and 'available'",
            "bounds" in body and "available" in body,
            f"keys={sorted(body.keys())}",
        )
    except Exception as exc:  # noqa: BLE001
        probe.record("/layer.json JSON valid", False, f"raised: {exc}")

    # 첫 번째 .terrain 타일
    tiles = sorted(out_dir.rglob("*.terrain"))
    if not tiles:
        probe.record("found .terrain tile to probe", False, "no .terrain files in output")
        return
    rel = tiles[0].relative_to(out_dir).as_posix()
    r2 = client.get(f"/tiles/{tid}/{rel}")
    ct2 = r2.headers.get("content-type", "")
    probe.record(
        f"GET /tiles/{{id}}/{rel} status=200",
        r2.status_code == 200,
        f"status={r2.status_code}",
    )
    probe.record(
        ".terrain MIME is bytes-compatible (octet-stream / vnd.quantized-mesh / not text/*)",
        ("octet-stream" in ct2.lower())
        or ("quantized-mesh" in ct2.lower())
        or (ct2 == "")
        or not ct2.lower().startswith("text/"),
        f"content-type={ct2!r}",
    )
    probe.record(
        ".terrain body has bytes",
        len(r2.content) > 0,
        f"len={len(r2.content)}",
    )

    # CORS 헤더 (Cesium 필수)
    r3 = client.get(
        f"/tiles/{tid}/layer.json",
        headers={"Origin": "http://localhost:5173"},
    )
    aco = r3.headers.get("access-control-allow-origin", "")
    probe.record(
        "CORS Access-Control-Allow-Origin echoes localhost:5173",
        aco == "http://localhost:5173",
        f"header={aco!r}",
    )


# ---------------------------------------------------------------------------
# 3) extract_terrain_metadata 엣지 케이스
# ---------------------------------------------------------------------------

def probe_metadata_edge_cases(probe: Probe) -> None:
    """layer.json 누락 / 깨진 JSON / available 만 / maxzoom 우선 등."""
    from worker.metadata import extract_terrain_metadata  # type: ignore[import-not-found]

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        # (a) 빈 디렉토리 — layer.json 없음
        empty_dir = tmp_path / "empty"
        empty_dir.mkdir()
        meta = extract_terrain_metadata(empty_dir)
        probe.record(
            "extract_terrain_metadata(missing layer.json) → all None",
            meta == {"bbox": None, "zoom_min": None, "zoom_max": None},
            f"got={meta}",
        )

        # (b) 깨진 JSON
        bad_dir = tmp_path / "bad"
        bad_dir.mkdir()
        (bad_dir / "layer.json").write_text("not json at all {{{")
        meta = extract_terrain_metadata(bad_dir)
        probe.record(
            "extract_terrain_metadata(malformed JSON) → all None",
            meta == {"bbox": None, "zoom_min": None, "zoom_max": None},
            f"got={meta}",
        )

        # (c) available 만 있고 maxzoom 없음 — zoom_max = len-1
        avail_only_dir = tmp_path / "avail_only"
        avail_only_dir.mkdir()
        (avail_only_dir / "layer.json").write_text(json.dumps({
            "bounds": [126.9, 37.5, 127.0, 37.6],
            "available": [[], [], [], []],  # length 4 → zoom_max=3
        }))
        meta = extract_terrain_metadata(avail_only_dir)
        probe.record(
            "extract_terrain_metadata(available only, len=4) → zoom_max=3",
            meta.get("zoom_max") == 3 and meta.get("zoom_min") == 0,
            f"got={meta}",
        )

        # (d) available 빈 배열, no maxzoom → zoom_max=None (NOT 0/-1)
        empty_avail_dir = tmp_path / "empty_avail"
        empty_avail_dir.mkdir()
        (empty_avail_dir / "layer.json").write_text(json.dumps({
            "bounds": [126.9, 37.5, 127.0, 37.6],
            "available": [],
        }))
        meta = extract_terrain_metadata(empty_avail_dir)
        probe.record(
            "extract_terrain_metadata(available=[], no maxzoom) → zoom_max=None (not 0/-1)",
            meta.get("zoom_max") is None,
            f"got={meta}",
        )

        # (e) maxzoom=12, available 길이 14 → maxzoom 우선
        max_priority_dir = tmp_path / "max_priority"
        max_priority_dir.mkdir()
        (max_priority_dir / "layer.json").write_text(json.dumps({
            "bounds": [126.9, 37.5, 127.0, 37.6],
            "maxzoom": 12,
            "available": [[] for _ in range(14)],
        }))
        meta = extract_terrain_metadata(max_priority_dir)
        probe.record(
            "extract_terrain_metadata(maxzoom=12, available=14) → zoom_max=12 (maxzoom wins)",
            meta.get("zoom_max") == 12,
            f"got={meta}",
        )


# ---------------------------------------------------------------------------
# 4) 좌표계 — bbox_from_geotiff 가 EPSG:5186 GeoTIFF 를 4326 으로 정확히 변환
# ---------------------------------------------------------------------------

def probe_bbox_from_geotiff_5186(probe: Probe) -> None:
    """EPSG:5186 (Korean Central TM) DEM 64×64 → bbox 가 한국 영역."""
    try:
        from osgeo import gdal, osr  # type: ignore[import-not-found]
    except ImportError:
        probe.record("GDAL python binding available", False, "skipping CRS probe")
        return
    probe.record("GDAL python binding available", True)

    from worker.metadata import bbox_from_geotiff  # type: ignore[import-not-found]

    fixture_dir = PROJECT_ROOT / "tests" / "fixtures" / "terrain"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    fixture_path = fixture_dir / "_qa_5186_64x64.tif"

    try:
        # 5186 중부원점 좌표계에서 서울 근방 (200000, 550000) 부근 64×64 픽셀,
        # 픽셀 크기 = 100m, 즉 6.4km × 6.4km 영역.
        driver = gdal.GetDriverByName("GTiff")
        ds = driver.Create(str(fixture_path), 64, 64, 1, gdal.GDT_Float32)
        # geotransform: (origin_x, px_w, 0, origin_y, 0, -px_h)
        ds.SetGeoTransform((200000.0, 100.0, 0.0, 555000.0, 0.0, -100.0))
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(5186)
        ds.SetProjection(srs.ExportToWkt())
        # 더미 elevation
        import struct
        band = ds.GetRasterBand(1)
        band.WriteRaster(0, 0, 64, 64, struct.pack("<" + "f" * (64 * 64), *([10.0] * (64 * 64))))
        ds.FlushCache()
        del ds  # 핸들 close

        bbox = bbox_from_geotiff(fixture_path)
        probe.record(
            "bbox_from_geotiff(EPSG:5186) returns dict",
            isinstance(bbox, dict),
            f"got type={type(bbox).__name__}",
        )
        if not isinstance(bbox, dict):
            return

        ring = bbox["coordinates"][0]
        xs = [pt[0] for pt in ring]
        ys = [pt[1] for pt in ring]
        west, east = min(xs), max(xs)
        south, north = min(ys), max(ys)
        in_korea = (126.0 <= west <= 130.0 and 126.0 <= east <= 130.0
                    and 33.0 <= south <= 39.0 and 33.0 <= north <= 39.0)
        probe.record(
            "5186 bbox lands within Korea (126≤lon≤130, 33≤lat≤39)",
            in_korea,
            f"w={west:.5f} s={south:.5f} e={east:.5f} n={north:.5f}",
        )
        # 6.4km 영역이므로 위도/경도 차가 0.1° 미만이어야 함
        small_extent = (east - west) < 0.2 and (north - south) < 0.2
        probe.record(
            "5186 64×64 @100m → bbox extent < 0.2° (sanity)",
            small_extent,
            f"Δlon={east-west:.6f}, Δlat={north-south:.6f}",
        )
    finally:
        if fixture_path.exists():
            fixture_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main() -> int:
    probe = Probe()
    built_dir: Path | None = None

    try:
        # 1) worker → backend shape
        built_dir = probe_worker_backend_shape(probe)
        # 2) static serving (build 결과 있을 때만)
        if built_dir is not None and built_dir.exists():
            probe_static_serving(probe, built_dir)
        else:
            probe.record("static serving probes", False, "skipped — no build output")
        # 3) metadata edge cases
        probe_metadata_edge_cases(probe)
        # 4) 5186 CRS 변환
        probe_bbox_from_geotiff_5186(probe)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        probe.record("probe runner uncaught exception", False, "see traceback above")
    finally:
        # cleanup: 임시 빌드 디렉토리 제거 (storage/tiles 정책)
        if built_dir is not None and built_dir.exists():
            shutil.rmtree(built_dir, ignore_errors=True)
            print(f"[cleanup] removed {built_dir}")

    return probe.summary()


if __name__ == "__main__":
    sys.exit(main())
