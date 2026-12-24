"""SQLAlchemy engine/SessionLocal + FastAPI dependency `get_db`."""
from __future__ import annotations

from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings


_url = make_url(settings.database_url)
_is_sqlite = _url.get_backend_name() == "sqlite"

if _is_sqlite and _url.database:
    Path(_url.database).parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,  # stale connection 방지 (장시간 idle 후 ECONNRESET 회피)
    # BackgroundTasks 가 별도 스레드에서 세션을 연다.
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    future=True,
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")  # build_jobs ON DELETE CASCADE
        cur.execute("PRAGMA journal_mode=WAL")  # 빌드 중 쓰기와 목록 조회 동시 허용
        cur.close()

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    class_=Session,
)


def init_db() -> None:
    """테이블이 없으면 생성 (DB 파일이 없으면 파일도 이때 생성)."""
    from . import models  # noqa: F401  # 모델 import 로 메타데이터 등록
    from .base import Base

    Base.metadata.create_all(engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI Depends(get_db) — 요청 종료 시 세션 닫음."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
