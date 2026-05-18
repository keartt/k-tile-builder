"""worker.metadata — 빌드 산출물에서 메타데이터(bbox/zoom) 추출.

Phase 2: WMTS 의 ``tilemapresource.xml``.
Phase 3: Terrain 의 ``layer.json`` (quantized-mesh).
Phase 4: 3D Tiles (mago) 의 ``tileset.json``.

어떤 실패도 raise 하지 않으며, 추출 불가 시
``{"bbox": None, "zoom_min": None, "zoom_max": None}`` 를 반환한다 —
호출자(``worker.wmts`` / ``worker.terrain`` / ``worker.mago``)가 None 을 그대로
``BuildResult`` 에 채워 넣는다.
"""

from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# 공개 API
# ---------------------------------------------------------------------------


def extract_wmts_metadata(output_path: Path) -> dict:
    """``tilemapresource.xml`` 을 파싱해 ``{bbox, zoom_min, zoom_max}`` 반환.

    Returns:
        - 성공: ``{"bbox": GeoJSON Polygon dict, "zoom_min": int, "zoom_max": int}``
        - 실패: ``{"bbox": None, "zoom_min": None, "zoom_max": None}``
    """
    empty = {"bbox": None, "zoom_min": None, "zoom_max": None}

    xml_path = Path(output_path) / "tilemapresource.xml"
    if not xml_path.exists():
        return empty

    try:
        tree = ET.parse(str(xml_path))
        root = tree.getroot()
    except (ET.ParseError, OSError):
        return empty

    bbox = _extract_bbox(root)
    zoom_min, zoom_max = _extract_zoom_range(root)

    return {
        "bbox": bbox,
        "zoom_min": zoom_min,
        "zoom_max": zoom_max,
    }


# ---------------------------------------------------------------------------
# 내부 헬퍼
# ---------------------------------------------------------------------------


def _extract_bbox(root: ET.Element) -> Optional[dict]:
    """``<BoundingBox minx miny maxx maxy/>`` → GeoJSON Polygon (EPSG:4326).

    ``<SRS>`` 또는 ``<TileMap profile>`` 로부터 좌표계를 추정해 mercator/3857 이면
    4326 으로 변환한다. 그 외(이미 4326)는 그대로 사용.
    실패 시 ``None``.
    """
    bbox_el = root.find("BoundingBox")
    if bbox_el is None:
        return None

    try:
        minx = float(bbox_el.get("minx"))
        miny = float(bbox_el.get("miny"))
        maxx = float(bbox_el.get("maxx"))
        maxy = float(bbox_el.get("maxy"))
    except (TypeError, ValueError):
        return None

    # 좌표계 추정
    srs_text = ""
    srs_el = root.find("SRS")
    if srs_el is not None and srs_el.text:
        srs_text = srs_el.text.strip()
    profile = (root.get("profile") or "").lower()

    # gdal2tiles는 profile=mercator일 때도 BoundingBox 값을 degree로 기록한다
    # (SRS 태그는 mercator를 가리켜도 실제 단위는 lat/lng). 따라서 값의 크기를
    # 1차 기준으로 본다: lat/lng 한계 내면 이미 4326이므로 변환하지 않는다.
    in_geo_range = (
        max(abs(minx), abs(maxx)) <= 180.0
        and max(abs(miny), abs(maxy)) <= 90.0
    )
    declared_mercator = (
        "3857" in srs_text
        or "900913" in srs_text
        or "mercator" in srs_text.lower()
        or profile == "mercator"
    )
    is_mercator = (not in_geo_range) and (
        declared_mercator
        or max(abs(minx), abs(maxx)) > 180.0
        or max(abs(miny), abs(maxy)) > 90.0
    )

    if is_mercator:
        try:
            from pyproj import Transformer
        except ImportError:
            return None
        try:
            transformer = Transformer.from_crs(
                "EPSG:3857", "EPSG:4326", always_xy=True
            )
            minx_ll, miny_ll = transformer.transform(minx, miny)
            maxx_ll, maxy_ll = transformer.transform(maxx, maxy)
        except Exception:  # noqa: BLE001 — pyproj 가 다양한 예외 던짐
            return None
        minx, miny, maxx, maxy = minx_ll, miny_ll, maxx_ll, maxy_ll

    # GeoJSON Polygon (closed ring, 5 points)
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [minx, miny],
                [maxx, miny],
                [maxx, maxy],
                [minx, maxy],
                [minx, miny],
            ]
        ],
    }


