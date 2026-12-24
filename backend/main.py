"""FastAPI 앱 진입점.

실행: `uvicorn backend.main:app --reload` (conda env `k_tile_builder` 활성화 후)
"""
from __future__ import annotations

import mimetypes

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .api.routers import tilesets as tilesets_router
from .config import settings
from .db.session import get_db, init_db


class TileStaticFiles(StaticFiles):
    """``StaticFiles`` 의 얇은 래퍼 — Cesium quantized-mesh 호환 헤더 추가.

    ``ctb-tile -C`` 가 생성한 ``.terrain`` 파일은 디스크에 **gzip 압축 상태**로
    저장된다. 기본 ``StaticFiles`` 는 ``Content-Encoding`` 헤더를 부여하지 않아
    브라우저가 압축 해제를 하지 않고 raw gzip 바이트를 Cesium 에 넘긴다 →
    ``CesiumTerrainProvider`` 가 ``vertexCount`` 필드를 잘못 읽어 거대 정수를
    얻고 ``RangeError: Invalid typed array length: …`` 로 검은 화면이 된다.

    여기서 ``.terrain`` 응답에만 ``Content-Encoding: gzip`` 을 부착해 브라우저가
    자동 해제하도록 한다. 디스크는 압축 상태 유지(저장 용량 절감).
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if path.endswith(".terrain"):
            response.headers["content-encoding"] = "gzip"
        return response


# 3D Tiles / quantized-mesh 바이너리 MIME 등록 (fastapi-development §8)
mimetypes.add_type("application/octet-stream", ".b3dm")
mimetypes.add_type("application/octet-stream", ".pnts")
mimetypes.add_type("application/octet-stream", ".i3dm")
mimetypes.add_type("application/octet-stream", ".cmpt")
# Phase 3: ctb-tile 산출물. 기본 추측은 text/plain 으로 떨어져 proxy 의 gzip
# 재처리가 이중압축 위험을 만든다 (.terrain 자체가 이미 gzip 압축).
mimetypes.add_type("application/octet-stream", ".terrain")
# Phase 4: mago tilesVersion 1.1 또는 향후 glTF 컨텐츠를 정적 서빙할 때 필요.
# 현재 Phase 4 는 -tilesVersion 1.0 -outputType b3dm 을 명시하지만, 사용자가
# 1.1 출력을 직접 업로드/빌드할 경우 .glb 가 text/plain 으로 떨어져 Cesium 이
# 파싱 실패한다. 표준 IANA MIME 인 model/gltf-binary 로 명시.
mimetypes.add_type("model/gltf-binary", ".glb")
# Phase 5: pg2b3dm 2.27 산출물은 3D Tiles 1.1 implicit tiling 기본 — content/*.glb
# 외에 subtrees/*.subtree 파일을 함께 만들고 tileset.json 의 implicit availability
# 가 이를 참조한다. 명시 등록 없으면 text/plain 으로 떨어져 Cesium 이 파싱 실패.
mimetypes.add_type("application/octet-stream", ".subtree")


app = FastAPI(
    title="k_tile_builder API",
    description=(
        "Cesium 타일 빌드 서비스 (PRD §6). "
        "Phase 1에서는 조회/삭제와 정적 서빙만 노출. "
        "업로드/빌드 트리거는 Phase 2에서 추가."
    ),
    version="0.1.0",
)


# CORS — React dev(5173/3000) + Docker frontend(8080) 기본 허용.
# CORS_ORIGINS=* 한 줄이면 모든 origin 허용 (대신 credentials 미허용 — 브라우저 정책).
_origins = list(settings.cors_origins)
_wildcard = _origins == ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _wildcard else _origins,
    allow_credentials=not _wildcard,
    allow_methods=["*"],
    allow_headers=["*"],
)


# 메타데이터 DB 스키마 보장 (SQLite 파일이 없으면 생성).
init_db()

# 라우터 등록
app.include_router(tilesets_router.router)


# 정적 타일 서빙. storage/tiles 디렉토리가 없으면 생성하여 mount 실패 회피.
settings.tiles_dir.mkdir(parents=True, exist_ok=True)
# Phase 4 보강 — inspect_tmp/ 도 사전 생성 (없으면 inspect endpoint 첫 호출 시 race).
settings.inspect_tmp_dir.mkdir(parents=True, exist_ok=True)
app.mount(
    "/tiles",
    TileStaticFiles(directory=str(settings.tiles_dir), html=False),
    name="tiles",
)


@app.get("/health", tags=["health"], summary="헬스 체크 (DB SELECT 1)")
def health(db: Session = Depends(get_db)) -> dict:
    """DB 연결 + SELECT 1로 가용성 확인. 실패 시 503."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail=f"db unavailable: {exc}") from exc
    return {"status": "ok"}
