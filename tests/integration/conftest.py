"""통합 테스트 공용 fixture.

qa-engineer가 사용할 진입점 (fastapi-development §11).
실제 PostGIS DB가 필요하다 — infra-engineer의 alembic 마이그레이션 완료 후 실행.
"""
from __future__ import annotations

import io
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_GEOJSON = (
    PROJECT_ROOT / "tests" / "fixtures" / "3dtiles_mago" / "sample_buildings.geojson"
)
FIXTURE_SHP_ZIP = (
    PROJECT_ROOT / "tests" / "fixtures" / "3dtiles_mago" / "sample_buildings_shp.zip"
)


@pytest.fixture
def client() -> TestClient:
    """FastAPI TestClient. 전 모듈 import 후 반환."""
    from backend.main import app

    return TestClient(app)


@pytest.fixture(scope="session")
def sample_shp_zip_bytes() -> bytes:
    """샘플 SHP zip 바이트.

    `tests/fixtures/3dtiles_mago/sample_buildings_shp.zip` 이 이미 있으면 그 파일을
    그대로 읽고, 없으면 `sample_buildings.geojson` 을 ogr2ogr 로 SHP 5종 사이드카로
    1회 변환 후 zip 으로 묶어 캐시한다. ogr2ogr 가 없거나 변환 실패 시 fallback 으로
    HEIGHT 컬럼을 가진 dbf-only 합성 zip 을 메모리 생성한다 — 그러나 SHP 의 dbf 만
    있으면 OGR 이 열기 실패하므로 ogr2ogr 가 필요.
    """
    if FIXTURE_SHP_ZIP.exists():
        return FIXTURE_SHP_ZIP.read_bytes()

    if not FIXTURE_GEOJSON.exists():
        pytest.skip(f"missing geojson fixture: {FIXTURE_GEOJSON}")

    if shutil.which("ogr2ogr") is None:
        pytest.skip("ogr2ogr not available — cannot synthesize SHP fixture")

    # GeoJSON → SHP 변환을 임시 디렉토리에서 수행. 결과 5종을 zip 으로 묶어 저장.
    out_dir = FIXTURE_SHP_ZIP.parent / "_shp_build"
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    shp_path = out_dir / "sample_buildings.shp"

    proc = subprocess.run(
        [
            "ogr2ogr",
            "-f", "ESRI Shapefile",
            "-lco", "ENCODING=UTF-8",
            str(shp_path),
            str(FIXTURE_GEOJSON),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        shutil.rmtree(out_dir, ignore_errors=True)
        pytest.fail(f"ogr2ogr failed: rc={proc.returncode}\nstderr={proc.stderr}")

    # SHP + 사이드카(.shx, .dbf, .prj, .cpg) 를 모두 zip 으로 묶는다.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(out_dir.iterdir()):
            if f.is_file():
                zf.write(f, arcname=f.name)
    data = buf.getvalue()

    # 캐시 — 다음 실행은 ogr2ogr 호출 생략.
    FIXTURE_SHP_ZIP.write_bytes(data)
    shutil.rmtree(out_dir, ignore_errors=True)
    return data