def _extract_zoom_range(root: ET.Element) -> tuple[Optional[int], Optional[int]]:
    """``<TileSets><TileSet order="N"/>...`` → (min, max) order."""
    tilesets_el = root.find("TileSets")
    if tilesets_el is None:
        return None, None

    orders: list[int] = []
    for ts in tilesets_el.findall("TileSet"):
        order_str = ts.get("order")
        if order_str is None:
            continue
        try:
            orders.append(int(order_str))
        except ValueError:
            continue

    if not orders:
        return None, None
    return min(orders), max(orders)


def extract_terrain_metadata(output_path: Path) -> dict:
    """``layer.json`` (quantized-mesh) → ``{bbox, zoom_min, zoom_max}``.

    layer.json 의 ``bounds`` 는 Cesium quantized-mesh 스펙상 EPSG:4326 의
    ``[west, south, east, north]`` 도(degree) 단위. 따라서 별도 좌표 변환
    없이 GeoJSON Polygon 으로 5점 closed ring 을 생성한다.

    ``zoom_max`` 결정:
        1. ``maxzoom`` 필드가 있으면 그 값.
        2. 없으면 ``available`` 배열의 길이 - 1
           (quantized-mesh 의 ``available`` 은 level 0..N 의 list of list).
        3. 그래도 없으면 ``None``.

    Returns:
        - 성공: ``{"bbox": GeoJSON Polygon dict, "zoom_min": 0, "zoom_max": int|None}``
        - 실패: ``{"bbox": None, "zoom_min": None, "zoom_max": None}``
    """
    empty = {"bbox": None, "zoom_min": None, "zoom_max": None}

    layer_path = Path(output_path) / "layer.json"
    if not layer_path.exists():
        return empty

    try:
        with open(layer_path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, json.JSONDecodeError):
        return empty

    bbox = _terrain_bbox(meta)
    zoom_max = _terrain_zoom_max(meta)

    # bounds 파싱이 완전히 실패한 경우, zoom 정보만으로는 의미가 적으므로
    # 호출자 입장에서 통일된 "전부 None" 상태를 돌려준다.
    if bbox is None and zoom_max is None:
        return empty

    return {
        "bbox": bbox,
        "zoom_min": 0,
        "zoom_max": zoom_max,
    }


def _terrain_bbox(meta: dict) -> Optional[dict]:
    """``bounds=[w,s,e,n]`` (EPSG:4326) → GeoJSON Polygon 5점 closed ring."""
    bounds = meta.get("bounds")
    if not isinstance(bounds, (list, tuple)) or len(bounds) < 4:
        return None
    try:
        west = float(bounds[0])
        south = float(bounds[1])
        east = float(bounds[2])
        north = float(bounds[3])
    except (TypeError, ValueError):
        return None

    return {
        "type": "Polygon",
        "coordinates": [
            [
                [west, south],
                [east, south],
                [east, north],
                [west, north],
                [west, south],
            ]
        ],
    }


def _terrain_zoom_max(meta: dict) -> Optional[int]:
    """``maxzoom`` 우선, 없으면 ``available`` 길이 - 1."""
    max_zoom = meta.get("maxzoom")
    if isinstance(max_zoom, int):
        return max_zoom
    if isinstance(max_zoom, str):
        try:
            return int(max_zoom)
        except ValueError:
            pass

    available = meta.get("available")
    if isinstance(available, list) and available:
        return len(available) - 1

    return None


