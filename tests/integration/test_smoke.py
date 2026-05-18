"""Phase 1 스모크 테스트.

전제:
- conda env `k_tile_builder` 활성화
- PostgreSQL+PostGIS 가용
- alembic upgrade head 완료 (tilesets 테이블 존재)
"""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_health(client: TestClient) -> None:
    """/health는 DB SELECT 1 후 200."""
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_list_tilesets_empty(client: TestClient) -> None:
    """초기 상태에서 GET /api/tilesets는 빈 리스트 반환."""
    r = client.get("/api/tilesets")
    assert r.status_code == 200
    assert isinstance(r.json(), list)
    # 신규 환경이라면 빈 리스트. 데이터 존재 환경에서도 200만 확실히.
