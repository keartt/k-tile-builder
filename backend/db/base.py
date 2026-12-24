"""Declarative Base. session.init_db() 가 이 메타데이터로 테이블을 생성한다."""
from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """모든 ORM 모델의 공통 부모."""

    pass
