"""Alembic env — k_tile_builder.

backend/db/models.py의 모델을 자동 감지하고, DATABASE_URL은
backend/config.py(또는 환경변수)에서 가져온다. PostGIS는 host에
미리 설치되어 있고 확장도 enable되어 있다고 가정 (infra_db_setup.md 참조).
"""
from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# 프로젝트 루트를 sys.path에 추가하여 backend 패키지 import 가능하게 한다.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from backend.config import settings  # noqa: E402
from backend.db.base import Base  # noqa: E402
from backend.db import models  # noqa: E402,F401  # 모델 import로 메타데이터 등록

# GeoAlchemy2가 spatial_ref_sys 등 PostGIS 시스템 테이블을 자동 감지하지 못하도록
# include_object에서 필터링한다.
from geoalchemy2 import alembic_helpers  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", settings.database_url)

target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    # PostGIS가 만든 시스템 테이블/인덱스는 마이그레이션 대상에서 제외
    if type_ == "table" and name in {"spatial_ref_sys"}:
        return False
    return alembic_helpers.include_object(obj, name, type_, reflected, compare_to)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        render_item=alembic_helpers.render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            render_item=alembic_helpers.render_item,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
