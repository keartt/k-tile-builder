"""ORM 모델. PRD §5.1 + tileset-schema §2 준수.

tile_type/status는 DB는 TEXT(String), 검증은 서비스/Pydantic 계층에서 수행.
SQLite 기본 — bbox 는 GeoJSON Polygon(4326) 을 JSON 그대로 저장.
buildings_3d 는 pg2b3dm 전용 PostGIS 쪽에 있으며 worker 가 직접 생성한다
(worker/services/extrude_sql.py ensure_buildings_3d).
"""
from __future__ import annotations

import uuid

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.sql import func

from .base import Base


class Tileset(Base):
    """타일셋 메인 테이블 (PRD §5.1)."""

    __tablename__ = "tilesets"

    id = Column(Uuid, primary_key=True, default=uuid.uuid4)
    name = Column(Text, nullable=False)
    description = Column(Text)
    # enum: 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm'
    tile_type = Column(String, nullable=False)
    # enum: 'pending' | 'building' | 'done' | 'failed'
    status = Column(String, nullable=False, default="pending")
    source_file_path = Column(Text)  # storage/sources/{id}/{original_name}
    source_crs = Column(String)  # 'EPSG:5186' 형식
    output_crs = Column(String, default="EPSG:4326")
    output_path = Column(Text)  # storage/tiles/{id}/
    bbox = Column(JSON)  # GeoJSON Polygon (4326), 빌드 완료 후 채움
    zoom_min = Column(Integer)
    zoom_max = Column(Integer)
    # Phase 4 보강 — tile_type 별 빌드 옵션(예: 3dtiles_mago 의 height_column 등).
    # API contract §9 참조. 미지정 시 null. JSON 객체 그대로 보존하고 worker 에 전달.
    build_params = Column(JSON)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    error_message = Column(Text)


class BuildJob(Base):
    """빌드 작업 로그 (PRD §5.1)."""

    __tablename__ = "build_jobs"

    id = Column(Uuid, primary_key=True, default=uuid.uuid4)
    tileset_id = Column(
        Uuid,
        ForeignKey("tilesets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    finished_at = Column(DateTime(timezone=True))
    log = Column(Text)
    # enum: 'pending' | 'building' | 'done' | 'failed' (tileset.status와 동일 어휘)
    status = Column(String, nullable=False, default="pending")

