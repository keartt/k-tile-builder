"""worker.services.build_logger — 빌드 로그 라이브 스트림 JSONL writer.

H027 contract (`_workspace/h027_build_log_stream_contract.md`) §1~5 단일 진실.

각 빌드는 ``storage/tiles/{tileset_id}/build.log.jsonl`` 한 개 파일에 append-only
로 라인을 추가한다. 파일은 ``BuildLogger`` 가 truncate 모드(``"w"``)로 새로 열고
종료 시 close 한다. 라인 단위 flush 를 위해 ``buffering=1`` (line-buffered) 로
연다.

스레드 안전:
- 파이프라인이 ``subprocess.Popen`` 으로 stdout/stderr 두 스레드를 동시 line 호출할
  수 있다(현재 구현은 stderr 를 stdout 으로 redirect 해 단일 스레드지만, 향후
  분리 가능성을 위해 lock 보호).
- 모든 emit 메서드는 ``threading.Lock`` 로 직렬화.

종료 후 추가 호출:
- ``complete()`` / ``error()`` 호출 후엔 ``closed`` 플래그가 True 가 되어 후속
  ``line()`` / ``progress()`` / ``stage()`` 호출은 silently drop 된다. 동시성 race
  (subprocess 가 미처 drain 되기 전에 finalize 가 호출되는 케이스) 보호용.

진행률 파싱은 별도 ``progress_parsers`` 모듈로 분리해 도구별로 정규식을 추가
하기 쉽게 한다.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import IO, Literal, Optional


LineType = Literal["line", "stage", "progress", "complete", "error"]


def _utc_iso_ms() -> str:
    """ISO8601 UTC, 밀리초 정밀도. 예: ``"2026-05-19T12:34:56.789Z"``."""
    now = datetime.now(timezone.utc)
    # isoformat() 은 ``+00:00`` 를 붙이므로 ``Z`` 로 정규화 + 마이크로초 → 밀리초
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


class BuildLogger:
    """JSONL append-only writer (line-buffered, thread-safe).

    Attributes:
        log_path: 출력 파일 경로 (``storage/tiles/{id}/build.log.jsonl``).
        current_stage: 마지막 ``start()`` 호출로 지정된 stage 식별자.
        closed: ``complete()`` / ``error()`` 가 호출되어 더 이상 emit 하지 않는 상태.
    """

    def __init__(self, log_path: Path | str) -> None:
        self.log_path = Path(log_path)
        self.current_stage: str = "build_init"
        self.closed: bool = False
        self._lock = threading.Lock()
        # 부모 디렉토리는 호출자(`worker.runner`)가 _ensure_clean_output_dir 으로
        # 보장한 뒤 BuildLogger 를 생성하는 게 contract. 안전망으로 mkdir.
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # truncate 모드 — 재빌드 시 이전 로그를 지우는 contract §1.
        # buffering=1 = line-buffered. 매 ``\n`` 마다 flush. EventSource tail 측이
        # backfill 시 partial line 문제를 만나지 않게 한다.
        self._fp: Optional[IO[str]] = open(
            self.log_path, "w", buffering=1, encoding="utf-8"
        )

    # ------------------------------------------------------------------
    # Public emit API
    # ------------------------------------------------------------------

    def start(self, stage: str, text: str = "stage start") -> None:
        """새 stage 진입. ``current_stage`` 갱신 + ``type="stage"`` 라인 emit."""
        if self.closed:
            return
        with self._lock:
            if self.closed:
                return
            self.current_stage = stage
            self._emit_locked(type_="stage", text=text)

    def line(self, text: str) -> None:
        """stdout/stderr 일반 라인. closed 면 silently drop."""
        if self.closed:
            return
        with self._lock:
            if self.closed:
                return
            self._emit_locked(type_="line", text=text)

    def progress(self, percent: float, text: str = "") -> None:
        """현재 stage 의 진행률 (0.0 ~ 1.0). 매치 실패한 경우 호출자는 line() 으로 fallback."""
        if self.closed:
            return
        # 범위 clamp — UI 안전.
        try:
            p = float(percent)
        except (TypeError, ValueError):
            return
        if p < 0.0:
            p = 0.0
        elif p > 1.0:
            p = 1.0
        with self._lock:
            if self.closed:
                return
            self._emit_locked(type_="progress", text=text, percent=p)

    def complete(self, ok: bool, text: str = "") -> None:
        """빌드 종료 마커. 호출 후 ``closed=True`` 가 되어 추가 emit 무시."""
        if self.closed:
            return
        with self._lock:
            if self.closed:
                return
            if not text:
                text = "build succeeded" if ok else "build failed"
            self._emit_locked(type_="complete", text=text, ok=bool(ok))
            self._close_locked()

    def error(self, text: str) -> None:
        """에러 라인. ``complete()`` 와 달리 파일을 닫지 않는다 — 호출자가 추가로
        ``complete(ok=False)`` 를 부르는 패턴 권장.
        """
        if self.closed:
            return
        with self._lock:
            if self.closed:
                return
            self._emit_locked(type_="error", text=text)

    # ------------------------------------------------------------------
    # Context manager — finally 블록 누락 보호
    # ------------------------------------------------------------------

    def __enter__(self) -> "BuildLogger":
        return self

    def __exit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> None:
        # 미닫힌 채로 escape — 안전하게 close 만 수행 (complete 마커는 미발행).
        # 호출자가 명시적으로 complete() 를 부르는 게 정상 경로.
        with self._lock:
            if not self.closed:
                self._close_locked()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _emit_locked(
        self,
        *,
        type_: LineType,
        text: str,
        percent: Optional[float] = None,
        ok: Optional[bool] = None,
    ) -> None:
        """lock 보유 상태에서만 호출. 한 라인 JSON 작성."""
        if self._fp is None:
            return
        # contract §2 키 순서 — 가독성 위주(필수는 아님).
        obj: dict = {
            "ts": _utc_iso_ms(),
            "type": type_,
            "stage": self.current_stage,
            "text": text or "",
        }
        if percent is not None:
            obj["percent"] = percent
        if ok is not None:
            obj["ok"] = ok
        try:
            self._fp.write(json.dumps(obj, ensure_ascii=False) + "\n")
            # buffering=1 이 ``\n`` 마다 flush 하지만 일부 플랫폼/OS 버퍼링 케이스
            # 대비 명시적 flush.
            self._fp.flush()
        except (OSError, ValueError):
            # 파일 핸들이 외부에서 닫혔거나 디스크 풀 — silently drop.
            # BuildResult 자체 흐름을 막지 않는다.
            pass

    def _close_locked(self) -> None:
        self.closed = True
        if self._fp is not None:
            try:
                self._fp.flush()
                self._fp.close()
            except OSError:
                pass
            self._fp = None


__all__ = ["BuildLogger"]
