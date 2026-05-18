"""Phase 4 보강 — POST /api/tilesets/inspect.

contract §8 응답 형식 검증. worker.inspect.extract_shp_columns 는 실제 호출.

전제:
- conda env ``k_tile_builder`` (osgeo.ogr 가용)
- PostgreSQL + PostGIS 가용 (alembic head 적용)
"""
from __future__ import annotations

import io
import os
import shutil
import time
import zipfile
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient


PROJECT_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# 공통 cleanup — inspect_tmp 에 남은 테스트 잔여물 제거.
# ---------------------------------------------------------------------------


def _cleanup_inspect_tmp(token: str | None = None) -> None:
    from backend.config import settings

    if token:
        target = settings.inspect_tmp_dir / token
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        return

    if settings.inspect_tmp_dir.exists():
        for child in settings.inspect_tmp_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)


# ---------------------------------------------------------------------------
# SHP zip 업로드 → 컬럼 응답 검증
# ---------------------------------------------------------------------------


def test_inspect_shp_zip_returns_columns(
    client: TestClient, sample_shp_zip_bytes: bytes
) -> None:
    files = {
        "file": ("sample_buildings.zip", sample_shp_zip_bytes, "application/zip"),
    }
    r = client.post("/api/tilesets/inspect", files=files)
    assert r.status_code == 200, r.text
    body = r.json()

    # 응답 기본 형태
    assert "inspect_token" in body
    token = body["inspect_token"]
    # UUID 파싱 가능해야 함
    UUID(token)

    assert body["format"] == "shp", body["format"]
    assert isinstance(body["columns"], list)
    assert len(body["columns"]) > 0, "expected at least one column from SHP fixture"

    # contract §8 의 컬럼 구조
    for col in body["columns"]:
        assert "name" in col
        assert "type" in col
        assert "numeric" in col
        assert "sample_values" in col
        assert isinstance(col["sample_values"], list)

    # HEIGHT 컬럼이 보여야 한다 (sample_buildings.geojson 의 properties).
    names = [c["name"] for c in body["columns"]]
    # ESRI Shapefile dbf 컬럼은 최대 10자로 잘려서 'HEIGHT' 또는 대문자 보존이 일반적.
    assert any(n.upper().startswith("HEIGHT") for n in names), names

    assert body["feature_count"] == 4 or body["feature_count"] is None  # 4 buildings

    assert "expires_at" in body
    _cleanup_inspect_tmp(token)


# ---------------------------------------------------------------------------
# GLB 업로드 → columns=[] / format='glb'
# ---------------------------------------------------------------------------


def test_inspect_glb_returns_empty_columns(client: TestClient) -> None:
    """glTF binary header 만 흉내낸 더미 GLB. worker.inspect 는 비-벡터로 처리."""
    glb_bytes = b"glTF" + b"\x02\x00\x00\x00" + b"\x00" * 8  # minimal placeholder
    files = {"file": ("dummy.glb", glb_bytes, "model/gltf-binary")}

    r = client.post("/api/tilesets/inspect", files=files)
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["format"] == "glb"
    assert body["columns"] == []
    assert body["feature_count"] is None
    assert body["source_crs"] is None

    _cleanup_inspect_tmp(body["inspect_token"])


# ---------------------------------------------------------------------------
# file 미첨부 → 400 "file missing" (contract §8)
# ---------------------------------------------------------------------------


def test_inspect_without_file_returns_400(client: TestClient) -> None:
    r = client.post("/api/tilesets/inspect")
    assert r.status_code == 400, r.text
    assert r.json().get("detail") == "file missing"


# ---------------------------------------------------------------------------
# 손상된 zip → 500
# ---------------------------------------------------------------------------


def test_inspect_corrupt_zip_returns_500(client: TestClient) -> None:
    """zip magic 으로 시작하지 않는 파일을 .zip 이름으로 올림 → BadZipFile → 500."""
    corrupt = b"not a zip at all" * 100
    files = {"file": ("broken.zip", corrupt, "application/zip")}

    r = client.post("/api/tilesets/inspect", files=files)
    assert r.status_code == 500, r.text
    detail = r.json().get("detail", "")
    assert "inspect failed" in detail.lower(), detail


# ---------------------------------------------------------------------------
# 만료된 토큰 → /api/tilesets/upload 에서 400
#
# (inspect endpoint 자체는 토큰을 발급만 하므로 만료 시나리오는 upload 흐름에서 발생.)
# ---------------------------------------------------------------------------


def test_upload_with_expired_inspect_token_returns_400(
    client: TestClient, sample_shp_zip_bytes: bytes
) -> None:
    """inspect_tmp/{token}/ 의 mtime 을 31분 전으로 강제 백워드 → upload 시 400."""
    from backend.config import settings
    from backend.services.inspect import INSPECT_TTL_SECONDS

    # 1) 일단 정상 inspect 호출로 토큰 발급.
    files = {
        "file": ("sample_buildings.zip", sample_shp_zip_bytes, "application/zip"),
    }
    r = client.post("/api/tilesets/inspect", files=files)
    assert r.status_code == 200, r.text
    token = r.json()["inspect_token"]

    # 2) 해당 디렉토리 mtime 을 (TTL + 60초) 만큼 과거로 백워드.
    target = settings.inspect_tmp_dir / token
    assert target.is_dir()
    past = time.time() - (INSPECT_TTL_SECONDS + 60)
    os.utime(target, (past, past))

    # 3) upload 시도 → 400.
    r2 = client.post(
        "/api/tilesets/upload",
        data={
            "name": "expired-token-test",
            "tile_type": "3dtiles_mago",
            "source_crs": "EPSG:4326",
            "inspect_token": token,
        },
    )
    assert r2.status_code == 400, r2.text
    detail = r2.json().get("detail", "")
    assert "inspect_token" in detail.lower(), detail
    assert "expired" in detail.lower() or "not found" in detail.lower(), detail

    _cleanup_inspect_tmp(token)
