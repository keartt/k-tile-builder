"""worker.services.extrude_sql — stage 2D 폴리곤 → buildings_3d (SFCGAL ST_Extrude).

pg2b3dm 파이프라인의 2단계. ``load_to_stage`` 가 만든 stage 테이블
(``id INT``, ``geom_2d GEOMETRY(MULTIPOLYGON, 4326)``, + 원본 속성) 을 입력으로
``ST_Extrude`` 를 적용해 ``buildings_3d`` (POLYHEDRALSURFACEZ, 4326) 에 INSERT 한다.

설계 결정:

1. **MultiPolygon ``ST_Dump`` 후 extrude** — PostGIS 3.x 의 SFCGAL ``ST_Extrude``
   는 단일 Polygon 만 안전하게 받는다. 입력이 MultiPolygon 이면 row 가 0 으로
   나오거나 부분 결과가 나오는 케이스가 있어 ``LATERAL ST_Dump`` 로 명시 분해.

2. **재빌드 안전** — 같은 ``tileset_id`` 로 이미 row 가 있으면 먼저 DELETE.
   pg2b3dm 가 별도 격리 테이블을 만드는 모델이 아니므로 (모든 빌드가 같은
   ``buildings_3d`` 테이블 공유, ``tileset_id`` 컬럼으로 격리) idempotent 를
   유지하려면 사전 정리 필수.

3. **SQL injection 방어** — ``height_column`` / ``altitude_column`` 은 사용자가
   `build_params` 로 직접 입력하는 값이므로 반드시 ``psycopg2.sql.Identifier``
   로 quote 처리. value 부분은 ``%(name)s`` named placeholder 로 분리.

참고:
- ``_workspace/backend_api_contract.md`` §10 worker 인터페이스
- ``_workspace/worker_pipeline_contract.md`` §6.7 pg2b3dm 빌드 세부
- ``.claude/skills/tile-pipeline-builder/references/3dtiles-pg2b3dm.md`` §2단계
"""

from __future__ import annotations

import re
from typing import Optional
from uuid import UUID

from psycopg2 import sql


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------


