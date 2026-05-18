"""worker.wmts — WMTS(2D 래스터) 파이프라인.

``osgeo/gdal:ubuntu-small-3.8.0`` 컨테이너 내부의 ``gdal2tiles.py`` 를
일회성(``docker run --rm``)으로 호출하여 ``{z}/{x}/{y}.png`` 디렉토리 구조를
생성한다.

참고:
- ``_workspace/infra_tool_invocations.md`` §1
- ``.claude/skills/tile-pipeline-builder/references/wmts.md``
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

from worker.metadata import extract_wmts_metadata
from worker.runner import BuildResult, _tail


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

GDAL_IMAGE = "osgeo/gdal:ubuntu-small-3.8.0"

# Phase 2: zoom 8–18 고정. 향후 params 로 override 가능하게 확장 예정.
ZOOM_RANGE = "8-18"

# PRD §10: mago/ctb 는 수십 분, 일반 GeoTIFF gdal2tiles 는 수 분이지만 여유.
TIMEOUT_SECONDS = 30 * 60  # 30분


# ---------------------------------------------------------------------------
# 빌드 함수
# ---------------------------------------------------------------------------


def build_wmts(
    source_file_path: Path,
    output_path: Path,
    source_crs: Optional[str] = None,
) -> BuildResult:
    """WMTS 타일 생성.

    Args:
        source_file_path: GeoTIFF 절대 경로.
        output_path: 산출물 디렉토리 절대 경로. ``runner._ensure_clean_output_dir``
            로 이미 비워진 상태가 전제.
        source_crs: 입력 CRS (``"EPSG:5186"`` 형식). 지정되면 ``--s_srs`` 로
            gdal2tiles 에 전달된다. 비어 있으면 입력 파일의 내장 SRS 에 의존.

    Returns:
        BuildResult.
    """
    # 절대 경로 강제 — Docker bind mount 는 상대 경로 거부
    src = Path(source_file_path).resolve()
    out = Path(output_path).resolve()

    if not src.exists():
        return BuildResult(
            status="failed",
            log="",
            error_message=f"source file not found: {src}",
        )

    src_dir = src.parent
    src_filename = src.name

    # source_crs 가 명시되어 있으면 --s_srs 로 전달. gdal2tiles 는 입력 파일에
    # SRS 가 없으면 "Input file has unknown SRS" 로 rc=2 종료하므로 필수.
    s_srs_args: list[str] = []
    crs_value = (source_crs or "").strip()
    if crs_value:
        s_srs_args = ["--s_srs", crs_value]

    cmd = [
        "docker",
        "run",
        "--rm",
        "--platform",
        "linux/amd64",
        "-v",
        f"{src_dir}:/data/src:ro",
        "-v",
        f"{out}:/data/out",
        GDAL_IMAGE,
        "gdal2tiles.py",
        "-z",
        ZOOM_RANGE,
        "-p",
        "mercator",
        "-w",
        "none",
        *s_srs_args,
        f"/data/src/{src_filename}",
        "/data/out",
    ]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            check=False,  # rc 검사는 아래에서 직접 수행
        )
    except subprocess.TimeoutExpired as exc:
        partial = (exc.stdout or "") + "\n" + (exc.stderr or "")
        if isinstance(partial, bytes):  # text=True 라 보통 str
            partial = partial.decode("utf-8", errors="replace")
        return BuildResult(
            status="failed",
            log=_tail(partial, 200),
            error_message=f"gdal2tiles timed out after {TIMEOUT_SECONDS}s",
        )
    except FileNotFoundError as exc:
        # docker CLI 자체가 없는 경우 (개발 환경 사고)
        return BuildResult(
            status="failed",
            log="",
            error_message=f"docker not available: {exc}",
        )

    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    log_tail = _tail(combined, 200)

    if proc.returncode != 0:
        # 자주 발생하는 케이스 — gdal2tiles 의 "unknown SRS" 메시지를 발췌해
        # 사용자가 source_crs 누락임을 즉시 알아채도록 한다.
        if "unknown SRS" in combined or "Input file has unknown SRS" in combined:
            err = (
                "gdal2tiles failed: source SRS unknown. "
                "Upload with explicit source_crs (e.g. EPSG:5186) or embed projection in the GeoTIFF."
            )
        elif "There is no georeference" in combined or "no georeference" in combined:
            err = (
                "gdal2tiles failed: GeoTIFF has no georeference (no affine transform / GCPs). "
                "Re-export with embedded geo tags, or upload sidecar files (.tfw + .prj / .aux.xml)."
            )
        else:
            err = f"gdal2tiles exited with code {proc.returncode}"
        return BuildResult(
            status="failed",
            log=log_tail,
            error_message=err,
        )

    # 성공 — 메타데이터 추출. 실패해도 raise 하지 않으며 None 으로 채워짐.
    meta = extract_wmts_metadata(out)

    return BuildResult(
        status="done",
        bbox=meta.get("bbox"),
        zoom_min=meta.get("zoom_min"),
        zoom_max=meta.get("zoom_max"),
        log=log_tail,
        error_message=None,
    )


__all__ = ["build_wmts", "GDAL_IMAGE", "ZOOM_RANGE", "TIMEOUT_SECONDS"]
