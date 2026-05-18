"""원천 파일 업로드 저장 (스트리밍, path traversal 방지)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from uuid import UUID

from fastapi import UploadFile

from ..config import settings


CHUNK_SIZE = 4 * 1024 * 1024  # 4MB — PRD §10.1 5GB 가정에 맞춘 청크


def save_upload(upload_file: UploadFile, tileset_id: UUID) -> Path:
    """`storage/sources/{tileset_id}/{basename}` 으로 스트리밍 저장 후 절대 경로 반환.

    - 파일명은 `os.path.basename`으로 정규화 (path traversal 방지)
    - shutil.copyfileobj로 4MB 청크 스트리밍 (메모리 사용 최소화)
    """
    original_name = upload_file.filename or "uploaded.bin"
    safe_name = os.path.basename(original_name) or "uploaded.bin"

    dest_dir = settings.sources_dir / str(tileset_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (dest_dir / safe_name).resolve()

    # SpooledTemporaryFile 기반 file 객체. seek(0)으로 처음부터 읽도록 보장.
    try:
        upload_file.file.seek(0)
    except Exception:
        pass

    with open(dest_path, "wb") as out:
        shutil.copyfileobj(upload_file.file, out, length=CHUNK_SIZE)

    return dest_path
