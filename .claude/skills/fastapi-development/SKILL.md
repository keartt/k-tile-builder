---
name: fastapi-development
description: Cesium 타일 빌드 서비스의 FastAPI 백엔드 개발. 라우터(tilesets CRUD, 업로드, 상태 폴링, 정적 서빙), Pydantic 스키마, SQLAlchemy+GeoAlchemy2 모델(PostGIS), 대용량 파일 업로드, 작업 큐(BackgroundTasks/Celery), 좌표계 자동 감지, OpenAPI 문서를 만들거나 수정할 때 반드시 사용. backend/ 디렉토리, /api/tilesets 엔드포인트, /tiles 정적 서빙을 다룰 때 트리거된다.
---

# FastAPI Development

PRD 6장의 API 명세를 구현하는 표준 가이드.

## 1. 디렉토리 구조

```
backend/
├── main.py                 # FastAPI 앱 진입점
├── api/
│   ├── __init__.py
│   └── routers/
│       ├── tilesets.py     # /api/tilesets/*
│       └── tiles.py        # /tiles/* (정적 서빙 마운트는 main.py에서)
├── db/
│   ├── __init__.py
│   ├── session.py          # SQLAlchemy 엔진/세션
│   ├── base.py             # declarative Base
│   └── models.py           # tilesets, build_jobs, buildings_3d
├── schemas/
│   ├── __init__.py
│   └── tileset.py          # Pydantic DTO
├── services/
│   ├── __init__.py
│   ├── upload.py           # 파일 저장 로직
│   ├── crs_detect.py       # 좌표계 자동 감지
│   └── queue.py            # 작업 큐 추상화 (BackgroundTasks → Celery 교체 가능)
├── alembic/                # 마이그레이션
└── tests/
```

## 2. 모델 정의 (SQLAlchemy + GeoAlchemy2)

```python
# db/models.py
import uuid
from sqlalchemy import Column, String, Integer, Text, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.sql import func
from geoalchemy2 import Geometry
from .base import Base

class Tileset(Base):
    __tablename__ = "tilesets"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(Text, nullable=False)
    description = Column(Text)
    tile_type = Column(String, nullable=False)        # enum 검증은 서비스 계층
    status = Column(String, nullable=False, default="pending")
    source_file_path = Column(Text)
    source_crs = Column(String)
    output_crs = Column(String, default="EPSG:4326")
    output_path = Column(Text)
    bbox = Column(Geometry("POLYGON", srid=4326))
    zoom_min = Column(Integer)
    zoom_max = Column(Integer)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    error_message = Column(Text)
```

`build_jobs`, `buildings_3d`도 `tileset-schema` 스킬 참조해 동일 패턴으로 작성.

## 3. Pydantic 스키마

```python
# schemas/tileset.py
from pydantic import BaseModel, Field
from typing import Optional, Literal
from datetime import datetime
from uuid import UUID

TileType = Literal["wmts", "terrain", "3dtiles_mago", "3dtiles_pg2b3dm"]
Status = Literal["pending", "building", "done", "failed"]

class TilesetCreate(BaseModel):
    name: str
    description: Optional[str] = None
    tile_type: TileType
    source_crs: str = Field(..., examples=["EPSG:5186"])
    output_crs: str = "EPSG:4326"

class TilesetRead(TilesetCreate):
    id: UUID
    status: Status
    source_file_path: Optional[str]
    output_path: Optional[str]
    bbox: Optional[dict]              # GeoJSON Polygon
    zoom_min: Optional[int]
    zoom_max: Optional[int]
    created_at: datetime
    updated_at: datetime
    error_message: Optional[str]
    viewer_url_template: Optional[str]
    class Config:
        from_attributes = True
```

bbox는 DB에서 `ST_AsGeoJSON()`으로 GeoJSON 문자열로 받아 dict로 파싱. ORM에서 자동 변환 안 되므로 서비스 계층에서 처리.

## 4. 라우터 패턴

