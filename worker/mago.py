"""worker.mago — 3D Tiles 파이프라인 (mago-3d-tiler).

``gaia3d/mago-3d-tiler:latest`` 컨테이너를 일회성(``docker run --rm``)으로
호출하여 SHP/glTF/GLB/IFC/OBJ/DAE/3DS/GeoJSON/KML 등을 Cesium 3D Tiles
(``tileset.json`` + ``content/*.b3dm``)로 변환한다.

참고:
- ``_workspace/infra_tool_invocations.md`` §3
- ``.claude/skills/tile-pipeline-builder/references/3dtiles-mago.md``
- ``_workspace/h027_build_log_stream_contract.md`` §4 (stage 식별자)

좌표계: mago 는 ``-crs <EPSG_int>`` 로 입력 좌표계를 받고 내부에서 Cesium 표준
(WGS84 ECEF)로 자동 변환한다. SHP 의 ``.prj`` 가 있으면 그 값이 우선 적용되므로
``source_crs`` 미지정 시 ``4326`` 으로 폴백해도 무해.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from worker.metadata import extract_3dtiles_metadata
from worker.runner import BuildResult, _tail
from worker.services.build_logger import BuildLogger
from worker.services.docker_env import docker_network_args, to_host_path
from worker.services.process_streaming import run_streaming
from worker.services.progress_parsers import parse_mago
from worker.services.shp_to_geojson import (
    EFFECTIVE_HEIGHT_COLUMN,
    transform_with_effective_height,
)


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

MAGO_IMAGE = "gaia3d/mago-3d-tiler:latest"

# 3dtiles-mago.md §흔한 문제: mago jar 가 큰 SHP/IFC 에서 OOM 빈발 →
# Xmx4g 로 출발. 환경 변수 형태로 컨테이너에 주입하면 jar 가 자동 인식.
JAVA_TOOL_OPTIONS = "-Xmx4g"

# PRD §10: mago/ctb 는 수십 분 가능 → 1시간 여유.
TIMEOUT_SECONDS = 60 * 60  # 1시간

# H027 contract §4 stage 식별자.
# - mago_unpack: 향후 zip 자동 해제 단계가 추가될 때 사용 (현재는 backend 가 처리).
# - mago_shp_to_geojson: SHP/GeoJSON/GPKG + height_column 명시 시 pre-process.
# - mago_tiler: 실제 mago-3d-tiler Docker 호출.
STAGE_UNPACK = "mago_unpack"
STAGE_SHP_TO_GEOJSON = "mago_shp_to_geojson"
STAGE_TILER = "mago_tiler"

# 확장자 → mago ``-inputType`` 매핑. 키는 모두 lowercase 점 포함.
# mago 1.15.7 실측(`_workspace/infra_phase4_notes.md` §2): `dae`/`ifc` 는 제거,
# `fbx`/`las`/`laz`/`gpkg` 가 신규 지원.
_INPUT_TYPE_MAP: dict[str, str] = {
    ".shp": "shp",
    ".geojson": "geojson",
    ".json": "geojson",  # mago 는 GeoJSON 을 .json 으로도 받음
    ".gltf": "gltf",
    ".glb": "glb",
    ".obj": "obj",
    ".3ds": "3ds",
    ".kml": "kml",
    ".fbx": "fbx",
    ".las": "las",
    ".laz": "laz",
    ".gpkg": "gpkg",
}

# inputType 별 ``-heightColumn`` / ``-altitudeColumn`` 지원 여부. SHP/GeoJSON/GPKG
# 처럼 2D 폴리곤 + 높이 속성 기반 LOD1 박스 생성에만 의미가 있다.
_HEIGHT_COLUMN_TYPES = {"shp", "geojson", "gpkg"}


# ---------------------------------------------------------------------------
# 빌드 함수
# ---------------------------------------------------------------------------


def build_mago(
    source_file_path: Path,
    output_path: Path,
    source_crs: Optional[str] = None,
    params: Optional[dict] = None,
    logger: Optional[BuildLogger] = None,
) -> BuildResult:
    """3D Tiles 생성 (mago-3d-tiler).

    Args:
        source_file_path: 원천 파일 절대 경로. SHP 의 경우 ``.shx/.dbf/.prj/.cpg``
            사이드카가 동일 디렉토리에 있어야 한다 (mago 가 전체 디렉토리를 스캔).
        output_path: 산출물 디렉토리 절대 경로. ``runner._ensure_clean_output_dir``
            로 이미 비워진 상태가 전제.
        source_crs: 입력 CRS 라벨 (``"EPSG:5186"`` 등). ``None``/빈 문자열이면
            ``EPSG:4326`` 으로 fallback — SHP 의 ``.prj`` 가 있으면 mago 가 그 값을
            우선 사용하므로 안전.
        params: tile_type 별 추가 옵션. (백엔드 §9 build_params 와 1:1)
            - ``height_column`` (str): SHP/GeoJSON/GPKG 의 높이 속성 컬럼명.
              **default 없음** — 미지정 시 mago 기본 ``"height"`` (lowercase) 가
              그대로 사용된다. 한국 SHP 가 ``HEIGHT`` 같은 대문자면 명시 필수.
              **명시되면 worker 가 ogr 로 GeoJSON pre-process** 를 수행하면서
              ``__effective_height`` 컬럼을 주입하고, mago 에는 그 컬럼명을
              ``-heightColumn`` 으로 넘긴다.
            - ``height_scale`` (float): ``__effective_height`` 계산 시 곱셈
              계수. 층수→m 변환 (예: ``3.0``) 등에 사용. 기본 ``1.0``.
            - ``height_default`` (float): 원천 컬럼 값이 ``NULL`` 또는 ``0`` 일
              때 fallback. 기본 ``0.0``.
            - ``altitude_column`` (str): 절대 고도 컬럼명. 변환 없이 그대로
              mago ``-altitudeColumn`` 으로 전달. 미지정 시 mago 기본
              ``"altitude"`` 사용 — 컬럼이 없으면 지표 0 가정.
        logger: H027 BuildLogger. None 이면 라인 스트리밍 emit 없이 capture only.

    Returns:
        BuildResult.
    """
    # 절대 경로 강제 — Docker bind mount 는 상대 경로 거부.
    src = Path(source_file_path).resolve()
    out = Path(output_path).resolve()
    params = params or {}

    if not src.exists():
        msg = f"source file not found: {src}"
        if logger is not None:
            logger.error(msg)
        return BuildResult(
            status="failed",
            log="",
            error_message=msg,
        )

    # 확장자 → inputType 자동 감지
    ext = src.suffix.lower()
    input_type = _INPUT_TYPE_MAP.get(ext)
    if input_type is None:
        msg = f"unsupported mago input extension: {ext or '(none)'}"
        if logger is not None:
            logger.error(msg)
        return BuildResult(
            status="failed",
            log="",
            error_message=msg,
        )

    # source_crs → EPSG 정수 추출. None/빈 문자열은 4326 fallback.
    epsg_int = _normalize_crs_to_epsg(source_crs) or 4326

    # SHP / GeoJSON / GPKG 의 경우 사용자가 ``height_column`` 을 명시했으면
    # ogr 로 GeoJSON pre-process 를 수행 — null/0 fallback + scale 을 반영한
    # ``__effective_height`` 컬럼을 주입한 GeoJSON 으로 mago 를 호출한다.
    # (백엔드 §9, §10.2 단일 진실)
    effective_src = src
    effective_input_type = input_type
    if (
        input_type in _HEIGHT_COLUMN_TYPES
        and params.get("height_column")
    ):
        if logger is not None:
            logger.start(STAGE_SHP_TO_GEOJSON)
            logger.line(
                f"preprocess height_column={params.get('height_column')!r} "
                f"scale={params.get('height_scale', 1.0)} "
                f"default={params.get('height_default', 0.0)}"
            )
        try:
            effective_src = _preprocess_height_geojson(src, out, params, logger=logger)
            effective_input_type = "geojson"
            if logger is not None:
                logger.line(f"wrote {effective_src}")
        except ValueError as exc:
            # height_column 미존재 등 — 사용자 책임. mago 진입 안 함.
            msg = f"height_column preprocess failed: {exc}"
            if logger is not None:
                logger.error(msg)
            return BuildResult(
                status="failed",
                log="",
                error_message=msg,
            )
        except Exception as exc:  # noqa: BLE001 — ogr/IO 실패 모두 friendly 매핑
            msg = f"height_column preprocess failed: {exc}"
            if logger is not None:
                logger.error(msg)
            return BuildResult(
                status="failed",
                log="",
                error_message=msg,
            )

    # SHP 사이드카가 함께 있어야 하므로 mago 에는 디렉토리(``-input /data/src``)를
    # 통째로 넘긴다 (references 3dtiles-mago.md §SHP 입력 처리). GeoJSON 으로
    # 변환된 경우에도 동일 — 변환 파일이 있는 디렉토리를 마운트한다.
    src_dir = effective_src.parent

    # `_workspace/infra_phase4_notes.md` §1/§3/§4/§5 실측 반영:
    # - `--platform linux/amd64` 강제하지 않음 (multi-arch manifest, Apple Silicon
    #   에서 arm64 native 자동 선택. ctb 와 반대 정책).
    # - source mount 에 `:ro` 붙이지 않음 — mago 는 input path 의 writable 여부를
    #   검증해 `:ro` 면 `path is not writable` 로 즉사한다.
    # - `-tilesVersion 1.0 -outputType b3dm` 명시 — 기본 1.1 은 content 가 .glb
    #   로 떨어져 backend MIME(.b3dm 기준) 및 검증 코드와 불일치.
    cmd = [
        "docker", "run", "--rm",
        *docker_network_args(),
        "-e", f"JAVA_TOOL_OPTIONS={JAVA_TOOL_OPTIONS}",
        "-v", f"{to_host_path(src_dir)}:/data/src",
        "-v", f"{to_host_path(out)}:/data/out",
        MAGO_IMAGE,
        "-input", "/data/src",
        "-inputType", effective_input_type,
        "-output", "/data/out",
        "-crs", str(epsg_int),
        "-tilesVersion", "1.0",
        "-outputType", "b3dm",
    ]

    # SHP / GeoJSON / GPKG 만 ``-heightColumn`` / ``-altitudeColumn`` 의미가 있다.
    # mago 기본값은 lowercase ``height`` / ``altitude`` — worker 는 default 를
    # 주입하지 않는다. params 로 명시된 경우에만 컬럼명을 전달해 사용자 SHP/.dbf
    # 의 실제 컬럼명을 그대로 따르게 한다. pre-process 가 수행되었으면
    # ``-heightColumn`` 은 변환된 ``__effective_height`` 로 강제.
    if effective_input_type in _HEIGHT_COLUMN_TYPES:
        if params.get("height_column"):
            cmd += ["-heightColumn", EFFECTIVE_HEIGHT_COLUMN]
        if params.get("altitude_column"):
            cmd += ["-altitudeColumn", str(params["altitude_column"])]

    if logger is not None:
        logger.start(STAGE_TILER)

    rc, combined, hint = run_streaming(
        cmd,
        timeout=TIMEOUT_SECONDS,
        logger=logger,
        progress_parser=parse_mago,
        label="mago-3d-tiler",
    )
    log_tail = _tail(combined, 200)

    if rc == -1 and hint is not None:
        return BuildResult(
            status="failed",
            log=log_tail,
            error_message=hint,
        )

    if rc != 0:
        return _failed_with_friendly_message(combined, rc)

    # 성공 — 메타데이터 추출. 실패해도 raise 하지 않고 None 으로 채워짐.
    meta = extract_3dtiles_metadata(out)

    return BuildResult(
        status="done",
        bbox=meta.get("bbox"),
        zoom_min=meta.get("zoom_min"),  # 3D Tiles 는 항상 None
        zoom_max=meta.get("zoom_max"),  # 3D Tiles 는 항상 None
        log=log_tail,
        error_message=None,
    )


# ---------------------------------------------------------------------------
# 내부 헬퍼
# ---------------------------------------------------------------------------


def _normalize_crs_to_epsg(crs: Optional[str]) -> Optional[int]:
    """``"EPSG:5186"`` / ``"epsg:5186"`` / ``"5186"`` → ``5186``.

    추출 실패 시 ``None``.
    """
    if not crs:
        return None
    s = str(crs).strip()
    if not s:
        return None
    m = re.search(r"(\d+)", s)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _failed_with_friendly_message(combined_log: str, rc: int) -> BuildResult:
    """mago 비정상 종료 — 흔한 메시지를 사용자 친화 문구로 매핑.

    references/3dtiles-mago.md §흔한 문제 + 실 운영 케이스를 반영.
    """
    low = combined_log.lower()

    if "outofmemoryerror" in low or "java.lang.outofmemoryerror" in low:
        err = (
            "mago OOM — increase JAVA_TOOL_OPTIONS Xmx (e.g. -Xmx8g) "
            "in worker.mago.JAVA_TOOL_OPTIONS or split the input dataset."
        )
    elif "unsupported file type" in low or "unsupported input type" in low:
        err = (
            "mago does not recognize input. Check extension matches actual content "
            "(e.g. .shp must be ESRI Shapefile, not zipped)."
        )
    elif "no such file or directory" in low or "cannot find" in low:
        err = (
            "input file missing or unreadable inside container. Verify SHP "
            "sidecars (.shx/.dbf/.prj/.cpg) sit next to the .shp and mount "
            "path is absolute."
        )
    elif "no such attribute" in low:
        # GeoTools FeatureJSON 이 첫 피처의 properties 키로 schema 를 잠그고
        # 후속 피처에 새 키가 등장하면 raise. 워커가 NULL 필드를 type-default 로
        # 채워 schema 일관성을 보장한 뒤에도 발생한다면 .dbf 인코딩/사이드카
        # 문제일 가능성이 크다.
        err = (
            "mago failed to parse GeoJSON: inconsistent feature properties. "
            "SHP 의 .dbf/.cpg 사이드카 또는 컬럼명에 비-ASCII 문자가 섞여 있을 "
            "수 있다. zip 에 .shp/.shx/.dbf/.prj/.cpg 가 모두 포함되어 있는지 "
            "확인하라."
        )
    elif re.search(r"epsg\s*(code\s*)?.*not found", low) or "unknown crs" in low \
            or "invalid crs" in low or "unknown projection" in low:
        err = (
            f"unknown EPSG code: check source_crs (got rc={rc}). "
            "Korean datasets typically use EPSG:5186 or EPSG:5187."
        )
    else:
        err = f"mago exited with code {rc}"

    return BuildResult(
        status="failed",
        log=_tail(combined_log, 200),
        error_message=err,
    )


def _preprocess_height_geojson(
    src: Path,
    out: Path,
    params: dict,
    logger: Optional[BuildLogger] = None,
) -> Path:
    """SHP/GeoJSON/GPKG → ``__effective_height`` 컬럼 주입한 GeoJSON.

    변환된 GeoJSON 은 ``{output_path}/_preprocessed/input.geojson`` 에 떨어진다.
    mago 가 디렉토리 단위로 ``-input`` 을 받으므로 별도 디렉토리에 격리해
    원본 산출물(`tileset.json`, `data/`)과 섞이지 않게 한다.

    Args:
        src: 원천 벡터 파일 경로.
        out: 빌드 산출물 디렉토리 (mago 가 ``-output`` 으로 받는 곳).
        params: ``height_column`` / ``height_scale`` / ``height_default`` /
            ``altitude_column`` 을 담고 있는 dict.

    Returns:
        변환된 GeoJSON 절대 경로.

    Raises:
        ValueError: ``height_column`` / ``altitude_column`` 이 원천 dbf 에
            존재하지 않을 때.
        RuntimeError: OGR I/O 실패.
    """
    # output_path 하위의 분리된 디렉토리. _ensure_clean_output_dir 이 이미
    # `out` 자체는 비웠으므로 mkdir 만으로 충분.
    pre_dir = (out / "_preprocessed").resolve()
    pre_dir.mkdir(parents=True, exist_ok=True)
    pre_file = pre_dir / "input.geojson"

    return transform_with_effective_height(
        src,
        out_path=pre_file,
        height_column=str(params["height_column"]),
        height_scale=float(params.get("height_scale", 1.0) or 1.0),
        height_default=float(params.get("height_default", 0.0) or 0.0),
        altitude_column=(
            str(params["altitude_column"]) if params.get("altitude_column") else None
        ),
        logger=logger,
    )


__all__ = [
    "build_mago",
    "MAGO_IMAGE",
    "TIMEOUT_SECONDS",
    "JAVA_TOOL_OPTIONS",
    "STAGE_UNPACK",
    "STAGE_SHP_TO_GEOJSON",
    "STAGE_TILER",
]
