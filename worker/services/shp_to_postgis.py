"""worker.services.shp_to_postgis — SHP/GeoJSON/GPKG → PostGIS stage table.

pg2b3dm 파이프라인의 1단계. ``ogr2ogr`` 를 **`osgeo/gdal:ubuntu-small-3.8.0`
Docker 컨테이너** 로 일회성 호출해 원천 벡터 파일의 2D 폴리곤을 PostgreSQL stage
테이블에 좌표계 변환과 함께 적재한다. 호스트 conda env 의 GDAL 은 PostgreSQL
driver 없이 빌드되는 경우(``ERROR 1: Unable to find driver 'PostgreSQL'``)가 흔해
프로젝트 일관성(외부 도구는 모두 transient Docker — PRD §4.3) + 운영 신뢰성 양쪽
에서 Docker 호출이 표준.

스테이지 테이블 컬럼 구조 (`-lco GEOMETRY_NAME=geom_2d` + `-nlt PROMOTE_TO_MULTI`):

```
{stage_table} (
    id           INTEGER PRIMARY KEY,    -- ogr2ogr가 자동 부여 (-lco FID=id)
    geom_2d      GEOMETRY(MULTIPOLYGON, 4326),
    <원본 속성 컬럼들 ...>
)
```

호출자(`worker.pg2b3dm`)는 이 stage 테이블을 SFCGAL `ST_Extrude` 입력으로 사용
한 뒤 빌드 종료(성공/실패 무관) 시 ``DROP TABLE`` 한다.

참고:
- ``_workspace/infra_tool_invocations.md`` §1, §4
- ``_workspace/infra_phase5_notes.md`` — host.docker.internal + --add-host 표준
- ``_workspace/h027_build_log_stream_contract.md`` §3 (BuildLogger 라인 스트리밍)
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from worker.services.build_logger import BuildLogger
from worker.services.docker_env import (
    add_host_args,
    db_host_for_containers,
    docker_network_args,
    to_host_path,
)
from worker.services.process_streaming import run_streaming
from worker.services.progress_parsers import parse_ogr2ogr


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

# ogr2ogr 가 적재 단계에서 한 번 fork 하는 시간을 고려 — 5GB SHP 도 안전한 여유.
TIMEOUT_SECONDS = 10 * 60  # 10분

# Phase 2 에서 alias 한 짧은 이미지명. infra 가 ghcr → docker.io alias 보장.
OGR_IMAGE = "osgeo/gdal:ubuntu-small-3.8.0"

# 컨테이너 → 호스트 DB 접속용 표준 호스트명. localhost / 127.0.0.1 은 컨테이너
# 안에서는 컨테이너 자기 자신을 가리키므로 ``--add-host`` 로 호스트 게이트웨이를
# 박아 둔다 (macOS / Linux 공통, ``--network host`` 는 macOS 비호환 → 사용 금지).
DOCKER_HOST_INTERNAL = "host.docker.internal"


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


def load_to_stage(
    source_path: Path,
    *,
    dsn: str,
    stage_table: str,
    source_crs: str,
    target_srid: int = 4326,
    logger: Optional[BuildLogger] = None,
) -> dict:
    """원천 벡터 파일 → PostgreSQL stage 테이블 적재 (ogr2ogr Docker, 라인 스트리밍).

    Args:
        source_path: SHP/GeoJSON/GPKG 등 원천 파일 절대 경로. SHP 의 경우 사이드카
            (``.shx/.dbf/.prj/.cpg``) 가 같은 디렉토리에 있어야 한다. 부모 디렉토리
            전체가 컨테이너에 ``/data/src`` 로 mount 되므로 SHP 5종이 한 번에 보임.
        dsn: SQLAlchemy 스타일 ``postgresql://user:pw@host:port/db`` URL. 내부에서
            ogr2ogr 가 받는 ``PG:host=... port=... user=... password=... dbname=...``
            형식으로 변환한다. **host 가 localhost / 127.0.0.1 이면 컨테이너
            관점의 ``host.docker.internal`` 로 자동 치환** (호스트 DB 접근).
        stage_table: 적재할 stage 테이블명. 호출자(`worker.pg2b3dm`) 가 충돌 방지를
            위해 UUID hex 가 섞인 이름을 생성해 넘긴다.
        source_crs: 원천 CRS 라벨 (``"EPSG:5186"`` 등). ``.prj`` 가 부재하거나
            잘못된 SHP 에서도 명시적으로 부여해 변환 결과의 일관성을 보장.
        target_srid: 적재 후 geom_2d 의 SRID. pg2b3dm 가 4326 을 기대하므로 기본 4326.
        logger: H027 BuildLogger. None 이면 라인 스트리밍 emit 없이 capture only.

    Returns:
        ``{"row_count": None, "source_crs": str, "stage_table": str}``.

    Raises:
        RuntimeError: docker CLI 미설치, rc!=0, dsn 파싱 실패 등.
    """
    src = Path(source_path).resolve()
    if not src.exists():
        raise RuntimeError(f"source file not found: {src}")
    if not source_crs:
        raise RuntimeError("source_crs required for pg2b3dm stage load")

    if shutil.which("docker") is None:
        raise RuntimeError(
            "docker CLI not available on host; pg2b3dm pipeline requires Docker"
        )

    pg_conn = _dsn_to_pg_connection_string(dsn)

    src_dir = src.parent
    container_src = f"/data/src/{src.name}"

    cmd = [
        "docker", "run", "--rm",
        "--platform", "linux/amd64",
        *docker_network_args(),
        *add_host_args(),
        "-v", f"{to_host_path(src_dir)}:/data/src:ro",
        OGR_IMAGE,
        "ogr2ogr",
        "-f", "PostgreSQL",
        pg_conn,
        container_src,
        "-nln", stage_table,
        "-s_srs", source_crs,
        "-t_srs", f"EPSG:{target_srid}",
        "-nlt", "PROMOTE_TO_MULTI",
        "-lco", "GEOMETRY_NAME=geom_2d",
        "-lco", "FID=id",
        "-lco", "PRECISION=NO",
        "-overwrite",
    ]

    rc, combined, hint = run_streaming(
        cmd,
        timeout=TIMEOUT_SECONDS,
        logger=logger,
        progress_parser=parse_ogr2ogr,
        label="ogr2ogr (stage load)",
    )

    if rc == -1 and hint is not None:
        # docker missing / timeout — hint 가 사유.
        raise RuntimeError(hint)

    if rc != 0:
        stderr_tail = _tail_text(combined, 200)
        raise RuntimeError(
            f"ogr2ogr failed (rc={rc}): {stderr_tail}"
        )

    return {
        "row_count": None,  # ogr2ogr 는 row 수를 stdout 에 자세히 안 찍음
        "source_crs": source_crs,
        "stage_table": stage_table,
    }


# ---------------------------------------------------------------------------
# 내부 헬퍼
# ---------------------------------------------------------------------------


def _dsn_to_pg_connection_string(dsn: str) -> str:
    """``postgresql+psycopg2://user:pw@host:port/db`` →
    ``PG:host=... port=... user=... password=... dbname=...`` (ogr2ogr 입력).

    host 가 localhost / 127.0.0.1 이면 컨테이너 관점의 ``host.docker.internal``
    로 치환 — 컨테이너 안에서 호스트 PostgreSQL 에 접근하기 위한 표준 패턴.
    """
    # SQLAlchemy URL 의 ``postgresql+psycopg2`` 같은 dialect 접두사는 urlparse 가
    # scheme 으로 인식해 host 가 비어 보일 수 있어 사전 정규화.
    normalized = dsn
    if "+" in dsn.split("://", 1)[0]:
        normalized = "postgresql://" + dsn.split("://", 1)[1]

    parsed = urlparse(normalized)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise RuntimeError(f"unsupported dsn scheme for ogr2ogr: {dsn!r}")

    host = parsed.hostname or "localhost"
    port = parsed.port or 5432
    user = parsed.username or ""
    password = parsed.password or ""
    db = (parsed.path or "").lstrip("/")
    if not db:
        raise RuntimeError(f"dsn missing database name: {dsn!r}")

    # 컨테이너 안에서 DB 를 가리키도록 host 치환.
    # - 호스트 직접 실행: DOCKER_HOST_INTERNAL (host.docker.internal)
    # - backend 도 컨테이너인 경우: DB_HOST_FOR_CONTAINERS (compose service "db")
    if host in {"localhost", "127.0.0.1", "::1"}:
        host = db_host_for_containers(DOCKER_HOST_INTERNAL)

    parts = [
        f"host={host}",
        f"port={port}",
        f"dbname={db}",
    ]
    if user:
        parts.append(f"user={user}")
    if password:
        parts.append(f"password={password}")
    return "PG:" + " ".join(parts)


def _tail_text(text: str, n: int = 200) -> str:
    if not text:
        return ""
    return "\n".join(text.splitlines()[-n:])


__all__ = ["load_to_stage", "TIMEOUT_SECONDS", "OGR_IMAGE"]
