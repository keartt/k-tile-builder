"""SQLAlchemy engine/SessionLocal + FastAPI dependency `get_db`."""
from __future__ import annotations

from typing import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings


engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,  # stale connection 방지 (장시간 idle 후 ECONNRESET 회피)
    future=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    class_=Session,
)


def get_db() -> Generator[Session, None, None]:
    """FastAPI Depends(get_db) — 요청 종료 시 세션 닫음."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
