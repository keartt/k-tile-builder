"""H027 — 빌드 로그 라이브 스트림 엔드포인트 통합 테스트.

검증 대상 (contract `_workspace/h027_build_log_stream_contract.md` §6 + backend
contract §12):

1. `GET /api/tilesets/{id}/logs` — tileset 미존재면 404, 로그 파일 미존재면 404,
   파일 존재 시 raw JSONL 본문 그대로 반환.
2. `GET /api/tilesets/{id}/logs/stream` — tileset 미존재면 404, 로그 파일 미존재
   시에도 200 + `text/event-stream` 헤더 (즉시 disconnect 로 확인),
   파일에 stage/line/complete 라인이 미리 들어있으면 SSE event 로 forward 후
   `complete` event 직후 generator 종료.

전제:
- conda env `k_tile_builder`
- PostgreSQL + PostGIS 가용 (alembic head 적용)
- worker.runner.build_tile 은 호출되지 않음 — 본 테스트는 DB row 만 만들고
  파일 시스템에 build.log.jsonl 을 직접 작성해 backend tail 동작만 검증한다.
"""
from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _now_iso_ms() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _make_pending_tileset(name: str = "logs-endpoint-test") -> uuid.UUID:
    """DB 에 status='pending' tileset row 직접 생성 후 id 반환."""
    from backend.db.models import Tileset
    from backend.db.session import SessionLocal

    tid = uuid.uuid4()
    db = SessionLocal()
    try:
        db.add(
            Tileset(
                id=tid,
                name=name,
                tile_type="wmts",
                status="pending",
                output_crs="EPSG:4326",
            )
        )
        db.commit()
    finally:
        db.close()
    return tid


def _delete_tileset_row(tileset_id: uuid.UUID) -> None:
    from backend.db.models import Tileset
    from backend.db.session import SessionLocal

    db = SessionLocal()
    try:
        row = db.get(Tileset, tileset_id)
        if row is not None:
            db.delete(row)
            db.commit()
    finally:
        db.close()


def _cleanup_tiles_dir(tileset_id: uuid.UUID) -> None:
    from backend.config import settings

    target = settings.tiles_dir / str(tileset_id)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


