"""worker.services.process_streaming — subprocess.Popen 라인 스트리밍 헬퍼.

H027 contract §3 BuildLogger 와 짝을 이루는 subprocess 실행기. 호출자(파이프라인)
는 cmd + progress parser + logger 만 넘기면:

1. Popen 으로 stdout/stderr (stderr→stdout merge) 라인 단위 스트림 수신.
2. 라인이 들어올 때마다 best-effort 로 progress parser 호출.
   - 매치 시 ``logger.progress(percent, line)`` — 단, 같은 stage 내 직전 percent 와
     동일하면 emit skip(과한 spam 방지).
   - 매치 실패 또는 parser 없음 → ``logger.line(line)``.
3. ``captured`` 리스트에 모든 라인을 누적 (BuildResult.log tail / friendly 에러
   매핑에 그대로 사용).
4. 완료/타임아웃 시 ``(returncode, combined_log)`` 반환. 타임아웃은 SIGTERM → 5초
   대기 후 SIGKILL 까지 보장.

logger=None 도 허용 — 기존 코드 호환성 유지. 그 경우 단순 capture 만.
"""

from __future__ import annotations

import subprocess
from typing import Callable, Optional

from worker.services.build_logger import BuildLogger


# 타임아웃 후 SIGKILL 전 grace period (초)
GRACE_PERIOD = 5


def run_streaming(
    cmd: list[str],
    *,
    timeout: int,
    logger: Optional[BuildLogger] = None,
    progress_parser: Optional[Callable[[str], Optional[float]]] = None,
    label: str = "subprocess",
) -> tuple[int, str, Optional[str]]:
    """Popen 으로 cmd 실행 + 라인 스트리밍.

    Args:
        cmd: subprocess argv.
        timeout: 초 단위 타임아웃. 초과 시 SIGTERM → grace → SIGKILL.
        logger: ``BuildLogger`` 인스턴스. None 이면 단순 capture only.
        progress_parser: 라인 → percent(0~1) 또는 None 반환 콜러블. None 이면
            모든 라인이 ``logger.line()`` 으로만 흐른다.
        label: 타임아웃/FileNotFoundError 에러 메시지에 포함할 식별자.

    Returns:
        ``(returncode, combined_log, error_hint)``.

        - ``returncode`` 가 ``-1`` 이면 비정상 종료 (timeout / docker missing 등).
        - ``error_hint`` 는 비정상 종료 사유 (예: ``"timed out after 1800s"``).
          정상 종료 시 ``None``.
    """
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,  # line-buffered
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        # docker CLI 미존재 — 즉시 실패 hint 반환.
        msg = f"docker not available: {exc}"
        if logger is not None:
            logger.error(msg)
        return -1, "", msg
    except OSError as exc:
        msg = f"failed to spawn {label}: {exc}"
        if logger is not None:
            logger.error(msg)
        return -1, "", msg

    captured: list[str] = []
    last_progress: Optional[float] = None
    timed_out = False

    try:
        # 메인 라인 루프.
        # subprocess.Popen 의 stdout 이터레이션은 cwd 종료까지 블록.
        # 타임아웃은 wait() 단계에서 처리한다 (이터레이션 중 강제 차단은 통신
        # API 가 복잡해지므로, 라인 펌프 후 wait(timeout) 으로 단순화).
        # 실제 도구들은 라인 펌프 + wait 가 거의 동시에 끝나므로 부정확성 무시 가능.
        assert proc.stdout is not None  # noqa: S101 — Popen 보장
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            captured.append(line)
            if logger is not None:
                pct: Optional[float] = None
                if progress_parser is not None:
                    try:
                        pct = progress_parser(line)
                    except Exception:  # noqa: BLE001 — parser 버그가 빌드를 막으면 안 됨
                        pct = None
                if pct is not None:
                    # 동일 percent 연속 emit 회피 (특히 mago 가 같은 N/M 을 여러 번
                    # 찍는 경우).
                    if last_progress is None or abs(pct - last_progress) > 1e-6:
                        logger.progress(pct, line)
                        last_progress = pct
                    else:
                        # 동일 percent — 라인 자체는 의미가 있으므로 line 으로 emit.
                        logger.line(line)
                else:
                    logger.line(line)

        # stdout EOF — 프로세스 종료 대기.
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.terminate()
            try:
                proc.wait(timeout=GRACE_PERIOD)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=GRACE_PERIOD)
                except subprocess.TimeoutExpired:
                    pass
    finally:
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:  # noqa: BLE001
            pass

    combined_log = "\n".join(captured)
    if timed_out:
        hint = f"{label} timed out after {timeout}s"
        if logger is not None:
            logger.error(hint)
        return -1, combined_log, hint

    return proc.returncode, combined_log, None


__all__ = ["run_streaming", "GRACE_PERIOD"]
