"""worker.inspect.extract_shp_columns 단위 테스트.

osgeo.ogr 만 의존 — Docker 미가용 환경에서도 통과한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# SHP — 정상 경로
# ---------------------------------------------------------------------------


def test_extract_shp_columns_returns_field_metadata(
    sample_buildings_shp_with_floors: Path,
) -> None:
    """SHP fixture (name/HEIGHT/FLOORS 3컬럼) 의 컬럼 메타 추출."""
    from worker.inspect import extract_shp_columns

    result = extract_shp_columns(sample_buildings_shp_with_floors)

    assert result["format"] == "shp"
    assert result["feature_count"] == 4
    # GeoJSON crs=urn:ogc:def:crs:EPSG::4326 → SHP 변환 시 .prj 가 4326 으로 기록
    assert result["source_crs"] == "EPSG:4326"

    cols = result["columns"]
    assert isinstance(cols, list)
    # ESRI shapefile 은 .dbf 컬럼명을 대문자 10자 제한으로 정규화 — `name` 은
    # 그대로 살아남고 HEIGHT/FLOORS 도 그대로 유지됨.
    names = {c["name"] for c in cols}
    assert "HEIGHT" in names
    assert "FLOORS" in names
    # 원본 GeoJSON 의 `name` 컬럼은 SHP 의 10자 제한 안이라 유지.
    # (대소문자 보존은 driver 마다 다르므로 case-insensitive 확인)
    name_col_present = any(c["name"].lower() == "name" for c in cols)
    assert name_col_present

    by_name = {c["name"]: c for c in cols}

    # HEIGHT — Real
    h = by_name["HEIGHT"]
    assert h["type"] in {"Real", "Real64"}
    assert h["numeric"] is True
    # 샘플 값 3개 — 12.0, 24.5, 18.0 순서로 보존되어야 함
    assert h["sample_values"][:2] == [12.0, 24.5]
    assert len(h["sample_values"]) == 3

    # FLOORS — Integer 또는 Integer64
    f = by_name["FLOORS"]
    assert f["type"] in {"Integer", "Integer64"}
    assert f["numeric"] is True
    assert f["sample_values"][:3] == [4, 8, 6]

    # name — String, non-numeric
    name_col = next(c for c in cols if c["name"].lower() == "name")
    assert name_col["type"] == "String"
    assert name_col["numeric"] is False
    # 'bldg_a' 등 — 첫 샘플은 'bldg_a'
    assert name_col["sample_values"][0] == "bldg_a"


# ---------------------------------------------------------------------------
# 비-벡터 입력 — columns=[] (예외 X)
# ---------------------------------------------------------------------------


def test_extract_shp_columns_non_vector_returns_empty(tmp_path: Path) -> None:
    """``.glb`` 등 비-벡터 입력은 columns=[] 응답."""
    from worker.inspect import extract_shp_columns

    glb_path = tmp_path / "model.glb"
    # 실제 glTF 바이너리 내용은 검사하지 않음 — 확장자만 보고 빈 응답.
    glb_path.write_bytes(b"glTF\x02\x00\x00\x00")

    result = extract_shp_columns(glb_path)
    assert result == {
        "format": "glb",
        "columns": [],
        "feature_count": None,
        "source_crs": None,
    }


def test_extract_shp_columns_obj_returns_empty(tmp_path: Path) -> None:
    """``.obj`` 도 비-벡터로 처리."""
    from worker.inspect import extract_shp_columns

    obj_path = tmp_path / "model.obj"
    obj_path.write_text("# wavefront obj\n", encoding="utf-8")

    result = extract_shp_columns(obj_path)
    assert result["format"] == "obj"
    assert result["columns"] == []
    assert result["feature_count"] is None
    assert result["source_crs"] is None


# ---------------------------------------------------------------------------
# 손상된 SHP — RuntimeError
# ---------------------------------------------------------------------------


def test_extract_shp_columns_raises_on_corrupt_shp(tmp_path: Path) -> None:
    """헤더만 있는 .shp (정상적인 .shx/.dbf 없음) → RuntimeError."""
    from worker.inspect import extract_shp_columns

    corrupt = tmp_path / "broken.shp"
    # 무의미한 헤더 바이트 — OGR 가 layer 를 못 만든다.
    corrupt.write_bytes(b"\x00" * 16)

    with pytest.raises(RuntimeError):
        extract_shp_columns(corrupt)
