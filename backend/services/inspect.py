"""`POST /api/tilesets/inspect` 백엔드 서비스.

- 사용자가 어떤 컬럼이 높이인지 모르는 SHP/GeoJSON/GPKG 입력의 컬럼 목록을
  미리 제공하기 위한 임시 업로드 흐름.
- 저장 위치는 `storage/inspect_tmp/{inspect_token}/`. 30분 TTL.
- 정식 업로드 시 `inspect_token` 으로 참조하면 디렉토리 자체를 정식 위치
  (`storage/sources/{tileset_id}/`) 로 move.

contract:
- `_workspace/backend_api_contract.md` §8 (POST /api/tilesets/inspect)
- `_workspace/backend_api_contract.md` §10.1 (worker.inspect.extract_shp_columns)
"""
from __future__ import annotations

import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from uuid import UUID, uuid4

from fastapi import UploadFile

from ..config import settings
from ..schemas.inspect import ColumnInfo, InspectResponse
from .upload import save_upload


# 30분 TTL. inspect endpoint 호출 시점에 한 번 cleanup 수행.
INSPECT_TTL_SECONDS = 30 * 60

# `worker.inspect.extract_shp_columns` 가 vector 입력이 아닌 경우 columns 가 비어
# 있고, 라우터/서비스에서 "지원하지 않는 입력" 으로 분류해야 하는 확장자.
# contract §8: glTF/GLB 등은 정상 응답(columns=[]). 진짜 인식 불가만 400.
_KNOWN_INSPECT_EXTS: frozenset[str] = frozenset({
    ".shp", ".geojson", ".json", ".gpkg",
    ".gltf", ".glb",
    ".ifc", ".obj", ".dae", ".3ds", ".kml",
    ".fbx", ".las", ".laz",
    ".zip",  # zip 은 라우터/`save_upload` 가 안전 해제 후 내부 primary 로 분기
})


class UnsupportedInspectInput(ValueError):
    """확장자가 인식 불가 — 400 으로 매핑."""


def inspect_upload(file: UploadFile) -> InspectResponse:
    """업로드된 파일의 컬럼 메타데이터를 추출하여 임시 토큰과 함께 반환.

    Args:
        file: multipart UploadFile.

    Returns:
        InspectResponse — `inspect_token` 으로 30분 안에 정식 업로드 가능.

    Raises:
        UnsupportedInspectInput: 인식 불가 확장자 (400 매핑).
        OSError: zip 안전성 검증 실패 / 인식된 primary 파일 없음 등 (500 매핑).
        Exception: 컬럼 추출 실패 (500 매핑).
    """
    _cleanup_expired_inspect_dirs()

    inspect_token = uuid4()
    dest_dir = settings.inspect_tmp_dir / str(inspect_token)

    # 확장자 사전 검사 — zip 이면 내부에서 primary 우선순위로 결정되므로 통과시킨다.
    original_name = (file.filename or "uploaded.bin")
    ext = Path(original_name).suffix.lower()
    if ext not in _KNOWN_INSPECT_EXTS:
        raise UnsupportedInspectInput(f"unsupported inspect input: {ext or '(none)'}")

    # 저장 — save_upload 가 zip 자동 해제 + primary 파일 선택까지 책임진다.
    # 실패 시 부분 파일 정리 후 raise.
    try:
        primary_path = save_upload(file, dest_dir)
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise

    # 컬럼 추출 — 지연 import (worker 패키지 import 비용 회피 + 테스트에서 monkeypatch).
    try:
        from worker.inspect import extract_shp_columns  # type: ignore[import-not-found]

        meta = extract_shp_columns(primary_path)
    except Exception:
        # 추출 실패는 라우터에서 500 으로 전파. 디렉토리는 보존하지 않는다.
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise

    # InspectResponse 빌드. meta 는 dict (contract §10.1).
    columns_raw = meta.get("columns") or []
    columns = [ColumnInfo.model_validate(c) for c in columns_raw]

    expires_at = datetime.now(timezone.utc) + timedelta(seconds=INSPECT_TTL_SECONDS)

    return InspectResponse(
        inspect_token=inspect_token,
        format=str(meta.get("format") or ext.lstrip(".") or "unknown"),
        columns=columns,
        feature_count=meta.get("feature_count"),
        source_crs=meta.get("source_crs"),
        expires_at=expires_at,
    )


def consume_inspect_token(token: UUID, tileset_id: UUID) -> Path:
    """`inspect_token` 으로 임시 디렉토리를 정식 sources 위치로 이동.

    Args:
        token: 클라이언트가 inspect 응답에서 받은 토큰.
        tileset_id: 새로 만든 tileset row 의 id.

    Returns:
        이동 후 디렉토리 안의 primary 파일 절대 경로.

    Raises:
        LookupError: 토큰이 만료되었거나 디렉토리가 존재하지 않을 때.
    """
    src_dir = settings.inspect_tmp_dir / str(token)
    if not src_dir.is_dir():
        raise LookupError(f"inspect token not found: {token}")

    # mtime 기준 만료 검사. inspect_upload 가 저장 직후 mtime 을 갱신했다고 가정.
    try:
        mtime = src_dir.stat().st_mtime
    except OSError as exc:
        raise LookupError(f"inspect token unreadable: {token}: {exc}") from exc

    age = time.time() - mtime
    if age > INSPECT_TTL_SECONDS:
        # 만료 — 정리 시도(best-effort).
        shutil.rmtree(src_dir, ignore_errors=True)
        raise LookupError(f"inspect token expired: {token}")

    dest_dir = settings.sources_dir / str(tileset_id)
    if dest_dir.exists():
        # 동일 tileset_id 가 이미 sources 에 존재 — 안전하게 기존 항목 제거 후 이동.
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)

    # shutil.move 는 cross-device 도 처리 (같은 disk 라 보통 rename).
    shutil.move(str(src_dir), str(dest_dir))

    # 이동 후 primary 파일 재선정 — `save_upload` 의 동일 우선순위 함수를 재사용.
    from .upload import _select_primary_file  # 내부 호환 import (선언적 의존성 명시).

    return _select_primary_file(dest_dir.resolve())


def _cleanup_expired_inspect_dirs() -> None:
    """`inspect_tmp_dir` 의 만료된 하위 디렉토리(30분 초과)를 통째로 제거.

    별도 메타파일 없이 디렉토리 mtime 만으로 판단 — `save_upload` 후 디렉토리
    mtime 이 최신 상태가 되어 있다는 점에 의존한다.
    """
    root = settings.inspect_tmp_dir
    if not root.is_dir():
        return

    now = time.time()
    for child in root.iterdir():
        if not child.is_dir():
            continue
        try:
            mtime = child.stat().st_mtime
        except OSError:
            continue
        if (now - mtime) > INSPECT_TTL_SECONDS:
            shutil.rmtree(child, ignore_errors=True)


__all__ = [
    "INSPECT_TTL_SECONDS",
    "InspectResponse",
    "UnsupportedInspectInput",
    "consume_inspect_token",
    "inspect_upload",
]