# ---------------------------------------------------------------------------
# 3D Tiles (mago) — tileset.json
# ---------------------------------------------------------------------------


def extract_3dtiles_metadata(output_path: Path) -> dict:
    """``tileset.json`` → ``{bbox, zoom_min, zoom_max}``.

    bbox 산출:
      1. ``root.boundingVolume.region = [w, s, e, n, minH, maxH]``
         (lon/lat 은 radians, height 는 meter) → degrees 로 변환해
         GeoJSON Polygon 5점 closed ring 생성.
      2. root 에 region 이 없으면 ``root.children`` 을 재귀 순회하여 발견되는
         region 들의 union 을 사용 (mago 가 multi-root 로 출력하는 경우 대응 —
         `_workspace/infra_phase4_notes.md` §6).
      3. ``box`` 또는 ``sphere`` 만 있으면 ECEF → 4326 변환이 필요한데 Phase 4
         범위 밖이라 ``None`` 반환.

    zoom_min / zoom_max:
      3D Tiles 는 ``geometricError`` 기반 LOD 로 표현되어 zoom 개념과 직접
      대응되지 않는다 → 항상 ``None``.

    실패 (파일 없음 / JSON 파싱 실패 / 좌표 변환 결과가 위경도 범위 밖)
    시 모든 키 ``None``.
    """
    empty = {"bbox": None, "zoom_min": None, "zoom_max": None}

    ts_path = Path(output_path) / "tileset.json"
    if not ts_path.exists():
        return empty

    try:
        with open(ts_path, encoding="utf-8") as f:
            tileset = json.load(f)
    except (OSError, json.JSONDecodeError):
        return empty

    if not isinstance(tileset, dict):
        return empty
    root = tileset.get("root")
    if not isinstance(root, dict):
        return empty

    # 1차: root 자체의 region. 2차: children 을 재귀 순회해 union.
    regions: list[list[float]] = []
    _collect_regions(root, regions)
    if not regions:
        return empty

    bbox = _3dtiles_bbox_from_regions(regions)
    return {"bbox": bbox, "zoom_min": None, "zoom_max": None}


def _collect_regions(node: dict, out: list) -> None:
    """재귀적으로 ``boundingVolume.region`` 을 수집.

    ``box`` / ``sphere`` 만 있는 노드는 건너뛴다 (4326 변환은 별도 작업).
    """
    if not isinstance(node, dict):
        return
    bv = node.get("boundingVolume")
    if isinstance(bv, dict):
        region = bv.get("region")
        if isinstance(region, (list, tuple)) and len(region) >= 4:
            out.append(list(region))
    children = node.get("children")
    if isinstance(children, list):
        for child in children:
            _collect_regions(child, out)


def _3dtiles_bbox_from_regions(regions: list) -> Optional[dict]:
    """여러 region 의 union 을 GeoJSON Polygon 으로. 첫 region 만 있어도 동작."""
    norths: list[float] = []
    souths: list[float] = []
    easts: list[float] = []
    wests: list[float] = []
    for region in regions:
        try:
            w_rad = float(region[0])
            s_rad = float(region[1])
            e_rad = float(region[2])
            n_rad = float(region[3])
        except (TypeError, ValueError, IndexError):
            continue
        wests.append(math.degrees(w_rad))
        souths.append(math.degrees(s_rad))
        easts.append(math.degrees(e_rad))
        norths.append(math.degrees(n_rad))

    if not wests:
        return None

    west = min(wests)
    south = min(souths)
    east = max(easts)
    north = max(norths)

    # sanity — radians 가 비정상이거나 좌표계 오해석으로 위경도 범위를 벗어나면
    # reject. 호출자는 None 그대로 사용.
    if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0):
        return None
    if not (-90.0 <= south <= 90.0 and -90.0 <= north <= 90.0):
        return None
    if west > east or south > north:
        return None

    return {
        "type": "Polygon",
        "coordinates": [
            [
                [west, south],
                [east, south],
                [east, north],
                [west, north],
                [west, south],
            ]
        ],
    }


