"""worker.services.shp_to_postgis.load_to_stage 단위 테스트.

ogr2ogr / PostgreSQL 가용성을 가정하지 않는다 — subprocess 호출과 dsn 파싱만 검증.
실제 DB 적재는 `tests/integration/test_pg2b3dm_pipeline.py` 에서 graceful skip 으로 검증.

H027 리팩토링 이후 ``load_to_stage`` 는 ``worker.services.process_streaming.run_streaming``
헬퍼를 사용한다. 테스트는 그 헬퍼를 monkeypatch 하여 docker 의존성 없이 검증한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# dsn 파싱 — psycopg2/SQLAlchemy 두 형식 호환
# ---------------------------------------------------------------------------


def test_dsn_to_pg_connection_handles_psycopg2_dialect() -> None:
    """``postgresql+psycopg2://...`` + localhost → host.docker.internal 치환."""
    from worker.services.shp_to_postgis import _dsn_to_pg_connection_string

    out = _dsn_to_pg_connection_string(
        "postgresql+psycopg2://k_tile_user:secret@localhost:5432/k_tile"
    )
    assert out.startswith("PG:")
    # 컨테이너에서 호스트 DB 접근 → host.docker.internal 로 치환됨
    assert "host=host.docker.internal" in out
    assert "port=5432" in out
    assert "dbname=k_tile" in out
    assert "user=k_tile_user" in out
    assert "password=secret" in out


def test_dsn_to_pg_connection_handles_plain_postgresql() -> None:
    """비-localhost host 는 그대로 유지."""
    from worker.services.shp_to_postgis import _dsn_to_pg_connection_string

    out = _dsn_to_pg_connection_string(
        "postgresql://u:p@db.example.com:6543/mydb"
    )
    assert "host=db.example.com" in out
    assert "port=6543" in out
    assert "dbname=mydb" in out
    assert "user=u" in out
    assert "password=p" in out


def test_dsn_to_pg_connection_rejects_missing_database() -> None:
    """database 이름이 없으면 RuntimeError."""
    from worker.services.shp_to_postgis import _dsn_to_pg_connection_string

    with pytest.raises(RuntimeError, match="missing database name"):
        _dsn_to_pg_connection_string("postgresql://u:p@localhost:5432/")


def test_dsn_to_pg_connection_rejects_non_postgres_scheme() -> None:
    """비-PostgreSQL scheme → RuntimeError."""
    from worker.services.shp_to_postgis import _dsn_to_pg_connection_string

    with pytest.raises(RuntimeError, match="unsupported dsn scheme"):
        _dsn_to_pg_connection_string("mysql://u:p@localhost/db")


# ---------------------------------------------------------------------------
# load_to_stage — subprocess 실패 시 RuntimeError
# ---------------------------------------------------------------------------


def _make_dummy_geojson(path: Path) -> None:
    path.write_text('{"type":"FeatureCollection","features":[]}')


def test_load_to_stage_raises_when_source_missing(tmp_path: Path) -> None:
    """존재하지 않는 source 파일 → 즉시 RuntimeError."""
    from worker.services.shp_to_postgis import load_to_stage

    with pytest.raises(RuntimeError, match="source file not found"):
        load_to_stage(
            tmp_path / "nope.geojson",
            dsn="postgresql://u:p@localhost:5432/db",
            stage_table="stage_x",
            source_crs="EPSG:5186",
        )


def test_load_to_stage_raises_when_source_crs_empty(tmp_path: Path) -> None:
    """``source_crs=""`` → RuntimeError."""
    from worker.services.shp_to_postgis import load_to_stage

    src = tmp_path / "buildings.geojson"
    _make_dummy_geojson(src)

    with pytest.raises(RuntimeError, match="source_crs required"):
        load_to_stage(
            src,
            dsn="postgresql://u:p@localhost:5432/db",
            stage_table="stage_x",
            source_crs="",
        )


