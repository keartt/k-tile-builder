"""Pydantic 스키마. tileset-schema §3 응답 형식을 따른다.

- bbox는 GeoJSON Polygon dict (Cesium에서 바로 사용 가능)
- viewer_url_template은 tile_type에 따라 서비스/응답 계층에서 채움
- 시간 직렬화는 ISO 8601 UTC ('Z' 접미사) — FastAPI/Pydantic 기본 ISO 포맷 + UTC 정규화
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from uuid import UUID

from geoalchemy2.shape import to_shape
from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator


TileType = Literal["wmts", "terrain", "3dtiles_mago", "3dtiles_pg2b3dm"]
Status = Literal["pending", "building", "done", "failed"]


# tile_type → viewer URL 템플릿 매핑 (tileset-schema §4)
VIEWER_URL_TEMPLATES: dict[str, str] = {
    "wmts": "/tiles/{id}/{z}/{x}/{y}.png",
    "terrain": "/tiles/{id}",  # layer.json 자동 탐색
    "3dtiles_mago": "/tiles/{id}/tileset.json",
    "3dtiles_pg2b3dm": "/tiles/{id}/tileset.json",
}


def viewer_url_for(tile_type: str, tileset_id: UUID | str) -> Optional[str]:
    """tile_type별 진입 URL 합성. 알 수 없는 tile_type은 None."""
    template = VIEWER_URL_TEMPLATES.get(tile_type)
    if template is None:
        return None
    return template.replace("{id}", str(tileset_id))


def _geom_to_geojson(geom: Any) -> Optional[dict]:
    """GeoAlchemy2 WKBElement → GeoJSON dict. None 안전."""
    if geom is None:
        return None
    if isinstance(geom, dict):
        return geom
    try:
        shape = to_shape(geom)
        # shapely __geo_interface__는 tuple 사용 → JSON 직렬화 후 재파싱으로 list로 정규화
        return json.loads(json.dumps(shape.__geo_interface__))
    except Exception:
        return None


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """tz-naive면 UTC로 간주, tz-aware면 UTC 변환."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class TilesetBase(BaseModel):
    """공통 필드. Create/Read 양쪽에서 사용."""

    name: str
    description: Optional[str] = None
    tile_type: TileType
    source_crs: Optional[str] = Field(default=None, examples=["EPSG:5186"])
    output_crs: str = "EPSG:4326"


class TilesetCreate(TilesetBase):
    """업로드(Phase 2)용 입력. 현재 라우터에서는 사용 안 함 — 정의만 보관."""

    source_crs: str = Field(..., examples=["EPSG:5186"])


class TilesetRead(TilesetBase):
    """상세 응답. ORM 객체에서 from_attributes로 변환."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: Status
    source_file_path: Optional[str] = None
    output_path: Optional[str] = None
    bbox: Optional[dict] = None  # GeoJSON Polygon
    zoom_min: Optional[int] = None
    zoom_max: Optional[int] = None
    # Phase 4 보강 — tile_type 별 빌드 옵션(JSON). null 허용.
    # contract §9 (3dtiles_mago: height_column/height_scale/height_default/altitude_column).
    build_params: Optional[dict] = None
    created_at: datetime
    updated_at: datetime
    error_message: Optional[str] = None
    viewer_url_template: Optional[str] = None

    # --- validators (ORM → DTO 변환 시 정규화) ---
    @field_validator("bbox", mode="before")
    @classmethod
    def _normalize_bbox(cls, v: Any) -> Optional[dict]:
        return _geom_to_geojson(v)

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def _normalize_dt(cls, v: Any) -> Any:
        if isinstance(v, datetime):
            return _to_utc(v)
        return v

    # --- serializers (ISO 8601 UTC + 'Z' 접미사) ---
    @field_serializer("created_at", "updated_at")
    def _serialize_dt(self, v: datetime) -> str:
        # _to_utc로 항상 tz-aware UTC라고 가정
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TilesetSummary(BaseModel):
    """목록 요약. 현재는 TilesetRead와 동일 필드를 제공하되, 향후 경량화 여지."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    tile_type: TileType
    status: Status
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def _normalize_dt(cls, v: Any) -> Any:
        if isinstance(v, datetime):
            return _to_utc(v)
        return v

    @field_serializer("created_at", "updated_at")
    def _serialize_dt(self, v: datetime) -> str:
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TilesetStatus(BaseModel):
    """폴링용 경량 응답."""

    model_config = ConfigDict(from_attributes=True)

    status: Status
    updated_at: datetime
    error_message: Optional[str] = None

    @field_validator("updated_at", mode="before")
    @classmethod
    def _normalize_dt(cls, v: Any) -> Any:
        if isinstance(v, datetime):
            return _to_utc(v)
        return v

    @field_serializer("updated_at")
    def _serialize_dt(self, v: datetime) -> str:
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tileset_to_read(orm_obj: Any) -> TilesetRead:
    """ORM Tileset → TilesetRead. viewer_url_template 자동 채움."""
    dto = TilesetRead.model_validate(orm_obj)
    return dto.model_copy(
        update={"viewer_url_template": viewer_url_for(orm_obj.tile_type, orm_obj.id)}
    )