# ---------------------------------------------------------------------------
# 원천 파일 기반 bbox 추출 (산출물 메타데이터를 신뢰할 수 없는 경우의 fallback)
# ---------------------------------------------------------------------------


def bbox_from_geotiff(source_path: Path) -> Optional[dict]:
    """GeoTIFF 의 geotransform + SRS → EPSG:4326 GeoJSON Polygon.

    Phase 3 (Terrain) 에서 ``ctb-tile`` 이 생성하는 ``layer.json`` 의 ``bounds``
    는 TMS 루트 타일 영역(``[0, -90, 180, 90]``)이라 DEM 의 실제 영역을
    나타내지 못한다. 원천 GeoTIFF 의 geotransform 으로부터 직접 4개 코너를
    계산하고 필요 시 EPSG:4326 으로 재투영하여 진짜 bbox 를 산출한다.

    실패 시 (파일 없음 / GDAL 미가용 / identity geotransform / SRS 부재 등)
    ``None`` 반환. 호출자는 다른 소스(``layer.json`` 등)로 fallback 한다.
    """
    try:
        from osgeo import gdal, osr  # type: ignore[import-not-found]
    except ImportError:
        return None

    try:
        gdal.UseExceptions()
    except Exception:  # noqa: BLE001 — 옛 버전 호환 안전망
        pass

    try:
        ds = gdal.Open(str(source_path))
    except Exception:  # noqa: BLE001 — gdal 은 다양한 예외를 던짐
        return None
    if ds is None:
        return None

    gt = ds.GetGeoTransform()
    # GDAL 은 georef 없는 파일에 identity (0,1,0,0,0,1) 를 돌려준다 — 거부.
    if not gt or gt == (0.0, 1.0, 0.0, 0.0, 0.0, 1.0):
        return None

    width = ds.RasterXSize
    height = ds.RasterYSize

    def _px_to_geo(px: float, py: float) -> tuple[float, float]:
        x = gt[0] + px * gt[1] + py * gt[2]
        y = gt[3] + px * gt[4] + py * gt[5]
        return x, y

    corners = [
        _px_to_geo(0, 0),
        _px_to_geo(width, 0),
        _px_to_geo(width, height),
        _px_to_geo(0, height),
    ]

    wkt = ds.GetProjection()
    if not wkt:
        return None

    src_srs = osr.SpatialReference()
    try:
        src_srs.ImportFromWkt(wkt)
    except Exception:  # noqa: BLE001
        return None

    tgt_srs = osr.SpatialReference()
    try:
        tgt_srs.ImportFromEPSG(4326)
    except Exception:  # noqa: BLE001
        return None

    # GDAL ≥ 3 의 기본 axis order 는 좌표계 정의를 따른다 (4326 은 lat,lon).
    # GeoJSON 은 lon,lat 순서를 요구하므로 traditional GIS order 로 강제.
    src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    tgt_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    try:
        tx = osr.CoordinateTransformation(src_srs, tgt_srs)
        lonlat = [tx.TransformPoint(x, y)[:2] for x, y in corners]
    except Exception:  # noqa: BLE001
        return None

    xs = [pt[0] for pt in lonlat]
    ys = [pt[1] for pt in lonlat]
    west, east = min(xs), max(xs)
    south, north = min(ys), max(ys)

    # sanity — 변환 결과가 위경도 범위를 벗어나면 reject (좌표계 잘못 추정)
    if not (-180.0 <= west <= east <= 180.0 and -90.0 <= south <= north <= 90.0):
        return None

    return {
        "type": "Polygon",
        "coordinates": [
            [
                [west, south],
                [east, south],
                [east, north],
                [west, north],
                [west, south],
            ]
        ],
    }


__all__ = [
    "extract_wmts_metadata",
    "extract_terrain_metadata",
    "extract_3dtiles_metadata",
    "bbox_from_geotiff",
]
