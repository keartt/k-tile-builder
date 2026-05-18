"""worker.runner — 타일 빌드 진입점.

backend는 ``from worker.runner import build_tile`` 로 가져와 호출한다.
``build_tile`` 은 ``tile_type`` 에 따라 적절한 파이프라인 함수로 분기하고,
실패 시에도 예외를 던지지 않고 ``BuildResult`` 를 돌려준다.

참조:
- ``.claude/skills/tileset-schema/SKILL.md`` §6
- ``_workspace/worker_pipeline_contract.md``
"""

from __future__ import annotations

import shutil
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional
from uuid import UUID


# ---------------------------------------------------------------------------
# BuildResult
# ---------------------------------------------------------------------------


@dataclass
class BuildResult:
    """worker → backend 빌드 결과 표준 컨테이너.

    tileset-schema §6 와 정확히 동일한 필드 집합을 가진다.

    Attributes:
        status: ``"done"`` 또는 ``"failed"``.
        bbox: GeoJSON Polygon dict (4326). 실패 시 ``None``.
        zoom_min: 최소 zoom level. 실패/미지원 시 ``None``.
        zoom_max: 최대 zoom level. 실패/미지원 시 ``None``.
        log: subprocess stdout/stderr 합본 — **마지막 200줄만** 보존.
        error_message: 실패 사유. 성공 시 ``None``.
    """

    status: Literal["done", "failed"]
    bbox: Optional[dict] = None
    zoom_min: Optional[int] = None
    zoom_max: Optional[int] = None
    log: str = ""
    error_message: Optional[str] = None

    def to_dict(self) -> dict:
        """직렬화용 dict 변환 (backend가 그대로 DB에 반영 가능)."""
        return asdict(self)


# ---------------------------------------------------------------------------
# 내부 유틸
# ---------------------------------------------------------------------------


def _tail(text: str, n: int = 200) -> str:
    """문자열의 마지막 ``n`` 줄만 반환."""
    if not text:
        return ""
    lines = text.splitlines()
    return "\n".join(lines[-n:])


def _ensure_clean_output_dir(output_path: Path) -> None:
    """재빌드 안전: 출력 디렉토리가 존재하면 삭제 후 재생성."""
    if output_path.exists():
        shutil.rmtree(output_path, ignore_errors=True)
    output_path.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


def build_tile(
    tileset_id: UUID | str,
    tile_type: str,
    source_file_path: str | Path,
    output_path: str | Path,
    source_crs: Optional[str] = None,
    output_crs: str = "EPSG:4326",
    params: Optional[dict[str, Any]] = None,
) -> BuildResult:
    """타일셋 단건 빌드.

    ``tile_type`` 에 따라:
      * ``"wmts"``               → ``worker.wmts.build_wmts`` 호출
      * ``"terrain"``            → ``worker.terrain.build_terrain`` 호출
      * ``"3dtiles_mago"``       → ``worker.mago.build_mago`` 호출
      * ``"3dtiles_pg2b3dm"``    → Phase 5 미구현 (failed)
      * 그 외                     → 알 수 없는 tile_type (failed)

    어떤 예외도 호출자(backend)로 전파되지 않는다. 모두 catch 하여
    ``BuildResult(status="failed", error_message=..., log=traceback)`` 으로
    감싼다.

    Args:
        tileset_id: tileset UUID. 로그/디버깅 식별자.
        tile_type: ``tileset-schema`` §1 enum.
        source_file_path: 원천 파일 경로 (절대/상대 모두 허용 — 내부에서 resolve).
        output_path: 산출물 디렉토리 (절대/상대 모두 허용 — 내부에서 resolve).
            기존 내용이 있으면 ``rm -rf`` 후 재생성한다.
        source_crs: 입력 CRS (``"EPSG:5186"`` 형식). WMTS의 경우 gdal2tiles 가
            입력 GeoTIFF의 SRS를 자동 사용하므로 ``None`` 도 허용.
        output_crs: 출력 CRS. 기본 ``"EPSG:4326"``.
        params: tile_type 별 추가 옵션. Phase 2 WMTS 에서는 사용하지 않음
            (zoom 8–18 고정).

    Returns:
        BuildResult.
    """
    # 절대 경로 보장 (Docker bind mount 는 절대 경로만 허용)
    src = Path(source_file_path).resolve()
    out = Path(output_path).resolve()

    try:
        # 출력 디렉토리 초기화 — 분기 전에 수행 (재빌드 안전)
        _ensure_clean_output_dir(out)

        if tile_type == "wmts":
            # 지연 import — terrain/3dtiles_* 호출 시 worker.wmts 의존성을
            # 로드하지 않게 (역으로 그 반대도 마찬가지)
            from worker.wmts import build_wmts

            return build_wmts(src, out, source_crs)

        if tile_type == "terrain":
            # 지연 import — Phase 3 추가
            from worker.terrain import build_terrain

            return build_terrain(src, out, source_crs)

        if tile_type == "3dtiles_mago":
            # 지연 import — Phase 4 추가
            from worker.mago import build_mago

            return build_mago(src, out, source_crs, params)

        if tile_type == "3dtiles_pg2b3dm":
            return BuildResult(
                status="failed",
                bbox=None,
                zoom_min=None,
                zoom_max=None,
                log="",
                error_message="3dtiles_pg2b3dm not implemented in Phase 4",
            )

        return BuildResult(
            status="failed",
            bbox=None,
            zoom_min=None,
            zoom_max=None,
            log="",
            error_message=f"unknown tile_type: {tile_type!r}",
        )

    except Exception as exc:  # noqa: BLE001 — 의도된 catch-all
        tb = traceback.format_exc()
        return BuildResult(
            status="failed",
            bbox=None,
            zoom_min=None,
            zoom_max=None,
            log=_tail(tb, 200),
            error_message=str(exc) or exc.__class__.__name__,
        )


__all__ = ["BuildResult", "build_tile"]
