"""Application configuration loaded from environment variables.

루트 ``.env`` 가 backend / frontend / scripts 공통의 단일 진실 소스.
운영 환경에서는 ``.env`` 대신 플랫폼 환경변수(systemd / docker / k8s)로 주입하면
``load_dotenv`` 는 파일이 없어도 조용히 통과하므로 그대로 사용 가능하다.

기본값은 로컬 개발 디폴트 (PRD §4.2 / §11).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


# 프로젝트 루트(backend/ 의 부모). storage/ 경로 계산 등에 사용.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 루트 ``.env`` 한 번 로드. override=False — 셸/플랫폼에서 이미 정의된 변수가 우선.
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _parse_csv(value: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    if not value:
        return default
    items = tuple(part.strip() for part in value.split(",") if part.strip())
    return items or default


def _resolve_storage_root() -> Path:
    raw = os.getenv("STORAGE_ROOT")
    if not raw:
        return PROJECT_ROOT / "storage"
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()


@dataclass(frozen=True)
class Settings:
    """런타임 설정. 환경변수 우선, 없으면 디폴트."""

    # 메타데이터 DB (tilesets / build_jobs). 기본은 storage 아래 SQLite 파일 —
    # 파일이 없으면 기동 시 스키마까지 자동 생성. 빈 문자열도 미지정으로 취급.
    database_url: str = field(
        default_factory=lambda: os.getenv("DATABASE_URL")
        or f"sqlite:///{_resolve_storage_root() / 'k_tile.db'}"
    )

    # pg2b3dm 파이프라인 전용 PostGIS(+SFCGAL). pg2b3dm 도구 자체가 PostgreSQL
    # 에서만 읽으므로 이 경로만은 PostGIS 필수. 비어 있으면 pg2b3dm 빌드만 실패한다.
    postgis_url: str = os.getenv("POSTGIS_URL", "")

    # 저장소 경로 (절대) — STORAGE_ROOT 환경변수로 오버라이드 가능.
    storage_root: Path = field(default_factory=_resolve_storage_root)
    sources_dir: Path = field(default_factory=lambda: _resolve_storage_root() / "sources")
    tiles_dir: Path = field(default_factory=lambda: _resolve_storage_root() / "tiles")
    # Phase 4 보강 — POST /api/tilesets/inspect 의 임시 업로드 보관소.
    # 30분 TTL 후 cleanup; inspect_token 으로 정식 위치(sources_dir/{id}/)로 이동.
    inspect_tmp_dir: Path = field(
        default_factory=lambda: _resolve_storage_root() / "inspect_tmp"
    )

    # CORS 허용 오리진 — 콤마 구분 환경변수. ``*`` 한 항목이면 전부 허용.
    # Docker 배포의 기본 패턴은 frontend Nginx 가 /api 를 reverse-proxy 하므로
    # 동일 origin → CORS 자체가 필요 없다. 외부 도구에서 직접 호출하려면 명시.
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: _parse_csv(
            os.getenv("CORS_ORIGINS"),
            ("http://localhost:3000", "http://localhost:5173", "http://localhost:8080"),
        )
    )

    # 디폴트 출력 좌표계 (Cesium 표준)
    default_output_crs: str = os.getenv("DEFAULT_OUTPUT_CRS", "EPSG:4326")


settings = Settings()
