"""Declarative Base. alembic autogenerate가 모델을 발견하려면 이 Base를 import한다."""
from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """모든 ORM 모델의 공통 부모."""

    pass