def extrude_into_buildings_3d(
    conn,
    *,
    stage_table: str,
    tileset_id: UUID | str,
    height_column: str,
    height_scale: float = 1.0,
    height_default: float = 0.0,
    altitude_column: Optional[str] = None,
) -> dict:
    """stage 테이블의 폴리곤들을 ``buildings_3d`` 로 extrude INSERT.

    Args:
        conn: psycopg2 connection. 호출자가 commit/rollback 을 책임진다.
        stage_table: ``load_to_stage`` 가 만든 stage 테이블명.
        tileset_id: 빌드 tileset UUID. INSERT 되는 모든 row 의 ``tileset_id`` 컬럼 값.
        height_column: 폴리곤 높이를 담은 stage 테이블 컬럼명. 값이 ``NULL`` 또는
            ``0`` 이면 ``height_default`` 로 fallback, 그 후 ``height_scale`` 곱.
        height_scale: 곱셈 계수. 층수→m 변환 등.
        height_default: 컬럼이 NULL/0 일 때 사용할 기본 높이 (m).
        altitude_column: 절대 고도(m) 컬럼명. 지정되면 폴리곤을 그 높이만큼
            먼저 평행이동(``ST_Translate(..., 0, 0, alt)``) 한 뒤 extrude.
            ``NULL`` 인 피처는 0 으로 처리.

    Returns:
        ``{"inserted": int, "skipped": int}`` — SFCGAL ``ST_Extrude`` 가 거부한
        polygon 수를 ``skipped`` 에 기록. 호출자가 build log 에 노출한다.

    Raises:
        psycopg2.Error: SQL 실행 실패 (호출자가 friendly message 매핑).
    """
    ts_id_str = str(tileset_id)

    # ogr2ogr 가 PostgreSQL 적재 시 컬럼명을 lowercase 로 fold 하기 때문에
    # build_params 의 height_column 이 ``"HEIGHT"`` 같은 대문자라도 stage 테이블엔
    # ``height`` 로 적재된다. ``psycopg2.sql.Identifier`` 는 quoted (case-sensitive)
    # 식별자를 만들기 때문에 그대로 쓰면 ``column stage.HEIGHT does not exist``.
    # information_schema 에서 실제 적재된 컬럼명을 case-insensitive 로 resolve 한다.
    resolved_height = _resolve_stage_column(conn, stage_table, height_column)
    resolved_altitude = (
        _resolve_stage_column(conn, stage_table, altitude_column)
        if altitude_column
        else None
    )

    h_ident = sql.Identifier(resolved_height)
    stage_ident = sql.Identifier(stage_table)

    # 폴리곤별 (raw_h) 표현: NULL/0 → height_default, 그 외 → raw_h. 그 후 scale.
    # DO 블록 안에서는 named placeholder 를 못 쓰므로 sql.Literal 로 값 내장.
    h_value_expr = sql.SQL(
        "(CASE WHEN stage.{h} IS NULL OR stage.{h}::double precision = 0 "
        "THEN {h_default} "
        "ELSE stage.{h}::double precision END) * {h_scale}"
    ).format(
        h=h_ident,
        h_default=sql.Literal(float(height_default)),
        h_scale=sql.Literal(float(height_scale)),
    )

    if altitude_column:
        a_ident = sql.Identifier(resolved_altitude)
        a_value_expr = sql.SQL(
            "COALESCE(stage.{a}::double precision, 0)"
        ).format(a=a_ident)
    else:
        a_value_expr = sql.SQL("0::double precision")

    # SFCGAL ST_Extrude 는 PostGIS ST_IsValid 통과 폴리곤도 exact arithmetic
    # 단계에서 self-intersect 로 거부하는 경우가 있다 (한국 5179/5187 데이터
    # 흔히 발생). INSERT...SELECT 한 방으로 돌리면 한 row 실패가 전체 트랜잭션
    # 을 깬다. PL/pgSQL DO 블록 안에서 row 단위 BEGIN...EXCEPTION 으로 감싸면
    # SFCGAL 실패 row 만 스킵되고 나머지는 정상 INSERT. ok/err 카운트는
    # RAISE NOTICE 로 회수.
    delete_stmt = sql.SQL(
        "DELETE FROM buildings_3d WHERE tileset_id = {ts}::uuid"
    ).format(ts=sql.Literal(ts_id_str))

    do_block = sql.SQL(
        """
        DO $extrude$
        DECLARE
            rec RECORD;
            ok_count INT := 0;
            err_count INT := 0;
        BEGIN
            FOR rec IN
                SELECT
                    dump.geom AS poly,
                    {h_val} AS h_val,
                    {a_val} AS a_val,
                    to_jsonb(stage.*) - 'geom_2d' - 'id' AS attrs
                FROM {stage} AS stage,
                     LATERAL ST_Dump(
                         ST_CollectionExtract(ST_MakeValid(stage.geom_2d), 3)
                     ) AS dump
                WHERE dump.geom IS NOT NULL
                  AND NOT ST_IsEmpty(dump.geom)
                  AND ST_IsValid(dump.geom)
            LOOP
                BEGIN
                    INSERT INTO buildings_3d (tileset_id, geom, attributes)
                    VALUES (
                        {ts}::uuid,
                        ST_SetSRID(
                            ST_Extrude(
                                ST_Translate(rec.poly, 0, 0, rec.a_val),
                                0, 0, rec.h_val
                            ),
                            4326
                        )::geometry(POLYHEDRALSURFACEZ, 4326),
                        rec.attrs
                    );
                    ok_count := ok_count + 1;
                EXCEPTION WHEN OTHERS THEN
                    err_count := err_count + 1;
                END;
            END LOOP;
            RAISE NOTICE '__EXTRUDE_COUNTS__ ok=% err=%', ok_count, err_count;
        END
        $extrude$
        """
    ).format(
        stage=stage_ident,
        h_val=h_value_expr,
        a_val=a_value_expr,
        ts=sql.Literal(ts_id_str),
    )

    # psycopg2 notice 수집 — DO 블록 직전 비우고, 실행 후 RAISE NOTICE 문자열에서
    # ok/err 카운트 회수. conn.notices 는 psycopg2 에서 list 또는 deque (maxlen).
    notices_before = list(getattr(conn, "notices", []) or [])

    with conn.cursor() as cur:
        # 메타데이터 DB(SQLite) 와 분리된 PostGIS 이므로 테이블/확장은 여기서 보장.
        # 이미 있으면 NOOP. tilesets FK 는 없다 (다른 DB).
        cur.execute(_ENSURE_BUILDINGS_3D)
        # 재빌드 안전 — 같은 tileset_id 의 이전 row 정리
        cur.execute(delete_stmt)
        cur.execute(do_block)

        # pg2b3dm 2.27 은 `WARNING: No spatial index detected on buildings_3d.geom`
        # 을 매번 출력한다 (`_workspace/infra_phase5_notes.md` §5). 이미 있으면 NOOP
        # 인 IF NOT EXISTS 로 인덱스 보장.
        cur.execute(
            sql.SQL(
                "CREATE INDEX IF NOT EXISTS buildings_3d_geom_gist "
                "ON buildings_3d USING gist(geom)"
            )
        )

    inserted, skipped = _parse_extrude_counts(conn, notices_before)
    return {"inserted": inserted, "skipped": skipped}


