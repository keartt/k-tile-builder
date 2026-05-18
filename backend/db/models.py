"""ORM 모델. PRD §5.1 + tileset-schema §2 준수.

tile_type/status는 DB는 TEXT(String), 검증은 서비스/Pydantic 계층에서 수행.
bbox는 GeoAlchemy2 Geometry(POLYGON, 4326), buildings_3d.geom은 PolyhedralSurfaceZ(4326).
시간은 timezone-aware (TIMESTAMPTZ) — ISO 8601 UTC 직렬화 호환.
"""
from __future__ import annotations

import uuid

from geoalchemy2 import Geometry
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.sql import func

from .base import Base


class Tileset(Base):
    """타일셋 메인 테이블 (PRD §5.1)."""

    __tablename__ = "tilesets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(Text, nullable=False)
    description = Column(Text)
    # enum: 'wmts' | 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm'
    tile_type = Column(String, nullable=False)
    # enum: 'pending' | 'building' | 'done' | 'failed'
    status = Column(String, nullable=False, default="pending")
    source_file_path = Column(Text)  # storage/sources/{id}/{original_name}
    source_crs = Column(String)  # 'EPSG:5186' 형식
    output_crs = Column(String, default="EPSG:4326")
    output_path = Column(Text)  # storage/tiles/{id}/
    bbox = Column(Geometry("POLYGON", srid=4326))  # 빌드 완료 후 채움
    zoom_min = Column(Integer)
    zoom_max = Column(Integer)
    # Phase 4 보강 — tile_type 별 빌드 옵션(예: 3dtiles_mago 의 height_column 등).
    # API contract §9 참조. 미지정 시 null. JSON 객체 그대로 보존하고 worker 에 전달.
    build_params = Column(JSONB)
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

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tileset_id = Column(
        UUID(as_uuid=True),
        ForeignKey("tilesets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    finished_at = Column(DateTime(timezone=True))
    log = Column(Text)
    # enum: 'pending' | 'building' | 'done' | 'failed' (tileset.status와 동일 어휘)
    status = Column(String, nullable=False, default="pending")


class Building3D(Base):
    """pg2b3dm 경로용 건물 3D 지오메트리 (PRD §5.1, tileset-schema §2)."""

    __tablename__ = "buildings_3d"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tileset_id = Column(
        UUID(as_uuid=True),
        ForeignKey("tilesets.id", ondelete="CASCADE"),
        index=True,
    )
    geom = Column(Geometry("POLYHEDRALSURFACEZ", srid=4326))
    attributes = Column(JSONB)
