"""tests/conftest.py — worker/backend 공용 fixture.

backend-engineer 의 §8 inspect / §9 upload+build_params 테스트와 worker-engineer 의
SHP 단위/통합 테스트가 동일 SHP fixture 를 공유해야 하므로 최상위 conftest 에 둔다.

원천: ``tests/fixtures/3dtiles_mago/sample_buildings.geojson`` (4326, HEIGHT 컬럼).
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest
from osgeo import ogr


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GEOJSON_FIXTURE = (
    PROJECT_ROOT / "tests" / "fixtures" / "3dtiles_mago" / "sample_buildings.geojson"
)


def _ogr_geojson_to_shp(
    source_geojson: Path,
    out_dir: Path,
    *,
    stem: str = "sample_buildings",
    extra_fields: Optional[dict[str, tuple[int, list]]] = None,
) -> Path:
    """4326 GeoJSON → ESRI Shapefile 변환.

    Args:
        source_geojson: 원천 GeoJSON. ``sample_buildings.geojson`` 를 가정.
        out_dir: 출력 SHP 디렉토리. ``.shp``/``.shx``/``.dbf``/``.prj``/``.cpg``
            를 함께 생성.
        stem: SHP 파일명 (확장자 제외). 디폴트 ``sample_buildings``.
        extra_fields: 추가 컬럼. ``{"FLOORS": (ogr.OFTInteger, [4, 8, 6, 10])}``
            형식. 길이는 피처 개수와 같아야 한다.

    Returns:
        생성된 ``.shp`` 절대 경로.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    shp_path = out_dir / f"{stem}.shp"

    # GeoJSON 열기
    src_ds = ogr.Open(str(source_geojson))
    if src_ds is None:
        raise RuntimeError(f"failed to open: {source_geojson}")
    src_layer = src_ds.GetLayer(0)
    src_defn = src_layer.GetLayerDefn()
    src_field_count = src_defn.GetFieldCount()

    # SHP driver — 기존 파일 있으면 삭제
    driver = ogr.GetDriverByName("ESRI Shapefile")
    if shp_path.exists():
        driver.DeleteDataSource(str(shp_path))

    out_ds = driver.CreateDataSource(str(shp_path))
    out_layer = out_ds.CreateLayer(
        stem,
        srs=src_layer.GetSpatialRef(),
        geom_type=src_layer.GetGeomType(),
    )

    # 원본 필드 복사
    for i in range(src_field_count):
        fdefn = src_defn.GetFieldDefn(i)
        new_field = ogr.FieldDefn(fdefn.GetName(), fdefn.GetType())
        new_field.SetWidth(fdefn.GetWidth())
        new_field.SetPrecision(fdefn.GetPrecision())
        out_layer.CreateField(new_field)

    # 추가 필드 생성
    extra_field_indices: dict[str, int] = {}
    if extra_fields:
        for name, (ogr_type, _values) in extra_fields.items():
            f = ogr.FieldDefn(name, ogr_type)
            out_layer.CreateField(f)
            extra_field_indices[name] = out_layer.GetLayerDefn().GetFieldIndex(name)

    out_defn = out_layer.GetLayerDefn()
    src_layer.ResetReading()
    feat_idx = 0
    for feat in src_layer:
        new_feat = ogr.Feature(out_defn)
        geom = feat.GetGeometryRef()
        if geom is not None:
            new_feat.SetGeometry(geom.Clone())
        for i in range(src_field_count):
            try:
                if feat.IsFieldNull(i):
                    continue
            except Exception:  # noqa: BLE001
                pass
            new_feat.SetField(i, feat.GetField(i))
        # 추가 필드 값 주입
        if extra_fields:
            for name, (_ogr_type, values) in extra_fields.items():
                if feat_idx < len(values):
                    val = values[feat_idx]
                    if val is not None:
                        new_feat.SetField(extra_field_indices[name], val)
                    else:
                        new_feat.SetFieldNull(extra_field_indices[name])
        out_layer.CreateFeature(new_feat)
        new_feat = None
        feat_idx += 1

    out_ds = None
    src_ds = None
    return shp_path


@pytest.fixture(scope="session")
def sample_buildings_shp(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """``sample_buildings.geojson`` → SHP 변환본.

    HEIGHT (Real) 컬럼이 그대로 보존된다. 사이드카(`.shx/.dbf/.prj`)도 같은
    디렉토리에 생성.

    Returns:
        ``.shp`` 절대 경로.
    """
    out_dir = tmp_path_factory.mktemp("sample_buildings_shp")
    return _ogr_geojson_to_shp(GEOJSON_FIXTURE, out_dir)


@pytest.fixture(scope="session")
def sample_buildings_shp_with_floors(
    tmp_path_factory: pytest.TempPathFactory,
) -> Path:
    """``HEIGHT`` + ``FLOORS`` (Integer) 컬럼이 있는 SHP.

    FLOORS = [4, 8, 6, 10] — 피처 4개 순서대로.
    """
    out_dir = tmp_path_factory.mktemp("sample_buildings_shp_floors")
    return _ogr_geojson_to_shp(
        GEOJSON_FIXTURE,
        out_dir,
        stem="sample_buildings_floors",
        extra_fields={"FLOORS": (ogr.OFTInteger, [4, 8, 6, 10])},
    )


@pytest.fixture(scope="session")
def sample_buildings_shp_with_nulls(
    tmp_path_factory: pytest.TempPathFactory,
) -> Path:
    """null/0 fallback 시나리오용 SHP.

    HEIGHT_RAW (Real) = [12.0, None, 0.0, 30.0] — height_default 적용 대상 2건.
    """
    out_dir = tmp_path_factory.mktemp("sample_buildings_shp_nulls")
    return _ogr_geojson_to_shp(
        GEOJSON_FIXTURE,
        out_dir,
        stem="sample_buildings_nulls",
        extra_fields={"HEIGHT_RAW": (ogr.OFTReal, [12.0, None, 0.0, 30.0])},
    )
