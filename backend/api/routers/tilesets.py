"""/api/tilesets 라우터.

Phase 1: 조회/삭제. Phase 2: 업로드(POST /upload) + worker 큐 등록 추가.
"""
from __future__ import annotations

import json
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
from ...schemas.inspect import InspectResponse
from ...schemas.tileset import (
    TileType,
    TilesetRead,
    TilesetStatus,
    TilesetSummary,
    tileset_to_read,
)
from ...services.crs_detect import detect_crs
from ...services.inspect import (
    UnsupportedInspectInput,
    consume_inspect_token,
    inspect_upload,
)
from ...services.queue import enqueue_build
from ...services.upload import save_upload


router = APIRouter(prefix="/api/tilesets", tags=["tilesets"])


_TILE_TYPES = set(get_args(TileType))


@router.post(
    "/inspect",
    response_model=InspectResponse,
    status_code=status.HTTP_200_OK,
    summary="업로드 전 SHP 컬럼 사전 조회 (Phase 4 보강)",
    description=(
        "multipart/form-data 로 파일을 받아 임시 디렉토리에 저장하고 SHP/GeoJSON/GPKG 의 "
        "컬럼 메타데이터를 응답으로 반환한다. 응답에 포함된 `inspect_token` 을 "
        "`/api/tilesets/upload` 의 `inspect_token` 필드로 전달하면 재업로드 없이 정식 "
        "빌드를 시작할 수 있다. 임시 디렉토리는 30분 TTL 후 자동 정리된다."
    ),
    responses={
        400: {"description": "file missing or unsupported input"},
        500: {"description": "unsafe zip / extraction error"},
    },
)
def inspect_tileset(
    file: Optional[UploadFile] = File(
        default=None,
        description="검사할 파일 (SHP zip / GeoJSON / GPKG / glTF / GLB ...)",
    ),
) -> InspectResponse:
    # contract §8: file 미첨부 시 400 "file missing" (FastAPI 기본 422 우회).
    if not file or not (file.filename or "").strip():
        raise HTTPException(status_code=400, detail="file missing")

    try:
        return inspect_upload(file)
    except UnsupportedInspectInput as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        # zip 안전성 검증 실패 / primary 파일 없음 / 디스크 오류 등.
        raise HTTPException(status_code=500, detail=f"inspect failed: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 — 컬럼 추출 실패 등 모든 잔여 케이스
        raise HTTPException(status_code=500, detail=f"inspect failed: {exc}") from exc


@router.post(
    "/upload",
    response_model=TilesetRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="원천 데이터 업로드 + 빌드 시작",
    description=(
        "multipart/form-data로 원천 파일과 메타데이터를 받아 tileset row를 만들고, "
        "백그라운드 worker에 빌드 작업을 등록한다. 응답은 status='pending' TilesetRead. "
        "Phase 4 보강: `inspect_token` 으로 사전 inspect 결과를 재사용하거나 "
        "`build_params` 로 빌드 옵션(JSON) 을 전달할 수 있다."
    ),
    responses={
        400: {"description": "tile_type invalid, file/inspect_token missing, or build_params invalid"},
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
    inspect_token: Optional[UUID] = Form(
        default=None,
        description="(Phase 4) /api/tilesets/inspect 응답 토큰. 지정 시 file 은 무시.",
    ),
    build_params: Optional[str] = Form(
        default=None,
        description="(Phase 4) tile_type 별 빌드 옵션 JSON 문자열.",
    ),
    file: Optional[UploadFile] = File(
        default=None,
        description="원천 파일 (GeoTIFF, SHP, glTF 등). inspect_token 지정 시 생략 가능.",
    ),
    db: Session = Depends(get_db),
) -> TilesetRead:
    if tile_type not in _TILE_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"invalid tile_type: {tile_type!r}. allowed={sorted(_TILE_TYPES)}",
        )

    # contract §9: inspect_token 도 file 도 없으면 400.
    has_file = bool(file and (file.filename or "").strip())
    if inspect_token is None and not has_file:
        raise HTTPException(status_code=400, detail="file or inspect_token required")

    # build_params 사전 파싱 — DB 저장 전 검증해 잘못된 JSON 을 400 으로 즉시 거절.
    parsed_build_params: Optional[dict] = None
    if build_params is not None and build_params.strip():
        try:
            decoded = json.loads(build_params)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400, detail=f"invalid build_params json: {exc.msg}"
            ) from exc
        if not isinstance(decoded, dict):
            raise HTTPException(
                status_code=400,
                detail="invalid build_params json: top-level value must be an object",
            )
        parsed_build_params = decoded

    tileset_id = uuid4()
    tileset = Tileset(
        id=tileset_id,
        name=name,
        description=description,
        tile_type=tile_type,
        status="pending",
        source_crs=source_crs,
        output_crs=output_crs or settings.default_output_crs,
        build_params=parsed_build_params,
    )
    db.add(tileset)
    db.commit()
    db.refresh(tileset)

    # contract §9: inspect_token 지정 시 file 은 무시 — inspect_tmp 의 파일을 정식 위치로 이동.
    try:
        if inspect_token is not None:
            try:
                saved_path = consume_inspect_token(inspect_token, tileset_id)
            except LookupError as exc:
                # 만료/존재하지 않음 — DB 정리 후 400.
                db.delete(tileset)
                db.commit()
                raise HTTPException(
                    status_code=400, detail="inspect_token expired or not found"
                ) from exc
        else:
            saved_path = save_upload(file, settings.sources_dir / str(tileset_id))
    except HTTPException:
        raise
    except OSError as exc:
        # 디스크 가득/권한 문제 / zip 안전 검증 실패 등 → 부분 파일 정리 후 500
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
