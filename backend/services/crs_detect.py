"""GDAL 기반 좌표계 자동 감지 (`EPSG:NNNN` 또는 None)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from osgeo import gdal, osr


gdal.UseExceptions()


def detect_crs(file_path: Path) -> Optional[str]:
    """GeoTIFF 등의 EPSG 코드를 추출. 인식 실패 시 None."""
    try:
        ds = gdal.Open(str(file_path))
    except Exception:
        return None
    if ds is None:
        return None
    wkt = ds.GetProjection()
    if not wkt:
        return None
    srs = osr.SpatialReference()
    try:
        srs.ImportFromWkt(wkt)
    except Exception:
        return None
    epsg = srs.GetAuthorityCode(None)
    return f"EPSG:{epsg}" if epsg else None
