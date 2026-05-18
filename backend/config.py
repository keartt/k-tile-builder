"""Application configuration loaded from environment variables.

PRD §4.2 — DB 접속 정보는 `postgresql://k_tile_user:your_password@localhost:5432/k_tile`.
Production은 .env 분리 (PRD §11).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


# 프로젝트 루트(backend/ 의 부모). storage/ 경로 계산 등에 사용.
PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    """런타임 설정. 환경변수 우선, 없으면 디폴트."""

    database_url: str = os.getenv(
        "DATABASE_URL",
        "postgresql://k_tile_user:your_password@localhost:5432/k_tile",
    )

    # 저장소 경로 (절대)
    storage_root: Path = PROJECT_ROOT / "storage"
    sources_dir: Path = PROJECT_ROOT / "storage" / "sources"
    tiles_dir: Path = PROJECT_ROOT / "storage" / "tiles"
    # Phase 4 보강 — POST /api/tilesets/inspect 의 임시 업로드 보관소.
    # 30분 TTL 후 cleanup; inspect_token 으로 정식 위치(sources_dir/{id}/)로 이동.
    inspect_tmp_dir: Path = PROJECT_ROOT / "storage" / "inspect_tmp"

    # CORS 허용 오리진
    cors_origins: tuple[str, ...] = (
        "http://localhost:3000",
        "http://localhost:5173",
    )

    # 디폴트 출력 좌표계 (Cesium 표준)
    default_output_crs: str = "EPSG:4326"


settings = Settings()
