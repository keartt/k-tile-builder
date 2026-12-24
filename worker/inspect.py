"""worker.inspect — 벡터 입력의 컬럼 메타 사전 조회.

`POST /api/tilesets/inspect` (backend §8) 가 사용자에게 어떤 컬럼을 ``height_column``
으로 쓸지 선택하게 하려면 SHP/GeoJSON/GPKG 의 컬럼 목록과 샘플 값이 필요하다.
mago 빌드 자체에는 관여하지 않고, GDAL 의 ``osgeo.ogr`` 만으로 메타데이터를 뽑아
backend 가 그대로 응답한다.

참고:
- ``_workspace/backend_api_contract.md`` §10.1
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from osgeo import ogr, osr


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

# 벡터로 간주하는 확장자. 그 외(.glb/.gltf/.obj/.ifc 등)는 columns=[] 응답.
_VECTOR_EXTS: set[str] = {".shp", ".geojson", ".json", ".gpkg"}

# 첫 N 개 피처에서 sample_values 를 채운다.
_SAMPLE_LIMIT = 3

# 숫자형으로 간주할 OGR 필드 type name. mago 의 height column 후보 판별에 활용.
# osgeo 의 GetTypeName() 은 case sensitive 문자열을 돌려준다 (Real/Integer/...).
_NUMERIC_TYPE_NAMES: set[str] = {"Real", "Real64", "Integer", "Integer64"}


# ---------------------------------------------------------------------------
# 문자열 복원
# ---------------------------------------------------------------------------


def _recover_text(value: Any) -> Any:
    """OGR 이 CP949/EUC-KR DBF 를 UTF-8 로 잘못 디코딩해 만든 lone surrogate
    문자열을 원래 한글로 복원한다. surrogate 가 없으면 원본을 그대로 반환.

    한글(건물 등) SHP 의 DBF 는 대개 CP949/EUC-KR 인데, ``.cpg`` 나 LDID
    코드페이지 정보가 없으면 OGR 파이썬 바인딩이 non-UTF-8 바이트를
    surrogateescape 로 담아 돌려준다(예: 0xB0 → ``'\\udcb0'``). 이 문자열은
    JSON 직렬화가 불가능해 ``PydanticSerializationError`` 를 일으킨다.
    surrogateescape 로 원 바이트를 되살린 뒤 한국어 인코딩 우선으로 재디코딩.
    """
    if not isinstance(value, str):
        return value
    if not any("\ud800" <= ch <= "\udfff" for ch in value):
        return value
    raw = value.encode("utf-8", "surrogateescape")
    for enc in ("cp949", "euc-kr", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    # 어떤 인코딩으로도 복구 실패 — 최소한 직렬화 가능하도록 치환.
    return value.encode("utf-8", "replace").decode("utf-8")


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


def extract_shp_columns(path: Path) -> dict[str, Any]:
    """SHP/GeoJSON/GPKG 의 컬럼 메타데이터를 추출.

    Args:
        path: 단일 벡터 파일 경로 (절대/상대 무관). SHP 의 경우 같은 디렉토리에
            ``.shx/.dbf/.prj`` 사이드카가 있어야 한다.

    Returns:
        ``{"format": str, "columns": [...], "feature_count": int|None,
        "source_crs": str|None}`` 형태.

        - ``format``: 확장자에서 점 제거한 lowercase (``shp``/``geojson``/``json``/``gpkg``).
          비-벡터 입력이면 그 확장자(`glb`, `gltf`, `obj`, `ifc`, ...) 그대로.
        - ``columns``: FieldDefn 순서대로 ``{name, type, numeric, sample_values}``.
          비-벡터면 빈 리스트.
        - ``feature_count``: ``Layer.GetFeatureCount()`` — 모르면 ``None``.
        - ``source_crs``: ``Layer.GetSpatialRef()`` 에서 추출한 ``"EPSG:NNNN"``.
          미감지/EPSG 코드 부재 시 ``None``.

    Raises:
        RuntimeError: 벡터 확장자인데 OGR 이 dataset/layer 를 열지 못한 경우
            (손상 파일, 사이드카 부재 등). 호출자는 backend §8 가 정의한
            500 ``inspect failed: ...`` 응답으로 매핑한다.
    """
    p = Path(path)
    ext = p.suffix.lower()

    # 비-벡터 입력은 예외 없이 빈 컬럼으로 응답. backend §8 의 200 케이스.
    if ext not in _VECTOR_EXTS:
        return {
            "format": ext.lstrip("."),
            "columns": [],
            "feature_count": None,
            "source_crs": None,
        }

    dataset = None
    layer = None
    try:
        # ogr.Open(updatable=False). 손상 파일은 None 반환.
        dataset = ogr.Open(str(p))
        if dataset is None:
            raise RuntimeError(f"OGR failed to open vector dataset: {p}")

        # 첫 레이어만 사용. SHP/GeoJSON 단일 레이어 가정, GPKG 도 첫 테이블.
        if dataset.GetLayerCount() < 1:
            raise RuntimeError(f"OGR dataset has no layers: {p}")
        layer = dataset.GetLayer(0)
        if layer is None:
            raise RuntimeError(f"OGR GetLayer(0) returned None: {p}")

        layer_defn = layer.GetLayerDefn()
        field_count = layer_defn.GetFieldCount()

        # feature_count — ``-1`` 이면 모름 (일부 driver). None 으로 정규화.
        try:
            fc = layer.GetFeatureCount(force=1)
            feature_count: Optional[int] = int(fc) if fc is not None and fc >= 0 else None
        except Exception:  # noqa: BLE001 — driver 마다 예외 종류가 달라 catch-all
            feature_count = None

        # 컬럼 메타 + sample_values 동시 수집.
        # sample_values 는 첫 _SAMPLE_LIMIT 개 피처에서만.
        samples_by_field: list[list[Any]] = [[] for _ in range(field_count)]
        layer.ResetReading()
        for i, feat in enumerate(layer):
            if i >= _SAMPLE_LIMIT:
                break
            if feat is None:
                continue
            for fi in range(field_count):
                # IsFieldNull 은 OGR 1.11+ 에서 지원. 미지원 driver fallback 는 GetField.
                try:
                    is_null = feat.IsFieldNull(fi) if hasattr(feat, "IsFieldNull") else False
                except Exception:  # noqa: BLE001
                    is_null = False
                if is_null:
                    samples_by_field[fi].append(None)
                else:
                    try:
                        samples_by_field[fi].append(_recover_text(feat.GetField(fi)))
                    except Exception:  # noqa: BLE001 — 비정상 raw 데이터
                        samples_by_field[fi].append(None)

        columns: list[dict[str, Any]] = []
        for fi in range(field_count):
            fdefn = layer_defn.GetFieldDefn(fi)
            type_name = fdefn.GetTypeName()  # "Real" / "Integer" / "Integer64" / "String" / ...
            columns.append({
                "name": _recover_text(fdefn.GetName()),
                "type": type_name,
                "numeric": type_name in _NUMERIC_TYPE_NAMES,
                "sample_values": samples_by_field[fi],
            })

        source_crs = _extract_epsg_label(layer.GetSpatialRef())

        return {
            "format": ext.lstrip("."),
            "columns": columns,
            "feature_count": feature_count,
            "source_crs": source_crs,
        }
    finally:
        # OGR 핸들 정리. SWIG 객체는 명시 해제가 안전 (Windows 잠금/임시파일 방지).
        # layer 는 dataset 소유이므로 dataset 만 None 처리하면 충분.
        layer = None
        dataset = None


# ---------------------------------------------------------------------------
# 내부 헬퍼
# ---------------------------------------------------------------------------


def _extract_epsg_label(srs: Optional["osr.SpatialReference"]) -> Optional[str]:
    """OGR SpatialRef → ``"EPSG:NNNN"`` 라벨.

    1) ``AutoIdentifyEPSG()`` 시도 — WKT 만 있고 AUTHORITY 없는 케이스 보강
    2) ``GetAuthorityCode(None)`` 으로 정수 코드 추출
    3) 정수 변환 실패 / SRS 자체가 None → ``None``
    """
    if srs is None:
        return None
    try:
        # AutoIdentifyEPSG 는 매칭 시 0, 실패 시 비-0 반환. 실패해도 진행 가능.
        try:
            srs.AutoIdentifyEPSG()
        except Exception:  # noqa: BLE001 — 일부 SRS 는 raise. 결과만 시도.
            pass
        code = srs.GetAuthorityCode(None)
        if code is None:
            return None
        return f"EPSG:{int(code)}"
    except (TypeError, ValueError):
        return None


__all__ = ["extract_shp_columns"]