```python
# api/routers/tilesets.py
from fastapi import APIRouter, UploadFile, File, Form, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session
from ...db.session import get_db
from ...schemas.tileset import TilesetRead, TileType
from ...services import upload as upload_svc, queue as queue_svc

router = APIRouter(prefix="/api/tilesets", tags=["tilesets"])

@router.post("/upload", response_model=TilesetRead, status_code=202)
async def upload_tileset(
    background_tasks: BackgroundTasks,
    name: str = Form(...),
    tile_type: TileType = Form(...),
    source_crs: str = Form(...),
    output_crs: str = Form("EPSG:4326"),
    description: str | None = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    tileset = upload_svc.create_and_store(
        db, name=name, description=description, tile_type=tile_type,
        source_crs=source_crs, output_crs=output_crs, file=file,
    )
    queue_svc.enqueue_build(background_tasks, tileset.id)
    return upload_svc.to_read_model(tileset)

@router.get("", response_model=list[TilesetRead])
def list_tilesets(db: Session = Depends(get_db)):
    ...

@router.get("/{tileset_id}", response_model=TilesetRead)
def get_tileset(tileset_id: UUID, db: Session = Depends(get_db)):
    ...

@router.get("/{tileset_id}/status")
def get_status(tileset_id: UUID, db: Session = Depends(get_db)):
    # 가벼운 폴링용 — 전체 객체 대신 status + progress만
    ...

@router.delete("/{tileset_id}", status_code=204)
def delete_tileset(tileset_id: UUID, db: Session = Depends(get_db)):
    # 파일 + DB row 함께 삭제
    ...
```

## 5. 대용량 업로드

PRD 5GB 제한. 스트리밍 저장으로 메모리 사용 최소화:

```python
# services/upload.py
import aiofiles, os, uuid

async def save_upload_streaming(file: UploadFile, dest_path: str, chunk_size: int = 1024 * 1024):
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    async with aiofiles.open(dest_path, "wb") as f:
        while chunk := await file.read(chunk_size):
            await f.write(chunk)
```

업로드 디스크 검증: 시작 전 free space 확인 (`shutil.disk_usage`), 부족 시 503.

## 6. 좌표계 자동 감지

```python
# services/crs_detect.py
from osgeo import gdal, osr

def detect_crs_from_geotiff(path: str) -> str | None:
    ds = gdal.Open(path)
    if ds is None: return None
    wkt = ds.GetProjection()
    if not wkt: return None
    srs = osr.SpatialReference()
    srs.ImportFromWkt(wkt)
    epsg = srs.GetAuthorityCode(None)
    return f"EPSG:{epsg}" if epsg else None
```

- 자동 감지 결과는 **사용자 입력의 디폴트값**으로만 사용. 무조건 신뢰하지 말 것 (한국 5186/5187은 잘못 감지되는 경우 있음).
- 실패 시 422로 "사용자 입력 필요" 응답.

## 7. 작업 큐 추상화

```python
# services/queue.py
from fastapi import BackgroundTasks
from uuid import UUID

def enqueue_build(background_tasks: BackgroundTasks, tileset_id: UUID):
    from worker.runner import run_build  # worker 모듈
    background_tasks.add_task(run_build, tileset_id)
```

**Celery 마이그레이션 시점:**
- 동시 빌드 요청 2개 이상 또는 30분+ 빌드 작업이 일상화될 때
- API 재시작과 무관하게 큐 보존 필요할 때

마이그레이션 시 이 모듈만 교체. 라우터 코드는 변경 불필요.

## 8. 정적 타일 서빙

`main.py`:
```python
from fastapi.staticfiles import StaticFiles
app.mount("/tiles", StaticFiles(directory="storage/tiles", html=False), name="tiles")
```

3D Tiles는 `.json`, `.b3dm` 등을 정확한 MIME으로 응답해야 Cesium이 로드. StaticFiles는 기본 MIME 처리 가능하나 `.b3dm`은 별도 등록 필요:

```python
import mimetypes
mimetypes.add_type("application/octet-stream", ".b3dm")
mimetypes.add_type("application/octet-stream", ".pnts")
mimetypes.add_type("application/octet-stream", ".i3dm")
mimetypes.add_type("application/octet-stream", ".cmpt")
```

## 9. 헬스 체크

```python
@app.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}
```

## 10. 변경 통지

- API contract 변경 → `_workspace/backend_api_contract.md` 업데이트 → frontend-engineer에게 SendMessage
- DB 모델 변경 → `_workspace/backend_db_models.md` 업데이트 → infra-engineer에게 alembic revision 요청
- worker 호출 인터페이스 변경 → worker-engineer에게 통지

## 11. 테스트 진입점

`tests/integration/`에서 TestClient + 실제 PostGIS로 통합 테스트. qa-engineer가 사용할 fixture:
```python
@pytest.fixture
def client():
    from backend.main import app
    return TestClient(app)
```
