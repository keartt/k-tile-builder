"""worker.services.shp_to_geojson.transform_with_effective_height 단위 테스트.

OGR 만 의존 — Docker 미가용 환경에서도 통과.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# 정상 경로 — scale=1.0, default=0.0
# ---------------------------------------------------------------------------


def test_transform_basic_writes_effective_height(
    sample_buildings_shp: Path, tmp_path: Path
) -> None:
    """SHP → GeoJSON 변환 후 ``__effective_height`` 가 HEIGHT 그대로 복제됨."""
    from worker.services.shp_to_geojson import (
        EFFECTIVE_HEIGHT_COLUMN,
        transform_with_effective_height,
    )

    out_geojson = tmp_path / "preprocessed" / "out.geojson"
    result = transform_with_effective_height(
        sample_buildings_shp,
        out_path=out_geojson,
        height_column="HEIGHT",
    )

    assert result == out_geojson
    assert out_geojson.exists()

    payload = json.loads(out_geojson.read_text(encoding="utf-8"))
    assert payload["type"] == "FeatureCollection"
    features = payload["features"]
    assert len(features) == 4

    # 원본 HEIGHT 가 [12.0, 24.5, 18.0, 30.0] — 변환 결과 동일해야 함.
    expected = [12.0, 24.5, 18.0, 30.0]
    for feat, exp in zip(features, expected, strict=False):
        props = feat["properties"]
        assert EFFECTIVE_HEIGHT_COLUMN in props
        assert props[EFFECTIVE_HEIGHT_COLUMN] == pytest.approx(exp)
        # 원본 컬럼도 보존되어야 함
        assert props["HEIGHT"] == pytest.approx(exp)


# ---------------------------------------------------------------------------
# scale=2.0, default=10 — null/0 fallback 검증
# ---------------------------------------------------------------------------


def test_transform_applies_scale_and_default(
    sample_buildings_shp_with_nulls: Path, tmp_path: Path
) -> None:
    """HEIGHT_RAW = [12.0, None, 0.0, 30.0], scale=2.0, default=10 →
    __effective_height = [24.0, 20.0, 20.0, 60.0].
    """
    from worker.services.shp_to_geojson import (
        EFFECTIVE_HEIGHT_COLUMN,
        transform_with_effective_height,
    )

    out_geojson = tmp_path / "out.geojson"
    transform_with_effective_height(
        sample_buildings_shp_with_nulls,
        out_path=out_geojson,
        height_column="HEIGHT_RAW",
        height_scale=2.0,
        height_default=10.0,
    )

    payload = json.loads(out_geojson.read_text(encoding="utf-8"))
    features = payload["features"]
    assert len(features) == 4

    effective = [feat["properties"][EFFECTIVE_HEIGHT_COLUMN] for feat in features]
    assert effective[0] == pytest.approx(24.0)   # 12.0 * 2.0
    assert effective[1] == pytest.approx(20.0)   # None → 10.0 * 2.0
    assert effective[2] == pytest.approx(20.0)   # 0.0 → 10.0 * 2.0
    assert effective[3] == pytest.approx(60.0)   # 30.0 * 2.0


# ---------------------------------------------------------------------------
# height_column 미존재 — ValueError + available 목록 포함
# ---------------------------------------------------------------------------


def test_transform_missing_height_column_raises(
    sample_buildings_shp: Path, tmp_path: Path
) -> None:
    """존재하지 않는 height_column 지정 → ValueError, message 에 available 컬럼 포함."""
    from worker.services.shp_to_geojson import transform_with_effective_height

    out_geojson = tmp_path / "missing.geojson"

    with pytest.raises(ValueError) as exc_info:
        transform_with_effective_height(
            sample_buildings_shp,
            out_path=out_geojson,
            height_column="NONEXISTENT",
        )

    msg = str(exc_info.value)
    assert "NONEXISTENT" in msg
    assert "available" in msg
    assert "HEIGHT" in msg  # 실제 존재하는 컬럼이 안내되어야 함

    # 실패 시 GeoJSON 도 만들지 말아야 함 (driver 가 빈 파일을 남기지 않게).
    # OGR GeoJSON driver 가 CreateDataSource 단계에서 빈 파일을 만들 가능성이
    # 있으므로 강제하지 않는다 — 단, 실패 사실만 검증.


# ---------------------------------------------------------------------------
# 회귀 — H024: NULL 필드는 type-default 로 채워 모든 피처가 동일 properties 키.
#   mago(GeoTools FeatureJSON) 가 첫 피처 schema 로 lock 하므로 NULL omit 이면
#   IllegalArgumentException: No such attribute 로 실패한다.
# ---------------------------------------------------------------------------


def test_transform_fills_null_fields_with_type_defaults(
    sample_buildings_shp_with_nulls: Path, tmp_path: Path
) -> None:
    """NULL 필드가 있어도 모든 피처의 properties 키 셋이 동일해야 한다."""
    from worker.services.shp_to_geojson import (
        EFFECTIVE_HEIGHT_COLUMN,
        transform_with_effective_height,
    )

    out_geojson = tmp_path / "null_fields.geojson"
    transform_with_effective_height(
        sample_buildings_shp_with_nulls,
        out_path=out_geojson,
        height_column="HEIGHT_RAW",
    )

    payload = json.loads(out_geojson.read_text(encoding="utf-8"))
    features = payload["features"]
    assert len(features) > 0

    # 첫 피처의 키 셋을 reference 로 잡고 모든 피처가 동일한지 확인.
    reference_keys = set(features[0]["properties"].keys())
    assert EFFECTIVE_HEIGHT_COLUMN in reference_keys
    for idx, feat in enumerate(features):
        keys = set(feat["properties"].keys())
        assert keys == reference_keys, (
            f"feature[{idx}] properties keys mismatch: "
            f"missing={reference_keys - keys}, extra={keys - reference_keys}"
        )