def test_load_to_stage_raises_on_subprocess_failure(
    monkeypatch, tmp_path: Path
) -> None:
    """ogr2ogr 가 비정상 종료하면 RuntimeError 메시지에 stderr tail 포함."""
    from worker.services import shp_to_postgis

    src = tmp_path / "buildings.geojson"
    _make_dummy_geojson(src)

    # which("docker") 가 None 아닌 임의 경로를 돌려주도록 모킹.
    monkeypatch.setattr(shp_to_postgis.shutil, "which", lambda name: "/usr/local/bin/docker")

    def fake_run_streaming(cmd, *, timeout, logger=None, progress_parser=None, label=""):
        # rc=2, stderr 가 combined log 에 섞여 들어옴.
        return 2, "ERROR 1: Cannot open source: nope.shp", None

    monkeypatch.setattr(shp_to_postgis, "run_streaming", fake_run_streaming)

    with pytest.raises(RuntimeError, match="ogr2ogr failed"):
        shp_to_postgis.load_to_stage(
            src,
            dsn="postgresql://u:p@localhost:5432/db",
            stage_table="stage_x",
            source_crs="EPSG:5186",
        )


def test_load_to_stage_raises_when_ogr2ogr_missing(monkeypatch, tmp_path: Path) -> None:
    """docker CLI 가 PATH 에 없으면 RuntimeError (외부 도구는 모두 Docker 호출)."""
    from worker.services import shp_to_postgis

    src = tmp_path / "buildings.geojson"
    _make_dummy_geojson(src)

    monkeypatch.setattr(shp_to_postgis.shutil, "which", lambda name: None)

    with pytest.raises(RuntimeError, match="docker CLI not available"):
        shp_to_postgis.load_to_stage(
            src,
            dsn="postgresql://u:p@localhost:5432/db",
            stage_table="stage_x",
            source_crs="EPSG:5186",
        )


def test_load_to_stage_success_returns_metadata(monkeypatch, tmp_path: Path) -> None:
    """성공 시 stage_table / source_crs 포함 dict 반환. docker run + ogr2ogr 명령 검증."""
    from worker.services import shp_to_postgis

    src = tmp_path / "buildings.geojson"
    _make_dummy_geojson(src)

    monkeypatch.setattr(shp_to_postgis.shutil, "which", lambda name: "/usr/local/bin/docker")

    invoked_cmds: list[list[str]] = []

    def fake_run_streaming(cmd, *, timeout, logger=None, progress_parser=None, label=""):
        invoked_cmds.append(list(cmd))
        return 0, "", None

    monkeypatch.setattr(shp_to_postgis, "run_streaming", fake_run_streaming)

    result = shp_to_postgis.load_to_stage(
        src,
        dsn="postgresql://u:p@localhost:5432/db",
        stage_table="pg2b3dm_stage_abc",
        source_crs="EPSG:5186",
    )

    assert result["stage_table"] == "pg2b3dm_stage_abc"
    assert result["source_crs"] == "EPSG:5186"

    assert len(invoked_cmds) == 1
    cmd = invoked_cmds[0]
    # docker run --rm prefix
    assert cmd[0] == "docker"
    assert "run" in cmd and "--rm" in cmd
    # host.docker.internal 접근을 위한 --add-host
    assert "--add-host" in cmd
    assert any("host.docker.internal:host-gateway" in part for part in cmd)
    # source 디렉토리 :ro 마운트
    assert any("/data/src:ro" in part for part in cmd)
    # 이미지명
    assert shp_to_postgis.OGR_IMAGE in cmd
    # ogr2ogr 핵심 인자
    assert "ogr2ogr" in cmd
    assert "-f" in cmd and "PostgreSQL" in cmd
    assert "-nln" in cmd and "pg2b3dm_stage_abc" in cmd
    assert "-s_srs" in cmd and "EPSG:5186" in cmd
    assert "-t_srs" in cmd and "EPSG:4326" in cmd
    # ST_Dump 후 extrude 를 안정화하기 위한 PROMOTE_TO_MULTI 가 있어야 함
    assert "PROMOTE_TO_MULTI" in cmd
    # geom_2d 컬럼명 + FID=id
    assert "GEOMETRY_NAME=geom_2d" in cmd
    assert "FID=id" in cmd
    # PG: 연결문자열은 호스트 DB 접근을 위해 host.docker.internal 로 치환되어야 함
    pg_conn = next((p for p in cmd if p.startswith("PG:")), None)
    assert pg_conn is not None
    assert "host=host.docker.internal" in pg_conn
