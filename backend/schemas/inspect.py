"""Pydantic 스키마 — POST /api/tilesets/inspect 응답.

contract §8 / §10.1 의 응답 형식과 1:1 매핑한다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_serializer, field_validator


class ColumnInfo(BaseModel):
    """SHP/GeoJSON/GPKG 의 단일 컬럼 메타.

    `type` 은 OGR FieldDefn 의 타입명 (`Real` / `Integer` / `Integer64` /
    `String` / `Date` / ...) 을 그대로 사용한다. `numeric` 은 `Real` /
    `Integer` / `Integer64` 일 때 True.
    """

    name: str
    type: str
    numeric: bool
    sample_values: List[Any] = []


class InspectResponse(BaseModel):
    """`POST /api/tilesets/inspect` 의 200 응답.

    - `format` 은 확장자 정규화(`shp`, `geojson`, `gpkg`, `glb`, `gltf`, ...).
    - `columns` 는 컬럼 개념이 없는 입력(glTF/GLB/...) 에서는 빈 리스트.
    - `feature_count` / `source_crs` 는 추출 실패 시 `None`.
    - `expires_at` 는 30분 TTL 만료 시각(UTC, ISO 8601 'Z' 접미사).
    """

    model_config = ConfigDict(from_attributes=False)

    inspect_token: UUID
    format: str
    columns: List[ColumnInfo] = []
    feature_count: Optional[int] = None
    source_crs: Optional[str] = None
    expires_at: datetime

    @field_validator("expires_at", mode="before")
    @classmethod
    def _normalize_dt(cls, v: Any) -> Any:
        if isinstance(v, datetime):
            if v.tzinfo is None:
                return v.replace(tzinfo=timezone.utc)
            return v.astimezone(timezone.utc)
        return v

    @field_serializer("expires_at")
    def _serialize_dt(self, v: datetime) -> str:
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__ = ["ColumnInfo", "InspectResponse"]