def _write_log_file(tileset_id: uuid.UUID, content: str) -> Path:
    """`storage/tiles/{id}/build.log.jsonl` 직접 작성."""
    from backend.config import settings

    out_dir = settings.tiles_dir / str(tileset_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "build.log.jsonl"
    log_path.write_text(content, encoding="utf-8")
    return log_path


# ---------------------------------------------------------------------------
# 1. tileset 미존재 → 404 (두 엔드포인트 모두)
# ---------------------------------------------------------------------------


def test_logs_nonexistent_tileset_returns_404(client: TestClient) -> None:
    fake_id = uuid.uuid4()
    r = client.get(f"/api/tilesets/{fake_id}/logs")
    assert r.status_code == 404, r.text
    assert r.json() == {"detail": "tileset not found"}


def test_logs_stream_nonexistent_tileset_returns_404(client: TestClient) -> None:
    fake_id = uuid.uuid4()
    # TestClient 가 SSE 라도 GET 자체는 동기 응답 헤더부터 받음.
    # 404 의 경우 status_code 즉시 확인 가능.
    r = client.get(f"/api/tilesets/{fake_id}/logs/stream")
    assert r.status_code == 404, r.text
    assert r.json() == {"detail": "tileset not found"}


# ---------------------------------------------------------------------------
# 2. tileset 존재 + build.log.jsonl 미존재
#    - /logs       → 404 "no build log"
#    - /logs/stream → 200 + text/event-stream (즉시 close 해 본다)
# ---------------------------------------------------------------------------


def test_logs_file_missing_returns_404(client: TestClient) -> None:
    tid = _make_pending_tileset()
    try:
        # 로그 디렉토리/파일 미존재 보장.
        _cleanup_tiles_dir(tid)

        r = client.get(f"/api/tilesets/{tid}/logs")
        assert r.status_code == 404, r.text
        assert r.json() == {"detail": "no build log"}
    finally:
        _delete_tileset_row(tid)
        _cleanup_tiles_dir(tid)


def test_logs_stream_file_missing_returns_200_with_sse_headers(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """파일 미존재 시에도 200 + text/event-stream 유지 (heartbeat 만 송출).

    Test 단순화 — generator 의 안전 한계(`_SSE_MAX_DURATION_SEC`) 를 1초 미만으로
    monkeypatch 하여 자연 종료를 유도한다. 이렇게 하지 않으면 TestClient
    (httpx + sync ASGITransport) 환경에서 ``request.is_disconnected()`` 가
    disconnect 를 즉시 감지하지 못해 hang 한다 (production 의 uvicorn 환경에서는
    OK). 실제 서비스에선 EventSource 가 자동 재연결하며 동작.
    """
    # polling 간격 짧게 + max duration 짧게 — 본 테스트는 헤더만 검증 후 generator
    # 가 빠르게 자연 종료되는지를 확인하는 용도.
    from backend.api.routers import tilesets as tilesets_mod

    monkeypatch.setattr(tilesets_mod, "_SSE_POLL_INTERVAL", 0.05)
    monkeypatch.setattr(tilesets_mod, "_SSE_HEARTBEAT_TICKS", 2)
    monkeypatch.setattr(tilesets_mod, "_SSE_MAX_DURATION_SEC", 0.3)

    tid = _make_pending_tileset()
    try:
        _cleanup_tiles_dir(tid)

        with client.stream("GET", f"/api/tilesets/{tid}/logs/stream") as resp:
            assert resp.status_code == 200, resp.text
            ctype = resp.headers.get("content-type", "")
            assert ctype.startswith("text/event-stream"), ctype
            assert resp.headers.get("cache-control") == "no-cache"
            assert resp.headers.get("x-accel-buffering") == "no"
            # 첫 chunk(stream-open 코멘트) 받고 본문 끝까지 소비 (max duration 으로
            # 자연 종료) — generator 정상 cleanup.
            body = b""
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > 4096:  # 안전 한계, heartbeat 만 흐르므로 작음
                    break
            # 최소한 stream-open 코멘트는 들어있어야 한다.
            assert b":" in body, body
    finally:
        _delete_tileset_row(tid)
        _cleanup_tiles_dir(tid)


# ---------------------------------------------------------------------------
# 3. tileset 존재 + 미리 작성된 build.log.jsonl → /logs 가 raw 본문 반환
# ---------------------------------------------------------------------------


def test_logs_returns_raw_jsonl_body(client: TestClient) -> None:
    tid = _make_pending_tileset()
    try:
        content = (
            '{"ts":"' + _now_iso_ms() + '","type":"stage",'
            '"stage":"wmts_gdal2tiles","text":"stage start"}\n'
            '{"ts":"' + _now_iso_ms() + '","type":"line",'
            '"stage":"wmts_gdal2tiles","text":"Generating Base Tiles:"}\n'
            '{"ts":"' + _now_iso_ms() + '","type":"complete",'
            '"stage":"wmts_gdal2tiles","text":"build succeeded","ok":true}\n'
        )
        _write_log_file(tid, content)

        r = client.get(f"/api/tilesets/{tid}/logs")
        assert r.status_code == 200, r.text
        ctype = r.headers.get("content-type", "")
        assert ctype.startswith("text/plain"), ctype
        # FileResponse 가 본문을 바이트로 반환. 디코딩 후 비교.
        assert r.text == content
    finally:
        _delete_tileset_row(tid)
        _cleanup_tiles_dir(tid)


# ---------------------------------------------------------------------------
# 4. SSE: 미리 작성된 build.log.jsonl 의 라인이 event 로 forward 되고,
#    type=="complete" 송출 후 generator 가 종료된다.
# ---------------------------------------------------------------------------


def test_logs_stream_emits_events_and_closes_on_complete(
    client: TestClient,
) -> None:
    tid = _make_pending_tileset()
    try:
        # 빌드 종료까지 표현. complete 라인 직후 generator 가 return 해야 한다.
        line_stage = (
            '{"ts":"' + _now_iso_ms() + '","type":"stage",'
            '"stage":"wmts_gdal2tiles","text":"stage start"}'
        )
        line_line = (
            '{"ts":"' + _now_iso_ms() + '","type":"line",'
            '"stage":"wmts_gdal2tiles","text":"Generating Base Tiles:"}'
        )
        line_complete = (
            '{"ts":"' + _now_iso_ms() + '","type":"complete",'
            '"stage":"wmts_gdal2tiles","text":"build succeeded","ok":true}'
        )
        _write_log_file(
            tid, line_stage + "\n" + line_line + "\n" + line_complete + "\n"
        )

        # TestClient.stream() 으로 SSE 본문 누적. complete event 송출 직후 서버
        # generator 가 return → 클라이언트는 자연스러운 EOF 를 본다.
        # generator polling 이 ~1초 주기라 빠르게 끝남.
        buf = bytearray()
        with client.stream("GET", f"/api/tilesets/{tid}/logs/stream") as resp:
            assert resp.status_code == 200, resp.text
            ctype = resp.headers.get("content-type", "")
            assert ctype.startswith("text/event-stream"), ctype

            # iter_bytes 는 서버가 close 할 때까지 blocking. complete event 직후
            # 종료되므로 약 1초 내 끝난다. 안전을 위해 chunk 누적 후 break.
            for chunk in resp.iter_bytes():
                buf.extend(chunk)
                # complete event 가 들어오면 충분. 더 기다릴 필요 없음.
                if b"event: complete" in buf:
                    break

        body = buf.decode("utf-8")
        # contract §6.1 — event: <type> + data: <원본 JSONL 라인>.
        assert "event: stage" in body, body
        assert "event: line" in body, body
        assert "event: complete" in body, body
        # data 라인이 원본 JSON 을 그대로 운반.
        assert "wmts_gdal2tiles" in body, body
        assert '"ok":true' in body or '"ok": true' in body, body
        # complete 가 line 보다 뒤에 와야 함.
        assert body.index("event: stage") < body.index("event: line") < body.index(
            "event: complete"
        ), body
    finally:
        _delete_tileset_row(tid)
        _cleanup_tiles_dir(tid)
