"""worker.services.progress_parsers — 도구별 stdout 라인 → 진행률(0~1) 변환.

H027 contract §5 best-effort 정책:
- 매칭되지 않으면 ``None`` 반환.
- 호출자(파이프라인)는 ``None`` 이면 ``logger.line(...)``, 값이 있으면
  ``logger.progress(percent, raw_line)`` 으로 라우팅.

추가 패턴은 단순히 본 모듈에 정규식을 한 줄 더 더해 확장한다.
"""

from __future__ import annotations

import re
from typing import Optional


# ---------------------------------------------------------------------------
# gdal2tiles — "Generating Base Tiles:" 후 progress 표시가 모호하므로
# 본 phase 는 진행률 미발행 (라인만 forward). 확장 여지를 위해 함수만 유지.
# ---------------------------------------------------------------------------


def parse_gdal2tiles(_line: str) -> Optional[float]:
    """gdal2tiles 진행률은 본 phase 미지원 — 항상 None."""
    return None


# ---------------------------------------------------------------------------
# ctb-tile — 자체 progress 라인이 없음. 미발행.
# ---------------------------------------------------------------------------


def parse_ctb_tile(_line: str) -> Optional[float]:
    """ctb-tile 진행률 미발행."""
    return None


# ---------------------------------------------------------------------------
# mago-3d-tiler — "Process .* N/M" 류
# ---------------------------------------------------------------------------

# 다양한 mago 1.x 버전을 포괄하기 위한 느슨한 매칭. 예시:
#   "Process 12/30 ..."
#   "Tiling 5 / 24 polygons"
#   "[INFO] Processing 100/500"
_MAGO_NM_PATTERN = re.compile(
    r"(?:Process|Processing|Tiling)\b.*?(\d+)\s*/\s*(\d+)",
    re.IGNORECASE,
)


def parse_mago(line: str) -> Optional[float]:
    """mago-3d-tiler N/M 진행률."""
    if not line:
        return None
    m = _MAGO_NM_PATTERN.search(line)
    if not m:
        return None
    try:
        n = int(m.group(1))
        total = int(m.group(2))
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    return min(max(n / total, 0.0), 1.0)


# ---------------------------------------------------------------------------
# pg2b3dm — "Tile N of M" 또는 "N/M tiles"
# ---------------------------------------------------------------------------

_PG2B3DM_PATTERNS = (
    re.compile(r"Tile\s+(\d+)\s+of\s+(\d+)", re.IGNORECASE),
    re.compile(r"(\d+)\s*/\s*(\d+)\s+tiles", re.IGNORECASE),
    re.compile(r"Processing\s+tile\s+(\d+)\s*/\s*(\d+)", re.IGNORECASE),
)


def parse_pg2b3dm(line: str) -> Optional[float]:
    """pg2b3dm 진행률."""
    if not line:
        return None
    for pat in _PG2B3DM_PATTERNS:
        m = pat.search(line)
        if not m:
            continue
        try:
            n = int(m.group(1))
            total = int(m.group(2))
        except (TypeError, ValueError):
            return None
        if total <= 0:
            return None
        return min(max(n / total, 0.0), 1.0)
    return None


# ---------------------------------------------------------------------------
# ogr2ogr — progress 라인 없음 (있어도 -progress 옵션 안 씀)
# ---------------------------------------------------------------------------


def parse_ogr2ogr(_line: str) -> Optional[float]:
    """ogr2ogr 진행률 미발행."""
    return None


__all__ = [
    "parse_gdal2tiles",
    "parse_ctb_tile",
    "parse_mago",
    "parse_pg2b3dm",
    "parse_ogr2ogr",
]
