"""통합 테스트 공용 fixture.

qa-engineer가 사용할 진입점 (fastapi-development §11).
실제 PostGIS DB가 필요하다 — infra-engineer의 alembic 마이그레이션 완료 후 실행.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client() -> TestClient:
    """FastAPI TestClient. 전 모듈 import 후 반환."""
    from backend.main import app

    return TestClient(app)
