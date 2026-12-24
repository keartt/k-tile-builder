"""worker.pg2b3dm — 3D Tiles 파이프라인 (PostGIS 경유, geodan/pg2b3dm).

사용자가 SHP / GeoJSON / GPKG (2D 폴리곤 + 높이 컬럼) 를 업로드하면 worker 가:

1. PostgreSQL 임시 ``pg2b3dm_stage_{uuid}`` 테이블에 ``ogr2ogr`` 로 적재
   (좌표계 변환 ``source_crs`` → ``EPSG:4326``).
2. SFCGAL ``ST_Extrude`` 로 PolyhedralSurfaceZ 생성 후 ``buildings_3d``
   (``tileset_id`` 격리) 에 INSERT.
3. ``geodan/pg2b3dm:latest`` Docker 컨테이너로 3D Tiles
   (``tileset.json`` + ``*.b3dm``) 생성.
4. stage 테이블 DROP (성공/실패 무관 try/finally).
5. ``extract_3dtiles_metadata`` 로 bbox/zoom 추출.

설계 결정:

- **``height_column`` 은 필수** — mago 는 mago 기본값 ``height`` 로 fallback 가능
  했지만 pg2b3dm 은 SQL 단계에서 직접 컬럼을 참조하므로 미지정 시 SQL 작성이
  불가능. PostGIS 적재만 했다가 빈 박스가 나오는 케이스도 차단.
- ``source_crs`` 미지정 시 친화적 에러. ogr2ogr 의 ``-s_srs`` 명시 강제.
- stage 테이블은 빌드 단위로 격리 (``pg2b3dm_stage_{uuid.hex}``) — 동시 빌드
  안전.
- ``buildings_3d`` 의 ``tileset_id`` 컬럼 격리: pg2b3dm 가 같은 테이블을 공유해도
  ``--query`` 필터로 각 빌드의 row 만 본다 (호출 옵션 §_run_pg2b3dm 참조).

참고:
- ``_workspace/infra_tool_invocations.md`` §4
- ``_workspace/worker_pipeline_contract.md`` §6.7
- ``_workspace/h027_build_log_stream_contract.md`` §4 (stage 식별자)
- ``.claude/skills/tile-pipeline-builder/references/3dtiles-pg2b3dm.md``
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Optional
from uuid import UUID

from worker.metadata import extract_3dtiles_metadata
from worker.runner import BuildResult, _tail
from worker.services.build_logger import BuildLogger
from worker.services.docker_env import (
    add_host_args,
    db_host_for_containers,
    docker_network_args,
    to_host_path,
)
from worker.services.process_streaming import run_streaming
from worker.services.progress_parsers import parse_pg2b3dm


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

PG2B3DM_IMAGE = "geodan/pg2b3dm:latest"

# 1시간 — pg2b3dm 은 보통 수 분이지만 큰 데이터셋 안전 마진.
TIMEOUT_SECONDS = 60 * 60

# stage 테이블 prefix. UUID hex 가 뒤따라 충돌 방지.
STAGE_TABLE_PREFIX = "pg2b3dm_stage_"

# H027 contract §4 stage 식별자.
STAGE_SHP_TO_POSTGIS = "pg2b3dm_shp_to_postgis"
STAGE_EXTRUDE = "pg2b3dm_extrude"
STAGE_TILER = "pg2b3dm_tiler"
STAGE_CLEANUP = "pg2b3dm_cleanup"

# 지원 확장자 — 2D 벡터 폴리곤 + 속성. mago 의 _HEIGHT_COLUMN_TYPES 와 동일 셋.
_SUPPORTED_EXTS: dict[str, str] = {
    ".shp": "shp",
    ".geojson": "geojson",
    ".json": "geojson",
    ".gpkg": "gpkg",
}


# ---------------------------------------------------------------------------
# 빌드 함수
# ---------------------------------------------------------------------------


def build_pg2b3dm(
    tileset_id: UUID | str,
    source_file_path: Path,
    output_path: Path,
    source_crs: Optional[str] = None,
    params: Optional[dict] = None,
    logger: Optional[BuildLogger] = None,
) -> BuildResult:
    """SHP/GeoJSON/GPKG → PostGIS → 3D Tiles (b3dm).

    Args:
        tileset_id: 빌드 식별 UUID. ``buildings_3d.tileset_id`` 컬럼 격리에 사용.
        source_file_path: 원천 파일 절대 경로. SHP 는 사이드카 동봉 디렉토리.
        output_path: 산출물 디렉토리. ``runner._ensure_clean_output_dir`` 가 이미
            비워둔 상태가 전제.
        source_crs: 입력 CRS 라벨 (``"EPSG:5186"`` 등). ``None``/빈 문자열이면
            친화적 에러 반환. ogr2ogr ``-s_srs`` 가 필수이므로 mago 처럼 4326
            fallback 하지 않는다.
        params: ``build_params`` (backend API §9):
            - ``height_column`` (str, **필수**): stage 테이블의 높이 속성 컬럼명.
            - ``height_scale`` (float, default 1.0): 곱셈 계수.
            - ``height_default`` (float, default 0.0): NULL/0 fallback 높이 (m).
            - ``altitude_column`` (str, optional): 절대 고도 컬럼명. 명시 시 폴리곤
              평행이동 후 extrude.
        logger: H027 BuildLogger. None 이면 라인 스트리밍 emit 없이 capture only.

    Returns:
        BuildResult.
    """
    src = Path(source_file_path).resolve()
    out = Path(output_path).resolve()
    params = params or {}

    # --- 입력 검증 ----------------------------------------------------------

    if not src.exists():
        msg = f"source file not found: {src}"
        if logger is not None:
            logger.error(msg)
        return BuildResult(
            status="failed",
            log="",
            error_message=msg,
        )

    ext = src.suffix.lower()
    if ext not in _SUPPORTED_EXTS:
        msg = f"unsupported pg2b3dm input extension: {ext or '(none)'}"
        if logger is not None:
            logger.error(msg)
        return BuildResult(
            status="failed",
            log="",
            error_message=msg,
        )

    if not source_crs or not str(source_crs).strip():
        msg = (
            "source_crs required for pg2b3dm "
            "(e.g. 'EPSG:5186'); ogr2ogr -s_srs cannot be omitted."
        )
        if logger is not None:
            logger.error(msg)
        return BuildResult(
            status="failed",
            log="",
            error_message=msg,
        )

    height_column = params.get("height_column")
    if not height_column or not str(height_column).strip():
        msg = (
            "height_column required for pg2b3dm build_params "
            "(no fallback — extrude SQL needs an explicit column name)."
        )
        if logger is not None:
            logger.error(msg)
        return BuildResult(
            status="failed",
            log="",
            error_message=msg,
        )

    # --- DB 접속 정보 -------------------------------------------------------

    try:
        from backend.config import settings
    except Exception as exc:  # noqa: BLE001 — import 실패 = 환경 문제
        msg = f"failed to load backend.config.settings: {exc}"
        if logger is not None:
            logger.error(msg)
        return BuildResult(
            status="failed",
            log="",
            error_message=msg,
        )

    dsn = settings.postgis_url
    if not dsn:
        msg = (
            "pg2b3dm requires PostGIS(+SFCGAL) — set POSTGIS_URL "
            "(e.g. postgresql://user:pw@db:5432/k_tile). Terrain/mago need no DB."
        )
        if logger is not None:
            logger.error(msg)
        return BuildResult(status="failed", log="", error_message=msg)
    stage_table = f"{STAGE_TABLE_PREFIX}{uuid.uuid4().hex}"
    log_chunks: list[str] = []

    # --- 1. stage 테이블 적재 + 2. extrude INSERT --------------------------

    pg_conn = None
    try:
        from worker.services.shp_to_postgis import load_to_stage

        if logger is not None:
            logger.start(STAGE_SHP_TO_POSTGIS)
            logger.line(
                f"ogr2ogr → stage_table={stage_table} "
                f"source_crs={source_crs} target_srid=4326"
            )
        try:
            load_to_stage(
                src,
                dsn=dsn,
                stage_table=stage_table,
                source_crs=str(source_crs),
                target_srid=4326,
                logger=logger,
            )
            log_chunks.append(f"[stage_load] ok stage_table={stage_table}")
            if logger is not None:
                logger.line(f"stage_load ok stage_table={stage_table}")
        except RuntimeError as exc:
            err = _friendly_load_error(str(exc))
            if logger is not None:
                logger.error(err)
            return BuildResult(
                status="failed",
                log=_tail(str(exc), 200),
                error_message=err,
            )

        try:
            pg_conn = _open_psycopg2_connection(dsn)
        except Exception as exc:  # noqa: BLE001 — psycopg2 가 다양한 예외 raise
            msg = (
                f"PostgreSQL connection failed: {exc} "
                "(check POSTGIS_URL and pg_hba.conf)"
            )
            if logger is not None:
                logger.error(msg)
            return BuildResult(
                status="failed",
                log="\n".join(log_chunks),
                error_message=msg,
            )

        try:
            from worker.services.extrude_sql import (
                drop_stage_table,
                extrude_into_buildings_3d,
            )

            if logger is not None:
                logger.start(STAGE_EXTRUDE)
                logger.line(
                    f"extrude_into_buildings_3d height_column={height_column!r} "
                    f"scale={params.get('height_scale', 1.0)} "
                    f"default={params.get('height_default', 0.0)} "
                    f"altitude_column={params.get('altitude_column')!r}"
                )
            try:
                extrude_result = extrude_into_buildings_3d(
                    pg_conn,
                    stage_table=stage_table,
                    tileset_id=tileset_id,
                    height_column=str(height_column),
                    height_scale=float(params.get("height_scale", 1.0) or 1.0),
                    height_default=float(params.get("height_default", 0.0) or 0.0),
                    altitude_column=(
                        str(params["altitude_column"])
                        if params.get("altitude_column")
                        else None
                    ),
                )
                pg_conn.commit()
                inserted = extrude_result["inserted"]
                skipped = extrude_result["skipped"]
                summary = f"inserted={inserted} skipped={skipped}"
                log_chunks.append(f"[extrude] {summary}")
                if logger is not None:
                    logger.line(summary)
                if skipped > 0:
                    warn = (
                        f"[extrude_warn] {skipped} polygon(s) rejected by SFCGAL "
                        f"ST_Extrude (invalid topology after ST_MakeValid); "
                        f"continued with {inserted} valid row(s)."
                    )
                    log_chunks.append(warn)
                    if logger is not None:
                        logger.line(warn)
            except LookupError as exc:
                # 컬럼 미존재 — _resolve_stage_column 이 명시한 친화 메시지를 그대로
                # 사용자에게 전달. 일반 SQL 매핑(_friendly_sql_error) 으로 가면
                # "srid"/"column" 부분 문자열 충돌이 일어날 수 있어 별도 분기.
                pg_conn.rollback()
                err = f"{exc} — run /api/tilesets/inspect to see actual column names."
                if logger is not None:
                    logger.error(err)
                return BuildResult(
                    status="failed",
                    log="\n".join(log_chunks + [f"[extrude] {exc}"]),
                    error_message=err,
                )
            except Exception as exc:  # noqa: BLE001
                pg_conn.rollback()
                err = _friendly_sql_error(str(exc))
                if logger is not None:
                    logger.error(err)
                return BuildResult(
                    status="failed",
                    log="\n".join(log_chunks + [f"[extrude] {exc}"]),
                    error_message=err,
                )

            if inserted == 0:
                if skipped > 0:
                    err_msg = (
                        f"All {skipped} source polygon(s) were rejected by "
                        "SFCGAL ST_Extrude (self-intersecting rings after "
                        "reprojection). Clean the source geometry (QGIS "
                        "'Fix geometries' or ogr2ogr -makevalid) and retry."
                    )
                else:
                    err_msg = (
                        "extrude produced 0 rows — check height_column values and "
                        "that source polygons are valid (ST_Dump returned empty)."
                    )
                if logger is not None:
                    logger.error(err_msg)
                return BuildResult(
                    status="failed",
                    log="\n".join(log_chunks),
                    error_message=err_msg,
                )

            # --- 3. pg2b3dm Docker 호출 -------------------------------------

            if logger is not None:
                logger.start(STAGE_TILER)
            rc, docker_log = _run_pg2b3dm(
                tileset_id=tileset_id,
                output_dir=out,
                dsn=dsn,
                logger=logger,
            )
            log_chunks.append(docker_log)

            if rc != 0:
                br = _failed_with_friendly_message(
                    combined_log="\n".join(log_chunks),
                    rc=rc,
                )
                if logger is not None and br.error_message:
                    logger.error(br.error_message)
                return br

        finally:
            # stage 테이블은 빌드 성공/실패 무관 정리. 별도 트랜잭션.
            # logger 가 이미 complete 호출됐을 수 있으니 try/pass 로 감싸 안전.
            try:
                if logger is not None:
                    try:
                        logger.start(STAGE_CLEANUP)
                    except Exception:  # noqa: BLE001
                        pass
                drop_stage_table(pg_conn, stage_table=stage_table)
                pg_conn.commit()
                if logger is not None:
                    try:
                        logger.line(f"dropped {stage_table}")
                    except Exception:  # noqa: BLE001
                        pass
            except Exception as exc:  # noqa: BLE001 — drop 실패는 fatal 아님
                log_chunks.append(f"[stage_drop_warn] {exc}")
                if logger is not None:
                    try:
                        logger.line(f"[stage_drop_warn] {exc}")
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    pg_conn.rollback()
                except Exception:  # noqa: BLE001
                    pass

    finally:
        if pg_conn is not None:
            try:
                pg_conn.close()
            except Exception:  # noqa: BLE001
                pass

    # --- 4. 메타데이터 추출 -------------------------------------------------

    meta = extract_3dtiles_metadata(out)
    return BuildResult(
        status="done",
        bbox=meta.get("bbox"),
        zoom_min=meta.get("zoom_min"),  # 3D Tiles 는 항상 None
        zoom_max=meta.get("zoom_max"),  # 3D Tiles 는 항상 None
        log=_tail("\n".join(log_chunks), 200),
        error_message=None,
    )


# ---------------------------------------------------------------------------
# 내부 헬퍼
# ---------------------------------------------------------------------------


def _open_psycopg2_connection(dsn: str):
    """SQLAlchemy 스타일 dsn → psycopg2 connection.

    ``postgresql+psycopg2://...`` dialect 접두사는 제거.
    """
    import psycopg2

    normalized = dsn
    if "+" in dsn.split("://", 1)[0]:
        normalized = "postgresql://" + dsn.split("://", 1)[1]
    return psycopg2.connect(normalized)


def _run_pg2b3dm(
    *,
    tileset_id: UUID | str,
    output_dir: Path,
    dsn: str,
    logger: Optional[BuildLogger] = None,
) -> tuple[int, str]:
    """``geodan/pg2b3dm:latest`` 일회성 컨테이너 호출 (라인 스트리밍).

    ``buildings_3d`` 테이블에서 해당 ``tileset_id`` 의 row 만 추출하기 위해
    ``--query`` 옵션(short ``-q``)으로 WHERE 필터를 넘긴다.

    인증/접속은 **`--connection` + `PGPASSWORD` env 분리 패턴** 사용 —
    `_workspace/infra_phase5_notes.md` §6-1 옵션 C 권장. deprecated 한 `-h/-U/-d/-p`
    flag 는 stdout 에 deprecation warning 을 찍으므로 회피한다. 비밀번호는
    connection string 에서 빼고 env 로 전달해 로그 마스킹 부담 제거.

    Returns:
        ``(returncode, combined_log)``.
    """
    from urllib.parse import urlparse

    normalized = dsn
    if "+" in dsn.split("://", 1)[0]:
        normalized = "postgresql://" + dsn.split("://", 1)[1]
    parsed = urlparse(normalized)
    user = parsed.username or "k_tile_user"
    password = parsed.password or ""
    db = (parsed.path or "/k_tile").lstrip("/")
    host = parsed.hostname or "localhost"
    port = parsed.port or 5432

    # sibling container 가 DB 에 접근할 때 사용할 host. 호스트 직접 실행 모드
    # 에서는 host.docker.internal (기존 호환), backend 가 compose 안에서 돌면
    # DB_HOST_FOR_CONTAINERS=db 로 주입되어 compose service hostname 으로
    # resolve 된다. dsn 의 host 값은 컨테이너 관점이 아니므로 무시.
    container_host = db_host_for_containers()
    _ = host  # 의도적 unused — 향후 원격 DB 지원 시 분기 후보

    # `--connection` Npgsql 형식. `CommandTimeOut=0` 으로 큰 테이블도 안전.
    # 비밀번호는 평문 인자 회피 → `-e PGPASSWORD=...` 로 분리.
    conn_str = (
        f"Host={container_host};Port={port};Username={user};"
        f"Database={db};CommandTimeOut=0"
    )

    ts_str = str(tileset_id)
    # buildings_3d 의 해당 tileset_id 만 추출. pg2b3dm 의 `-q/--query` 는 추가 WHERE
    # 절(이미 SELECT 가 있음을 가정)을 받는다 — 실측 §2 옵션 표.
    query_filter = f"tileset_id = '{ts_str}'"

    # `-a id,attributes` — feature metadata 가 비면 GLB 에 EXT_structural_metadata /
    # EXT_mesh_features 확장이 기록되지 않아 Cesium 의 scene.pick 이 개별
    # Cesium3DTileFeature 를 반환하지 못하고 결과적으로 InfoBox / SelectionIndicator
    # 가 활성화되지 않는다 (`_FEATURE_ID_0` 정점 속성만으로는 부족). 최소 한 컬럼이라도
    # 넘기면 pg2b3dm 이 property table 을 생성한다. `attributes` (JSONB) 는 pg2b3dm
    # 2.27 에서 STRING 으로 직렬화되어 원천 SHP/GPKG 속성이 InfoBox 에 JSON 문자열로 노출.
    cmd = [
        "docker", "run", "--rm",
        # pg2b3dm 이미지는 단일 amd64 manifest 라 Apple Silicon 에서 강제 지정 필수.
        # `_workspace/infra_phase5_notes.md` §1, §2.
        "--platform", "linux/amd64",
        *docker_network_args(),
        *add_host_args(),
        "-e", f"PGPASSWORD={password}",
        "-v", f"{to_host_path(output_dir)}:/data/out",
        PG2B3DM_IMAGE,
        "--connection", conn_str,
        "-c", "geom",
        "-t", "buildings_3d",
        "-o", "/data/out",
        "-q", query_filter,
        "-a", "id,attributes",
    ]

    rc, combined, hint = run_streaming(
        cmd,
        timeout=TIMEOUT_SECONDS,
        logger=logger,
        progress_parser=parse_pg2b3dm,
        label="pg2b3dm",
    )

    if rc == -1 and hint is not None:
        return -1, f"[pg2b3dm] {hint}\n{combined}"

    return rc, f"[pg2b3dm rc={rc}]\n{combined}"


# ---------------------------------------------------------------------------
# 친화적 에러 매핑
# ---------------------------------------------------------------------------


def _friendly_load_error(stderr_text: str) -> str:
    """ogr2ogr stage 적재 실패 → 사용자 친화 메시지."""
    low = stderr_text.lower()
    if "unable to open" in low or "no such file" in low:
        return (
            "ogr2ogr cannot open source file. Verify SHP sidecars "
            "(.shx/.dbf/.prj/.cpg) sit next to the .shp."
        )
    if "connection refused" in low or "could not connect" in low:
        return (
            "PostgreSQL host unreachable — check listen_addresses and "
            "that the host DB is running."
        )
    if "authentication failed" in low or "password authentication failed" in low:
        return (
            "PostgreSQL authentication failed — check user/password in "
            "POSTGIS_URL and pg_hba.conf."
        )
    if "unknown srs" in low or "unable to find srs" in low or "epsg" in low and "not" in low:
        return (
            "ogr2ogr cannot resolve source CRS. Check source_crs (e.g. EPSG:5186) "
            "and that .prj exists for SHP."
        )
    return f"ogr2ogr stage load failed: {stderr_text[:300]}"


def _friendly_sql_error(error_text: str) -> str:
    """psycopg2 / SFCGAL 에러 → 사용자 친화 메시지."""
    low = error_text.lower()
    if "function st_extrude" in low and "does not exist" in low:
        return (
            "PostGIS SFCGAL extension missing — run "
            "'CREATE EXTENSION postgis_sfcgal;' on the host DB."
        )
    if "relation" in low and "does not exist" in low and "buildings_3d" in low:
        return (
            "buildings_3d table missing in PostGIS (POSTGIS_URL)."
        )
    # 컬럼 매핑이 SRID 매핑보다 먼저 — error_text 에 ``ST_SetSRID(...)`` 가 섞여
    # 있으면 ``"srid" in "setsrid"`` 부분 매칭으로 잘못 분류된다. 컬럼 미존재 케이스를
    # 정확히 우선 차단.
    if "column" in low and "does not exist" in low:
        return (
            "height_column or altitude_column not found in source attributes. "
            "Run /api/tilesets/inspect to see actual column names."
        )
    if "different srid" in low or "srid mismatch" in low or "mixed srid" in low:
        return (
            "PostGIS SRID mismatch — verify source_crs and target SRID 4326 "
            "in extrude SQL."
        )
    # SFCGAL ST_Extrude 가 valid 폴리곤만 받기 때문에 ring self-intersect /
    # invalid polygon 메시지는 원천 데이터 토폴로지 문제. ST_MakeValid 가
    # 잡지 못한 케이스 — 사용자에게 원천 도형을 점검하도록 안내.
    if "self intersect" in low or "polygon is invalid" in low or "ring " in low and "invalid" in low:
        return (
            "Source polygon has invalid topology (self-intersecting ring) "
            "that ST_MakeValid could not repair. Clean the source geometry "
            "(e.g. QGIS 'Fix geometries' or ogr2ogr -makevalid) and retry."
        )
    return f"extrude SQL failed: {error_text[:300]}"


def _failed_with_friendly_message(combined_log: str, rc: int) -> BuildResult:
    """pg2b3dm 컨테이너 rc!=0 → 사용자 친화 문구."""
    low = combined_log.lower()

    if "connection refused" in low or "could not connect" in low:
        err = (
            "pg2b3dm cannot reach host DB — check pg_hba.conf and "
            "listen_addresses; '--add-host=host.docker.internal:host-gateway' "
            "must be wired."
        )
    elif "password authentication failed" in low or "authentication failed" in low:
        err = (
            "pg2b3dm DB authentication failed — verify PGPASSWORD env / "
            "POSTGIS_URL credentials."
        )
    elif "does not exist" in low and "buildings_3d" in low:
        err = "buildings_3d table missing in target DB."
    elif re.search(r"srid\s*\d+.*srid\s*\d+", low) or "different srid" in low:
        err = (
            "pg2b3dm SRID mismatch — buildings_3d.geom must be SRID 4326."
        )
    elif "no such file or directory" in low or "could not open" in low:
        err = (
            "pg2b3dm output mount failed — check /data/out volume bind "
            "(output_path absolute and writable)."
        )
    else:
        err = f"pg2b3dm exited with code {rc}"

    return BuildResult(
        status="failed",
        log=_tail(combined_log, 200),
        error_message=err,
    )


__all__ = [
    "build_pg2b3dm",
    "PG2B3DM_IMAGE",
    "TIMEOUT_SECONDS",
    "STAGE_TABLE_PREFIX",
    "STAGE_SHP_TO_POSTGIS",
    "STAGE_EXTRUDE",
    "STAGE_TILER",
    "STAGE_CLEANUP",
]
