"""원천 파일 업로드 저장 (스트리밍, path traversal 방지).

Phase 4 보강: `.zip` 업로드 자동 감지 → 안전한 압축 해제 후
mago-3d-tiler가 인식 가능한 primary 파일을 선택해 반환.
SHP는 `.shp + .shx + .dbf + .prj (+ .cpg)` 사이드카가 같은 디렉토리에
풀려 있어야 하는데, multipart 업로드는 단일 파일 필드 — 그래서 zip이
가장 깔끔한 운반 형식.
"""
from __future__ import annotations

import os
import shutil
import zipfile
from pathlib import Path

from fastapi import UploadFile


CHUNK_SIZE = 4 * 1024 * 1024  # 4MB — PRD §10.1 5GB 가정에 맞춘 청크


# mago-3d-tiler 가 직접 인식하는 입력 확장자. 우선순위 = 인덱스 (앞이 강함).
# zip 안에 여러 후보가 섞여 있어도 결정적으로 primary 를 고를 수 있게 정렬 보장.
_PRIMARY_EXT_PRIORITY: tuple[str, ...] = (
    ".shp",
    ".gltf",
    ".glb",
    ".ifc",
    ".obj",
    ".dae",
    ".3ds",
    ".geojson",
    ".kml",
)


def save_upload(upload_file: UploadFile, dest_dir: Path) -> Path:
    """주어진 `dest_dir` 로 스트리밍 저장 후 primary 파일 절대 경로 반환.

    Phase 4 보강에서 `dest_dir` 가 인자화되었다 — 정식 업로드 경로는
    `storage/sources/{tileset_id}/`, inspect endpoint 는
    `storage/inspect_tmp/{inspect_token}/` 으로 동일 로직을 재사용한다.

    - 단일 파일 업로드: `dest_dir/{basename}` 으로 저장 후 그 경로 반환 (기존 동작).
    - `.zip` 업로드: 임시 zip 으로 저장 → 안전 해제 → zip 삭제 →
      primary 파일(`_PRIMARY_EXT_PRIORITY` 순) 결정 → 그 경로 반환.

    공통 규약:
    - 파일명은 `os.path.basename`으로 정규화 (path traversal 방지)
    - shutil.copyfileobj 로 4MB 청크 스트리밍 (메모리 사용 최소화)
    - 해제 중 path traversal/심볼릭링크 멤버는 `OSError` raise
    """
    original_name = upload_file.filename or "uploaded.bin"
    safe_name = os.path.basename(original_name) or "uploaded.bin"

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (dest_dir / safe_name).resolve()

    # SpooledTemporaryFile 기반 file 객체. seek(0)으로 처음부터 읽도록 보장.
    try:
        upload_file.file.seek(0)
    except Exception:
        pass

    with open(dest_path, "wb") as out:
        shutil.copyfileobj(upload_file.file, out, length=CHUNK_SIZE)

    # zip 이면 해제 후 primary 파일로 치환. 그 외엔 그대로 반환.
    if safe_name.lower().endswith(".zip"):
        return _explode_zip_and_select_primary(dest_path, dest_dir)

    return dest_path


def _explode_zip_and_select_primary(zip_path: Path, dest_dir: Path) -> Path:
    """zip 을 dest_dir 에 안전 해제 → 원본 zip 삭제 → primary 파일 경로 반환.

    실패 시 raise — 호출자(라우터)가 sources/{id}/ 디렉토리 cleanup 담당.
    """
    dest_dir_resolved = dest_dir.resolve()

    with zipfile.ZipFile(zip_path, "r") as zf:
        # 1) 모든 멤버를 사전 검증 (path traversal / 절대경로 / 심볼릭링크).
        members = zf.infolist()
        for info in members:
            _assert_safe_zip_member(info, dest_dir_resolved)

        # 2) 실제 해제 — 파일명 정규화는 위에서 검증 끝났으므로 extractall 안전.
        zf.extractall(path=dest_dir_resolved)

    # 3) 원본 zip 삭제 (디스크 절약). 실패해도 빌드는 가능하지만 명시적으로 raise.
    try:
        zip_path.unlink()
    except OSError:
        # 삭제 실패는 비치명적 — 경고 수준. raise 하면 업로드 전체가 실패하므로 swallow.
        pass

    # 4) primary 파일 선정.
    return _select_primary_file(dest_dir_resolved)


def _assert_safe_zip_member(info: zipfile.ZipInfo, dest_dir: Path) -> None:
    """zip 멤버 한 건이 dest_dir 바깥을 가리키지 않는지 검사.

    검사 항목:
    - 절대경로 멤버 (`/etc/passwd` 같은 패턴) 거부
    - `..` 세그먼트 포함 거부
    - 백슬래시(Windows zip)는 슬래시로 정규화 후 동일 규칙
    - 심볼릭링크 멤버(`external_attr` 의 S_IFLNK 비트) 거부
    """
    raw = info.filename
    # Windows zip 호환을 위해 backslash 도 슬래시로 정규화.
    normalized = raw.replace("\\", "/")

    if normalized.startswith("/"):
        raise OSError(f"unsafe zip member (absolute path): {raw!r}")

    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise OSError(f"unsafe zip member (parent traversal): {raw!r}")

    # 합쳐서 dest_dir 안에 들어오는지 최종 확인 — 위 검사가 빠뜨린 코너 케이스 대비.
    target = (dest_dir / normalized).resolve()
    try:
        target.relative_to(dest_dir)
    except ValueError as exc:
        raise OSError(f"unsafe zip member (escapes dest dir): {raw!r}") from exc

    # 심볼릭링크 거부 — Unix zip 의 external_attr 상위 16비트에 모드.
    # S_IFLNK = 0o120000.
    mode = (info.external_attr >> 16) & 0xFFFF
    if mode and (mode & 0o170000) == 0o120000:
        raise OSError(f"unsafe zip member (symlink): {raw!r}")


def _select_primary_file(dest_dir: Path) -> Path:
    """해제된 파일 트리에서 primary 파일을 결정.

    `_PRIMARY_EXT_PRIORITY` 의 앞 확장자가 우선. 같은 확장자가 여러 개면
    이름 정렬 후 첫 번째 (결정적 동작 보장 — 테스트/리빌드 재현성).
    """
    # 모든 파일을 한 번 훑어 확장자별로 모은다.
    found: dict[str, list[Path]] = {ext: [] for ext in _PRIMARY_EXT_PRIORITY}
    for path in dest_dir.rglob("*"):
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext in found:
            found[ext].append(path)

    for ext in _PRIMARY_EXT_PRIORITY:
        candidates = sorted(found[ext], key=lambda p: str(p).lower())
        if candidates:
            return candidates[0].resolve()

    # 후보 0건 — 사용자 입력 결함.
    listing = sorted(p.name for p in dest_dir.rglob("*") if p.is_file())
    raise OSError(
        "zip does not contain a recognized mago input file: "
        f"expected one of {list(_PRIMARY_EXT_PRIORITY)}; found {listing}"
    )
