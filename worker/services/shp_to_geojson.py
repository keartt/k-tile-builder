"""worker.services.shp_to_geojson — height_column 사전 처리 변환.

mago 는 SHP/GeoJSON/GPKG 의 ``-heightColumn <name>`` 으로 폴리곤별 높이를 받는다.
사용자가 지정한 컬럼을 **그대로** 넘기면 다음 두 가지 문제가 있다:

1. NULL/0 인 피처는 mago 가 0m 박스로 생성 → 결과가 비어 보임.
2. 층수(``FLOORS``) 같은 비-미터 단위 컬럼을 그대로 쓰면 LOD1 박스가 1m 짜리로 나옴.

이를 해결하기 위해 worker 가 **GeoJSON 으로 ogr 변환을 한 번 수행**하면서
``__effective_height = (raw if raw not in (None, 0, 0.0) else height_default) * height_scale``
컬럼을 주입한 뒤, mago 에는 그 컬럼명을 ``-heightColumn`` 으로 넘긴다.

참고:
- ``_workspace/backend_api_contract.md`` §9, §10.2
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Optional

from osgeo import ogr

if TYPE_CHECKING:
    from worker.services.build_logger import BuildLogger


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

# mago 가 받게 될 새 컬럼명. 사용자의 원본 컬럼명과 충돌 가능성을 낮추기 위해
# 더블 언더스코어 prefix 사용 (SHP 의 .dbf 컬럼명 길이 제한 10자 — GeoJSON 만
# 만들 것이므로 길이 제약 없음).
EFFECTIVE_HEIGHT_COLUMN = "__effective_height"


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


def transform_with_effective_height(
    source_path: Path,
    *,
    out_path: Path,
    height_column: str,
    height_scale: float = 1.0,
    height_default: float = 0.0,
    altitude_column: Optional[str] = None,
    logger: "Optional[BuildLogger]" = None,
) -> Path:
    """source 벡터를 GeoJSON 으로 변환하면서 ``__effective_height`` 컬럼 주입.

    Args:
        source_path: 원천 SHP/GeoJSON/GPKG 파일 경로. SHP 의 경우 같은 디렉토리에
            ``.shx/.dbf/.prj`` 사이드카가 있어야 한다.
        out_path: 출력 GeoJSON 파일 경로. 이미 존재하면 OGR GeoJSON driver 가
            거부하므로 호출자가 사전 정리하거나 처음부터 사용되지 않은 경로를
            지정한다.
        height_column: 원천 데이터 안의 높이 속성 컬럼명. .dbf 에 존재하지 않으면
            ``ValueError`` 를 raise.
        height_scale: ``__effective_height`` 계산 시 곱셈 계수. 층수×3m 등 단위
            변환용. 기본 ``1.0``.
        height_default: 원천 값이 ``None`` 또는 ``0`` 일 때 사용할 fallback.
            기본 ``0.0``.
        altitude_column: 본 변환에서는 검증/주입을 수행하지 않는다 (mago 의 절대
            고도 컬럼은 변환 없이 그대로 전달). 시그니처에만 보존해 호출자가
            한 번에 정보를 모아 둘 수 있게 한다.
        logger: H027 BuildLogger. 진행 라인을 emit. None 이면 무시.

    Returns:
        실제 GeoJSON 이 작성된 경로 (``out_path`` 와 동일).

    Raises:
        ValueError: ``height_column`` 이 원천 dbf 에 존재하지 않을 때, 그리고
            ``altitude_column`` 이 명시되었는데 존재하지 않을 때.
        RuntimeError: OGR 가 source/out dataset 을 열지 못한 경우 (사이드카
            부재, 디스크 오류 등).
    """
    src = Path(source_path).resolve()
    out = Path(out_path).resolve()

    if not src.exists():
        raise RuntimeError(f"source file not found: {src}")

    # 출력 부모 디렉토리 보장 — OGR GeoJSON driver 는 디렉토리 생성을 안 해줌.
    out.parent.mkdir(parents=True, exist_ok=True)
    # 같은 경로에 기존 파일이 있으면 GeoJSON driver 가 "already exists" 로 거부.
    if out.exists():
        out.unlink()

    src_ds = None
    src_layer = None
    out_ds = None
    out_layer = None
    try:
        src_ds = ogr.Open(str(src))
        if src_ds is None:
            raise RuntimeError(f"OGR failed to open source: {src}")
        if src_ds.GetLayerCount() < 1:
            raise RuntimeError(f"OGR source has no layers: {src}")
        src_layer = src_ds.GetLayer(0)
        if src_layer is None:
            raise RuntimeError(f"OGR GetLayer(0) returned None: {src}")

        src_defn = src_layer.GetLayerDefn()
        src_field_count = src_defn.GetFieldCount()
        src_field_names = [src_defn.GetFieldDefn(i).GetName() for i in range(src_field_count)]
        src_field_indices = {name: i for i, name in enumerate(src_field_names)}

        if height_column not in src_field_indices:
            raise ValueError(
                f"height_column not found: {height_column!r}; available: {src_field_names!r}"
            )
        if altitude_column and altitude_column not in src_field_indices:
            raise ValueError(
                f"altitude_column not found: {altitude_column!r}; available: {src_field_names!r}"
            )

        # GeoJSON driver 생성. SRS 는 원본 그대로 복사 (mago 가 ``-crs`` 로
        # 별도 지정하므로 4326 이 아니어도 무해).
        driver = ogr.GetDriverByName("GeoJSON")
        if driver is None:
            raise RuntimeError("OGR GeoJSON driver not available")
        out_ds = driver.CreateDataSource(str(out))
        if out_ds is None:
            raise RuntimeError(f"OGR failed to create GeoJSON dataset: {out}")

        # SRS / geometry type 은 원본 그대로 복사
        src_srs = src_layer.GetSpatialRef()
        out_layer = out_ds.CreateLayer(
            "features",
            srs=src_srs,
            geom_type=src_layer.GetGeomType(),
        )
        if out_layer is None:
            raise RuntimeError("OGR CreateLayer failed for GeoJSON output")

        # 원본 필드 전부 복사
        for i in range(src_field_count):
            fdefn = src_defn.GetFieldDefn(i)
            new_field = ogr.FieldDefn(fdefn.GetName(), fdefn.GetType())
            new_field.SetWidth(fdefn.GetWidth())
            new_field.SetPrecision(fdefn.GetPrecision())
            if out_layer.CreateField(new_field) != 0:
                raise RuntimeError(
                    f"OGR CreateField failed for {fdefn.GetName()!r} on GeoJSON output"
                )

        # 새 __effective_height 필드 추가 (Real)
        eff_field = ogr.FieldDefn(EFFECTIVE_HEIGHT_COLUMN, ogr.OFTReal)
        if out_layer.CreateField(eff_field) != 0:
            raise RuntimeError(
                f"OGR CreateField failed for {EFFECTIVE_HEIGHT_COLUMN!r}"
            )

        out_defn = out_layer.GetLayerDefn()

        # 피처 총수 — 진행률 emit 용. 일부 driver(특히 GeoJSON stream)에서 -1
        # 을 돌려줄 수 있으므로 0 미만이면 진행률 비활성.
        try:
            feature_count = src_layer.GetFeatureCount()
        except Exception:  # noqa: BLE001
            feature_count = -1

        if logger is not None:
            logger.line(
                f"OGR transform start: features={feature_count} "
                f"fields={src_field_count} height_column={height_column!r}"
            )

        # 피처 순회 — 모든 원본 필드 복사 + __effective_height 계산
        src_layer.ResetReading()
        processed = 0
        last_pct: Optional[float] = None
        for feat in src_layer:
            if feat is None:
                continue
            new_feat = ogr.Feature(out_defn)
            geom = feat.GetGeometryRef()
            if geom is not None:
                # Clone — 원본 dataset 이 사라져도 안전하게 유지
                new_feat.SetGeometry(geom.Clone())

            # 원본 필드 복사. NULL 은 type-default 로 채워 GeoJSON properties
            # 키 셋이 모든 피처에서 동일하게 유지되도록 강제한다.
            # 이유: OGR GeoJSON driver 는 NULL 필드를 properties 에서 omit 하는데,
            # mago(GeoTools FeatureJSON) 는 첫 피처의 properties 로 schema 를
            # 잠그고 후속 피처에 새 키가 나오면 ``IllegalArgumentException:
            # No such attribute`` 로 실패한다. 첫 피처가 우연히 NULL 이 많은
            # 케이스를 차단하려면 모든 피처에 모든 키를 출력해야 한다.
            for i in range(src_field_count):
                fdefn_i = src_defn.GetFieldDefn(i)
                ftype = fdefn_i.GetType()
                try:
                    is_null = (
                        feat.IsFieldNull(i) if hasattr(feat, "IsFieldNull") else False
                    )
                except Exception:  # noqa: BLE001
                    is_null = False

                if is_null:
                    _set_type_default(new_feat, i, ftype)
                else:
                    try:
                        new_feat.SetField(i, feat.GetField(i))
                    except Exception:  # noqa: BLE001 — 비정상 raw 는 type-default 로
                        _set_type_default(new_feat, i, ftype)

            # __effective_height 계산: None/0/0.0 → height_default, 그 후 ×scale
            raw = _read_height_value(feat, src_field_indices[height_column])
            effective = _compute_effective_height(
                raw=raw,
                height_default=height_default,
                height_scale=height_scale,
            )
            new_feat.SetField(EFFECTIVE_HEIGHT_COLUMN, float(effective))

            if out_layer.CreateFeature(new_feat) != 0:
                raise RuntimeError("OGR CreateFeature failed during GeoJSON write")
            new_feat = None

            processed += 1
            # 진행률 emit — 10% 단위로만 emit 해 spam 회피.
            if logger is not None and feature_count > 0:
                pct = processed / feature_count
                bucket = round(pct * 10) / 10  # 0.1 단위 quantize
                if last_pct is None or bucket > last_pct:
                    logger.progress(pct, f"feature {processed}/{feature_count}")
                    last_pct = bucket

        if logger is not None:
            logger.line(f"OGR transform done: wrote {processed} feature(s) → {out}")

        return out
    finally:
        # 정리 순서 중요: feature → layer → dataset
        out_layer = None
        out_ds = None
        src_layer = None
        src_ds = None


# ---------------------------------------------------------------------------
# 내부 헬퍼
# ---------------------------------------------------------------------------


def _read_height_value(feat: "ogr.Feature", field_index: int) -> Optional[float]:
    """피처의 height 컬럼 raw 값을 ``float|None`` 으로 정규화."""
    try:
        is_null = (
            feat.IsFieldNull(field_index) if hasattr(feat, "IsFieldNull") else False
        )
    except Exception:  # noqa: BLE001
        is_null = False
    if is_null:
        return None
    try:
        raw = feat.GetField(field_index)
    except Exception:  # noqa: BLE001
        return None
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _set_type_default(feat: "ogr.Feature", field_index: int, ogr_field_type: int) -> None:
    """NULL/이상치 필드를 type 별 default 로 강제 채워 GeoJSON properties 키를 보존.

    - ``OFTInteger`` / ``OFTInteger64`` → ``0``
    - ``OFTReal``                       → ``0.0``
    - ``OFTString``                     → ``""``
    - ``OFTDate`` / ``OFTDateTime`` / ``OFTTime`` → ``"1970/01/01"`` (mago 미사용 컬럼)
    - 기타 (Binary, IntegerList 등)     → 그대로 NULL 유지 (GeoJSON 에 미출력 가능)
    """
    if ogr_field_type in (ogr.OFTInteger, ogr.OFTInteger64):
        feat.SetField(field_index, 0)
    elif ogr_field_type == ogr.OFTReal:
        feat.SetField(field_index, 0.0)
    elif ogr_field_type == ogr.OFTString:
        feat.SetField(field_index, "")
    elif ogr_field_type in (ogr.OFTDate, ogr.OFTDateTime, ogr.OFTTime):
        feat.SetField(field_index, "1970/01/01")
    # 그 외 타입은 mago LOD1 흐름에서 등장하지 않으므로 skip.


def _compute_effective_height(
    *,
    raw: Optional[float],
    height_default: float,
    height_scale: float,
) -> float:
    """``effective = (raw if raw not in (None, 0, 0.0) else height_default) * height_scale``."""
    if raw is None or raw == 0 or raw == 0.0:
        base = float(height_default)
    else:
        base = float(raw)
    return base * float(height_scale)


__all__ = [
    "EFFECTIVE_HEIGHT_COLUMN",
    "transform_with_effective_height",
]