_ENSURE_BUILDINGS_3D = """
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS postgis_sfcgal;
CREATE TABLE IF NOT EXISTS buildings_3d (
    id SERIAL PRIMARY KEY,
    tileset_id UUID,
    geom geometry(POLYHEDRALSURFACEZ, 4326),
    attributes JSONB
);
CREATE INDEX IF NOT EXISTS ix_buildings_3d_tileset_id ON buildings_3d (tileset_id);
"""


_COUNTS_RE = re.compile(r"__EXTRUDE_COUNTS__\s+ok=(\d+)\s+err=(\d+)")


def _parse_extrude_counts(conn, notices_before: list) -> tuple[int, int]:
    """conn.notices 에서 ``RAISE NOTICE '__EXTRUDE_COUNTS__ ok=N err=M'`` 회수.

    DO 블록 실행 전 스냅샷 ``notices_before`` 이후 추가된 항목만 검사. psycopg2
    는 NOTICE 본문에 ``NOTICE:`` prefix 와 줄바꿈을 함께 담을 수 있어 정규식 매칭.
    """
    notices_now = list(getattr(conn, "notices", []) or [])
    new_items = notices_now[len(notices_before):]
    for note in reversed(new_items):  # 가장 최근 카운트 우선
        m = _COUNTS_RE.search(str(note))
        if m:
            return int(m.group(1)), int(m.group(2))
    return 0, 0


def _resolve_stage_column(conn, stage_table: str, requested: str) -> str:
    """stage 테이블에서 ``requested`` 컬럼명을 case-insensitive 매칭.

    ogr2ogr 가 PostgreSQL 적재 시 컬럼명을 lowercase fold 하기 때문에 사용자가
    ``"HEIGHT"`` 라고 build_params 에 적었어도 실제 컬럼은 ``height`` 다. 정확
    일치 → lowercase 일치 순으로 찾고 없으면 ``LookupError`` 로 친화적 메시지.

    Raises:
        LookupError: 매칭되는 컬럼이 stage 테이블에 없음.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = %s "
            "AND table_schema = current_schema()",
            (stage_table,),
        )
        names = [row[0] for row in cur.fetchall()]

    if requested in names:
        return requested
    requested_lower = requested.lower()
    for name in names:
        if name.lower() == requested_lower:
            return name
    raise LookupError(
        f"column {requested!r} does not exist in stage table {stage_table!r}; "
        f"available: {names!r}"
    )


def drop_stage_table(conn, *, stage_table: str) -> None:
    """stage 테이블 정리. 호출자(`worker.pg2b3dm`) 가 빌드 성공/실패 무관하게 호출."""
    drop_stmt = sql.SQL("DROP TABLE IF EXISTS {stage}").format(
        stage=sql.Identifier(stage_table)
    )
    with conn.cursor() as cur:
        cur.execute(drop_stmt)


__all__ = ["extrude_into_buildings_3d", "drop_stage_table"]
