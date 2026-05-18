"""/api/tilesets 라우터.

Phase 1: 조회/삭제. Phase 2: 업로드(POST /upload) + worker 큐 등록 추가.
"""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from typing import Optional, get_args
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...db.models import Tileset
from ...db.session import get_db
from ...schemas.tileset import (
    TileType,
    TilesetRead,
    TilesetStatus,
    TilesetSummary,
    tileset_to_read,
)
from ...services.crs_detect import detect_crs
from ...services.queue import enqueue_build
from ...services.upload import save_upload


router = APIRouter(prefix="/api/tilesets", tags=["tilesets"])


_TILE_TYPES = set(get_args(TileType))


@router.post(
    "/upload",
    response_model=TilesetRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="원천 데이터 업로드 + 빌드 시작",
    description=(
        "multipart/form-data로 원천 파일과 메타데이터를 받아 tileset row를 만들고, "
        "백그라운드 worker에 빌드 작업을 등록한다. 응답은 status='pending' TilesetRead."
    ),
    responses={
        400: {"description": "tile_type invalid or file missing"},
        500: {"description": "disk full or storage error"},
    },
)
def upload_tileset(
    background_tasks: BackgroundTasks,
    name: str = Form(..., description="타일셋 이름"),
    tile_type: str = Form(..., description="wmts | terrain | 3dtiles_mago | 3dtiles_pg2b3dm"),
    source_crs: Optional[str] = Form(default=None, description="EPSG:NNNN (미지정 시 자동 감지)"),
    output_crs: str = Form(default=settings.default_output_crs),
    description: Optional[str] = Form(default=None),
    file: UploadFile = File(..., description="원천 파일 (GeoTIFF, SHP, glTF 등)"),
    db: Session = Depends(get_db),
) -> TilesetRead:
    if tile_type not in _TILE_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"invalid tile_type: {tile_type!r}. allowed={sorted(_TILE_TYPES)}",
        )
    if not file or not (file.filename or "").strip():
        raise HTTPException(status_code=400, detail="file missing")

    tileset_id = uuid4()
    tileset = Tileset(
        id=tileset_id,
        name=name,
        description=description,
        tile_type=tile_type,
        status="pending",
        source_crs=source_crs,
        output_crs=output_crs or settings.default_output_crs,
    )
    db.add(tileset)
    db.commit()
    db.refresh(tileset)

    try:
        saved_path = save_upload(file, tileset_id)
    except OSError as exc:
        # 디스크 가득/권한 문제 등 → 부분 파일 정리 후 500
        target_dir = settings.sources_dir / str(tileset_id)
        shutil.rmtree(target_dir, ignore_errors=True)
        tileset.status = "failed"
        tileset.error_message = f"upload failed: {exc}"
        tileset.updated_at = datetime.now(timezone.utc)
        db.commit()
        raise HTTPException(status_code=500, detail=f"upload failed: {exc}") from exc

    resolved_crs = source_crs
    if not resolved_crs:
        # 자동 감지 — 실패해도 사용자가 별도 입력 가능하도록 그냥 None 유지
        try:
            resolved_crs = detect_crs(saved_path)
        except Exception:
            resolved_crs = None

    tileset.source_file_path = str(saved_path)
    tileset.source_crs = resolved_crs
    tileset.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(tileset)

    enqueue_build(background_tasks, tileset.id)

    return tileset_to_read(tileset)


@router.get(
    "",
    response_model=list[TilesetSummary],
    summary="타일셋 목록 조회",
    description="created_at 내림차순으로 전체 타일셋을 반환한다.",
)
def list_tilesets(db: Session = Depends(get_db)) -> list[TilesetSummary]:
    rows = db.execute(
        select(Tileset).order_by(Tileset.created_at.desc())
    ).scalars().all()
    return [TilesetSummary.model_validate(t) for t in rows]


@router.get(
    "/{tileset_id}",
    response_model=TilesetRead,
    summary="타일셋 상세",
    description="단일 타일셋의 메타데이터와 viewer_url_template을 반환한다.",
    responses={404: {"description": "tileset not found"}},
)
def get_tileset(tileset_id: UUID, db: Session = Depends(get_db)) -> TilesetRead:
    tileset = db.get(Tileset, tileset_id)
    if tileset is None:
        raise HTTPException(status_code=404, detail="tileset not found")
    return tileset_to_read(tileset)


@router.get(
    "/{tileset_id}/status",
    response_model=TilesetStatus,
    summary="빌드 상태 폴링",
    description="가벼운 응답(status + updated_at + error_message)만 반환한다.",
    responses={404: {"description": "tileset not found"}},
)
def get_tileset_status(
    tileset_id: UUID, db: Session = Depends(get_db)
) -> TilesetStatus:
    tileset = db.get(Tileset, tileset_id)
    if tileset is None:
        raise HTTPException(status_code=404, detail="tileset not found")
    return TilesetStatus.model_validate(tileset)


@router.delete(
    "/{tileset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="타일셋 삭제",
    description="DB row + storage/tiles/{id}/ + storage/sources/{id}/ 함께 삭제한다.",
    responses={404: {"description": "tileset not found"}},
)
def delete_tileset(tileset_id: UUID, db: Session = Depends(get_db)) -> Response:
    tileset = db.get(Tileset, tileset_id)
    if tileset is None:
        raise HTTPException(status_code=404, detail="tileset not found")

    db.delete(tileset)
    db.commit()

    # 파일시스템 정리 — DB 트랜잭션 성공 후 best-effort 삭제
    for base in (settings.tiles_dir, settings.sources_dir):
        target = base / str(tileset_id)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
