"""/api/tilesets 라우터.

Phase 1: 조회/삭제. Phase 2: 업로드(POST /upload) + worker 큐 등록 추가.
H027: 빌드 로그 라이브 스트림 (GET /{id}/logs, GET /{id}/logs/stream).
"""
from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime, timezone
from typing import AsyncGenerator, Optional, get_args
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, StreamingResponse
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


# ---------------------------------------------------------------------------
# H027: 빌드 로그 라이브 스트림
#
# 단일 진실 contract: ``_workspace/h027_build_log_stream_contract.md``
# - worker 가 ``storage/tiles/{id}/build.log.jsonl`` 에 JSONL append-only 작성
# - backend 는 두 엔드포인트 노출:
#     GET /api/tilesets/{id}/logs        — raw JSONL (text/plain)
#     GET /api/tilesets/{id}/logs/stream — SSE 라이브 스트림
# ---------------------------------------------------------------------------


_LOG_FILENAME = "build.log.jsonl"

# SSE polling 간격(초). 너무 짧으면 CPU/IO 낭비, 너무 길면 UI latency.
_SSE_POLL_INTERVAL = 1.0
# heartbeat 송출 주기 (proxy timeout 방지) — 15 ticks * 1초 ≈ 15초.
_SSE_HEARTBEAT_TICKS = 15
# SSE 안전 한계 — 2시간 후 자동 종료 (좀비 connection 방어).
_SSE_MAX_DURATION_SEC = 2 * 60 * 60


def _sse(event: str, data: str) -> str:
    """SSE 프레임 1개 생성. ``event:`` 필드는 EventSource.addEventListener 분기용."""
    # data 가 여러 줄이면 SSE 스펙상 각 줄마다 "data:" 가 필요하지만 JSONL 라인은
    # 단일 줄(\n 제거 후 들어옴) 이므로 단순 처리.
    return f"event: {event}\ndata: {data}\n\n"


def _ensure_tileset_exists_or_404(tileset_id: UUID, db: Session) -> None:
    """tileset 미존재 시 404. SSE/raw 두 엔드포인트 공통 가드."""
    if db.get(Tileset, tileset_id) is None:
        raise HTTPException(status_code=404, detail="tileset not found")


@router.get(
    "/{tileset_id}/logs",
    summary="빌드 로그 raw JSONL 조회 (디버깅/다운로드용)",
    description=(
        "`storage/tiles/{id}/build.log.jsonl` 의 전체 내용을 그대로 반환한다. "
        "Content-Type 은 `text/plain; charset=utf-8` 이며 각 라인은 단일 JSON object. "
        "라이브 스트림은 `/logs/stream` 사용."
    ),
    responses={
        200: {
            "description": "JSONL 본문 (각 줄 = JSON object)",
            "content": {"text/plain": {}},
        },
        404: {
            "description": (
                "tileset not found, or no build log "
                "(빌드 시작 전/직후 로그 파일 미생성)"
            )
        },
    },
)
def get_tileset_logs(
    tileset_id: UUID, db: Session = Depends(get_db)
) -> Response:
    _ensure_tileset_exists_or_404(tileset_id, db)

    log_path = settings.tiles_dir / str(tileset_id) / _LOG_FILENAME
    if not log_path.exists():
        raise HTTPException(status_code=404, detail="no build log")

    # FileResponse 가 자동으로 streaming + content-length 처리. 큰 파일도 안전.
    return FileResponse(
        path=str(log_path),
        media_type="text/plain; charset=utf-8",
        filename=_LOG_FILENAME,
    )


