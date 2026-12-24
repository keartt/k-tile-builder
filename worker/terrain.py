"""worker.terrain — Terrain(quantized-mesh) 파이프라인.

``tumgis/ctb-quantized-mesh`` 컨테이너의 ``ctb-tile`` 을 2-pass 호출하여
quantized-mesh 타일 + ``layer.json`` 을 생성, Cesium ``CesiumTerrainProvider``
가 즉시 로드 가능한 디렉토리를 만든다.

참고: ``_workspace/infra_tool_invocations.md`` §2,
``.claude/skills/tile-pipeline-builder/references/terrain.md``,
``_workspace/h027_build_log_stream_contract.md`` §4 (stage 식별자).

좌표계: ``ctb-tile`` 은 재투영 불가 — 입력 DEM 의 임베드 SRS 를 그대로 쓴다.
EPSG:4326 입력이 가장 안정적이며, ``source_crs`` 인자는 contract 유지용 참고값.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from worker.metadata import bbox_from_geotiff, extract_terrain_metadata
from worker.runner import BuildResult, _tail
from worker.services.build_logger import BuildLogger
from worker.services.docker_env import docker_network_args, to_host_path
from worker.services.process_streaming import run_streaming
from worker.services.progress_parsers import parse_ctb_tile


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

CTB_IMAGE = "tumgis/ctb-quantized-mesh"

# terrain.md §정책: DEM 크기에 따라 수십 분~1시간 이상 소요 가능 → 2시간 여유.
TIMEOUT_SECONDS = 2 * 60 * 60  # 2시간

# H027 contract §4 stage 식별자.
STAGE_PASS1 = "terrain_pass1"
STAGE_PASS2 = "terrain_pass2"
STAGE_LAYER_PATCH = "terrain_layer_patch"


# ---------------------------------------------------------------------------
# 빌드 함수
# ---------------------------------------------------------------------------


def build_terrain(
    source_file_path: Path,
    output_path: Path,
    source_crs: Optional[str] = None,
    logger: Optional[BuildLogger] = None,
) -> BuildResult:
    """Terrain 타일 + ``layer.json`` 생성 (2-pass).

    Pass 1: ``ctb-tile -f Mesh -C -N -o /data/out /data/src/{file}``
        → ``{z}/{x}/{y}.terrain`` 생성.
    Pass 2: ``ctb-tile -l -o /data/out /data/src/{file}``
        → ``layer.json`` 생성. Cesium 이 진입점으로 요구.

    Args:
        source_file_path: DEM GeoTIFF 절대 경로. 좌표계 임베드 필수.
        output_path: 산출물 디렉토리 절대 경로. ``runner._ensure_clean_output_dir``
            로 이미 비워진 상태가 전제.
        source_crs: 입력 CRS 라벨 (참고용). ``ctb-tile`` 은 재투영을 지원하지
            않으므로 실제 빌드에는 입력 파일의 임베드 SRS 만 사용된다.
        logger: H027 BuildLogger. None 이면 라인 스트리밍 emit 없이 capture only.

    Returns:
        BuildResult.
    """
    del source_crs  # ctb-tile 은 재투영 불가 — 인자는 contract 유지를 위해서만 받음

    # 절대 경로 강제 — Docker bind mount 는 상대 경로 거부
    src = Path(source_file_path).resolve()
    out = Path(output_path).resolve()

    if not src.exists():
        msg = f"source file not found: {src}"
        if logger is not None:
            logger.error(msg)
        return BuildResult(
            status="failed",
            log="",
            error_message=msg,
        )

    src_dir = src.parent
    src_filename = src.name

    # Pass 1: 타일 메쉬 생성
    if logger is not None:
        logger.start(STAGE_PASS1)
    pass1_cmd = _ctb_cmd(
        src_dir,
        out,
        ["ctb-tile", "-f", "Mesh", "-C", "-N", "-o", "/data/out",
         f"/data/src/{src_filename}"],
    )
    rc1, log1, hint1 = run_streaming(
        pass1_cmd,
        timeout=TIMEOUT_SECONDS,
        logger=logger,
        progress_parser=parse_ctb_tile,
        label="ctb-tile (pass 1: mesh)",
    )
    if rc1 == -1 and hint1 is not None:
        return BuildResult(
            status="failed",
            log=_tail(log1, 200),
            error_message=hint1,
        )
    if rc1 != 0:
        return _failed_with_friendly_message(log1, rc1, "ctb-tile (pass 1)")

    # Pass 2: layer.json 생성. Cesium 이 이 파일을 진입점으로 사용.
    if logger is not None:
        logger.start(STAGE_PASS2)
    pass2_cmd = _ctb_cmd(
        src_dir,
        out,
        ["ctb-tile", "-l", "-o", "/data/out",
         f"/data/src/{src_filename}"],
    )
    rc2, log2, hint2 = run_streaming(
        pass2_cmd,
        timeout=TIMEOUT_SECONDS,
        logger=logger,
        progress_parser=parse_ctb_tile,
        label="ctb-tile (pass 2: layer.json)",
    )
    combined = (log1 or "") + "\n" + (log2 or "")
    log_tail = _tail(combined, 200)
    if rc2 == -1 and hint2 is not None:
        return BuildResult(
            status="failed",
            log=log_tail,
            error_message=hint2,
        )
    if rc2 != 0:
        return _failed_with_friendly_message(combined, rc2, "ctb-tile (pass 2)")

    # layer.json 후처리 — tumgis/ctb-quantized-mesh 이미지 버그 대응.
    # 이미지가 `-f Mesh` 로 quantized-mesh 타일을 만들면서도 layer.json 에는
    # `format: "heightmap-1.0"` 을 그대로 박아 넣어, Cesium 이 .terrain 바이트를
    # 65×65 heightmap 으로 해석하다 `RangeError: Invalid typed array length: 4225`
    # 를 던진다. 실측 산출물 키:
    #   {"tilejson":"2.1.0", "format":"heightmap-1.0", "schema":"tms",
    #    "tiles":["{z}/{x}/{y}.terrain?v={version}"], "extensions" 누락}
    # → format/extensions/scheme 을 quantized-mesh + octvertexnormals 로 정정.
    if logger is not None:
        logger.start(STAGE_LAYER_PATCH)
    _patch_layer_json(out, has_vertex_normals=True)
    if logger is not None:
        logger.line("layer.json patched (format=quantized-mesh-1.0, octvertexnormals)")

    # 성공 — 메타데이터 추출 (실패해도 raise 하지 않음)
    meta = extract_terrain_metadata(out)
    # ctb-tile 의 layer.json bounds 는 TMS 루트 영역(전 지구)을 돌려주는 경우가
    # 많아 DEM 의 실제 영역을 반영하지 못한다. 원천 GeoTIFF 의 geotransform 에서
    # 직접 산출한 4326 bbox 를 우선 사용하고, 실패 시에만 layer.json 으로 fallback.
    real_bbox = bbox_from_geotiff(src) or meta.get("bbox")

    return BuildResult(
        status="done",
        bbox=real_bbox,
        zoom_min=meta.get("zoom_min"),
        zoom_max=meta.get("zoom_max"),
        log=log_tail,
        error_message=None,
    )


# ---------------------------------------------------------------------------
# 내부 헬퍼
# ---------------------------------------------------------------------------


def _ctb_cmd(src_dir: Path, out_dir: Path, ctb_args: list[str]) -> list[str]:
    """공통 docker run prefix + ctb-tile 인자 = 완전한 subprocess 명령.

    backend 가 컨테이너에서 실행되는 경우 ``STORAGE_HOST_ROOT`` 가 설정되어
    bind mount path 는 호스트 절대 경로로 자동 변환된다 (docker_env.to_host_path).
    """
    return [
        "docker", "run", "--rm",
        "--platform", "linux/amd64",
        *docker_network_args(),
        "-v", f"{to_host_path(src_dir)}:/data/src:ro",
        "-v", f"{to_host_path(out_dir)}:/data/out",
        CTB_IMAGE,
        *ctb_args,
    ]


def _failed_with_friendly_message(combined_log: str, rc: int, label: str) -> BuildResult:
    """ctb-tile 비정상 종료 — 흔한 메시지를 사용자 친화 문구로 매핑."""
    low = combined_log.lower()
    if "unknown srs" in low or "unknown coordinate" in low:
        err = (
            f"{label} failed: DEM has unknown SRS. "
            "Re-export GeoTIFF with embedded projection (EPSG:4326 preferred) "
            "or warp via gdalwarp before upload."
        )
    elif "no georeferenc" in low or "there is no georeference" in low:
        err = (
            f"{label} failed: DEM has no georeference (no affine transform / GCPs). "
            "Re-export with embedded geo tags or upload sidecar (.tfw + .prj)."
        )
    elif "failed to open" in low or "unable to open" in low:
        err = (
            f"{label} failed: could not open source DEM inside container. "
            "Check file path and read permissions on the mounted volume."
        )
    else:
        err = f"{label} exited with code {rc}"
    return BuildResult(
        status="failed",
        log=_tail(combined_log, 200),
        error_message=err,
    )


def _patch_layer_json(output_dir: Path, has_vertex_normals: bool) -> None:
    """tumgis/ctb-quantized-mesh 의 layer.json 결함 보정.

    수정 항목:
      * ``format``    : ``heightmap-1.0`` → ``quantized-mesh-1.0``
      * ``extensions``: ``-N`` 사용 시 ``["octvertexnormals"]`` 추가 (없으면 생성)
      * ``schema``    : 오타 → ``scheme`` 로 재기록 (Cesium 표준 키)

    원본 누락/파싱 실패 시 silent skip — `build_terrain` 자체는 done 으로 유지.
    """
    layer_path = Path(output_dir) / "layer.json"
    if not layer_path.exists():
        return

    try:
        layer = json.loads(layer_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return

    if not isinstance(layer, dict):
        return

    changed = False

    # format 정정 — heightmap-1.0 만 quantized-mesh-1.0 로 바꾼다.
    # 이미 quantized-mesh-1.x 라면 유지.
    fmt = str(layer.get("format", ""))
    if fmt == "heightmap-1.0" or not fmt.startswith("quantized-mesh"):
        layer["format"] = "quantized-mesh-1.0"
        changed = True

    # schema → scheme (Cesium 이 읽는 정식 키). 둘 다 존재해도 무해하지만 정리.
    if "schema" in layer and "scheme" not in layer:
        layer["scheme"] = layer.pop("schema")
        changed = True

    # extensions: -N 으로 빌드했으면 octvertexnormals 명시. 이미 있으면 중복 회피.
    if has_vertex_normals:
        exts = layer.get("extensions")
        if not isinstance(exts, list):
            exts = []
        if "octvertexnormals" not in exts:
            exts.append("octvertexnormals")
            layer["extensions"] = exts
            changed = True

    # available[0] 에 DEM 이 걸친 루트 타일 하나만 기록된다. Cesium 은 available=false
    # 인 level-0 타일을 부모 없이 FAILED 처리해 그 반구 전체를 그리지 않는다(검은 우주).
    # ctb-tile 은 루트 타일 2개를 모두 만들므로 디스크에 있으면 둘 다 available 로 표기.
    avail = layer.get("available")
    root = [{"startX": 0, "startY": 0, "endX": 1, "endY": 0}]
    if (
        isinstance(avail, list)
        and avail
        and avail[0] != root
        and all((Path(output_dir) / "0" / str(x) / "0.terrain").exists() for x in (0, 1))
    ):
        avail[0] = root
        changed = True

    if not changed:
        return

    try:
        layer_path.write_text(json.dumps(layer), encoding="utf-8")
    except OSError:
        return


__all__ = [
    "build_terrain",
    "CTB_IMAGE",
    "TIMEOUT_SECONDS",
    "STAGE_PASS1",
    "STAGE_PASS2",
    "STAGE_LAYER_PATCH",
]