@router.get(
    "/{tileset_id}/logs/stream",
    summary="빌드 로그 SSE 라이브 스트림",
    description=(
        "Server-Sent Events 로 `build.log.jsonl` 의 새 라인을 실시간 전송한다. "
        "각 JSONL 라인을 그대로 한 SSE event 로 송출하며 `event:` 필드는 "
        "라인의 `type` 값(line/stage/progress/complete/error). "
        "`complete` 또는 `error` event 송출 후 자동 종료. "
        "파일 미존재(빌드 시작 전) 시에도 200 + heartbeat 만 송출하다가 "
        "파일 생성 즉시 backfill. EventSource 사용 권장 — 자동 재연결 지원."
    ),
    responses={
        200: {
            "description": "SSE stream",
            "content": {"text/event-stream": {}},
        },
        404: {"description": "tileset not found"},
    },
)
async def stream_tileset_logs(
    request: Request,
    tileset_id: UUID,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    # tileset 존재 확인은 generator 시작 전 동기 단계에서. 미존재면 404.
    _ensure_tileset_exists_or_404(tileset_id, db)

    log_path = settings.tiles_dir / str(tileset_id) / _LOG_FILENAME

    async def event_stream() -> AsyncGenerator[str, None]:
        """JSONL 파일 tail → SSE event forward.

        - 매 tick 마다 파일 open/seek(last_pos)/readlines/close. 단순화 우선.
        - partial line(끝에 ``\\n`` 없음) → 그 라인은 처리하지 않고 last_pos 유지,
          다음 tick 에 재시도.
        - JSON parse 실패 → silently skip (다음 tick 에 재읽기로 자동 복구는 안 됨,
          단순 drop). worker BuildLogger 가 항상 valid JSON 만 쓰므로 실용상 무해.
        - ``type == "complete" | "error"`` 송출 직후 generator return → 연결 종료.
        - heartbeat: ~15초마다 ``: heartbeat\\n\\n`` 코멘트 송출.
        - 안전 종료: 누적 경과 시간이 ``_SSE_MAX_DURATION_SEC`` 초과하면 강제 종료.
        - 클라이언트 disconnect: 매 tick ``request.is_disconnected()`` 폴링으로
          확인 후 즉시 return (TestClient/ASGITransport 환경에서는
          ``CancelledError`` 전파가 늦거나 누락되는 케이스가 있어 명시적 체크가
          필요하다).
        """
        last_pos = 0
        heartbeat_counter = 0
        elapsed = 0.0
        # ASGI 응답 헤더를 즉시 flush 하기 위해 generator 진입 직후 빈 코멘트를
        # 한 번 송출한다. 이렇게 하지 않으면 파일이 미존재한 채 첫 yield 까지
        # 최대 15초(`_SSE_HEARTBEAT_TICKS * _SSE_POLL_INTERVAL`) 지연되어
        # ``httpx.AsyncClient.stream`` / EventSource 가 응답 헤더 자체를 받지
        # 못하고 hang 한다. SSE 코멘트(라인 시작이 ``:``)는 EventSource 가
        # 무시하므로 클라이언트 측 dispatch 에는 영향 없음.
        yield ": stream open\n\n"
        try:
            while True:
                # 안전 한계 — 2시간 후 강제 종료.
                if elapsed >= _SSE_MAX_DURATION_SEC:
                    return

                # 클라이언트 연결 끊김 감지 — Starlette Request.is_disconnected()
                # 는 ASGI receive 채널을 폴링한다. disconnect 시 즉시 generator
                # 종료해 백그라운드 task leak 방지.
                if await request.is_disconnected():
                    return

                if log_path.exists():
                    try:
                        with open(log_path, "r", encoding="utf-8") as fh:
                            fh.seek(last_pos)
                            while True:
                                raw = fh.readline()
                                if not raw:
                                    break
                                if not raw.endswith("\n"):
                                    # partial line — 다음 tick 재시도. last_pos 는
                                    # 이 라인 시작 위치 유지 (이미 fh.tell() 갱신
                                    # 전이므로 안전).
                                    break
                                # 라인을 통째로 읽었으니 cursor 갱신.
                                last_pos = fh.tell()
                                stripped = raw.rstrip("\n")
                                try:
                                    obj = json.loads(stripped)
                                except json.JSONDecodeError:
                                    # 깨진 라인 — skip. 다음 tick 부터 정상 처리.
                                    continue
                                event = obj.get("type") or "line"
                                yield _sse(event=event, data=stripped)
                                # heartbeat counter 리셋 — 방금 데이터 보냈으니
                                # proxy timeout 위험 낮음.
                                heartbeat_counter = 0
                                if event in ("complete", "error"):
                                    # contract §6.1 — 종료 마커 직후 generator return.
                                    return
                    except OSError:
                        # 파일이 도중 사라짐/권한 변경 — 다음 tick 에 재시도.
                        pass

                # 데이터 없음 → heartbeat 카운터 증가, 일정 주기마다 heartbeat 송출.
                heartbeat_counter += 1
                if heartbeat_counter >= _SSE_HEARTBEAT_TICKS:
                    heartbeat_counter = 0
                    # SSE 코멘트(서버→클라 ping). EventSource 에는 노출되지 않음.
                    yield ": heartbeat\n\n"

                await asyncio.sleep(_SSE_POLL_INTERVAL)
                elapsed += _SSE_POLL_INTERVAL
        except asyncio.CancelledError:
            # 클라이언트 disconnect — FastAPI 가 CancelledError 던짐.
            # 별도 자원 정리 불필요 (open/close 가 매 tick 내부에 한정).
            raise

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",  # nginx proxy buffering 차단
        "Connection": "keep-alive",
    }
    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers=headers,
    )
