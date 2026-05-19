"""worker.services.build_logger.BuildLogger 단위 테스트.

H027 contract §2 JSONL schema / §3 BuildLogger 인터페이스 검증.

검증 항목:
- start / line / progress / complete 호출 → 라인 수 정확.
- 각 라인이 valid JSON 이며 필수 필드 (ts, type, stage, text) 포함.
- progress 의 percent / complete 의 ok 필드가 올바른 type.
- complete 호출 후 line/progress 는 silently drop.
- thread-safe: 2 스레드가 동시 100 줄씩 emit → 정확히 200 줄.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# 기본 동작
# ---------------------------------------------------------------------------


def _read_lines(log_path: Path) -> list[dict]:
    """JSONL 파일을 dict 리스트로 파싱. 각 라인이 valid JSON 이어야 함."""
    text = log_path.read_text(encoding="utf-8")
    return [json.loads(ln) for ln in text.splitlines() if ln.strip()]


def test_logger_writes_start_line_progress_complete(tmp_path: Path) -> None:
    """4종 이벤트 모두 emit 후 라인 수 / 필드 검증."""
    from worker.services.build_logger import BuildLogger

    log_path = tmp_path / "build.log.jsonl"
    logger = BuildLogger(log_path)
    logger.start("wmts_gdal2tiles")
    logger.line("starting gdal2tiles ...")
    logger.progress(0.5, "Generating Base Tiles: 50/100")
    logger.complete(ok=True, text="ok")

    entries = _read_lines(log_path)
    assert len(entries) == 4

    # 1) stage marker
    assert entries[0]["type"] == "stage"
    assert entries[0]["stage"] == "wmts_gdal2tiles"
    assert entries[0]["text"]

    # 2) line
    assert entries[1]["type"] == "line"
    assert entries[1]["stage"] == "wmts_gdal2tiles"
    assert entries[1]["text"] == "starting gdal2tiles ..."

    # 3) progress
    assert entries[2]["type"] == "progress"
    assert entries[2]["percent"] == pytest.approx(0.5)

    # 4) complete
    assert entries[3]["type"] == "complete"
    assert entries[3]["ok"] is True


def test_logger_required_keys_present_on_every_line(tmp_path: Path) -> None:
    """각 라인은 ts / type / stage / text 키를 모두 가진다 (contract §2)."""
    from worker.services.build_logger import BuildLogger

    log_path = tmp_path / "build.log.jsonl"
    logger = BuildLogger(log_path)
    logger.start("wmts_gdal2tiles")
    logger.line("a")
    logger.progress(0.25)
    logger.error("oops")
    logger.complete(ok=False)

    entries = _read_lines(log_path)
    assert len(entries) == 5
    for e in entries:
        for required in ("ts", "type", "stage", "text"):
            assert required in e, f"missing {required!r} in {e!r}"
        # ts 형식: "...Z"
        assert e["ts"].endswith("Z")
        assert e["type"] in {"stage", "line", "progress", "complete", "error"}


def test_logger_clamps_progress_to_unit_range(tmp_path: Path) -> None:
    """percent < 0 → 0, > 1 → 1 로 clamp."""
    from worker.services.build_logger import BuildLogger

    log_path = tmp_path / "build.log.jsonl"
    logger = BuildLogger(log_path)
    logger.start("mago_tiler")
    logger.progress(-0.5)
    logger.progress(2.0)
    logger.complete(ok=True)

    entries = _read_lines(log_path)
    progress_entries = [e for e in entries if e["type"] == "progress"]
    assert len(progress_entries) == 2
    assert progress_entries[0]["percent"] == 0.0
    assert progress_entries[1]["percent"] == 1.0


def test_logger_silently_ignores_calls_after_complete(tmp_path: Path) -> None:
    """complete 호출 후 line/progress 는 모두 무시 (closed=True)."""
    from worker.services.build_logger import BuildLogger

    log_path = tmp_path / "build.log.jsonl"
    logger = BuildLogger(log_path)
    logger.start("wmts_gdal2tiles")
    logger.line("before complete")
    logger.complete(ok=True)
    # 이후 호출은 모두 drop.
    logger.line("after complete should drop")
    logger.progress(0.9)
    logger.start("zombie_stage")
    logger.complete(ok=False)  # 두 번째 complete 도 무시

    entries = _read_lines(log_path)
    # stage + line + complete = 3 라인. 이후는 무시.
    assert len(entries) == 3
    assert entries[-1]["type"] == "complete"
    assert entries[-1]["ok"] is True
    # zombie stage 마커가 들어가면 안 됨.
    assert all(e["stage"] != "zombie_stage" for e in entries)
    assert logger.closed is True


def test_logger_truncates_on_init(tmp_path: Path) -> None:
    """같은 경로에 이전 로그가 있으면 truncate 후 새로 시작 (contract §1)."""
    from worker.services.build_logger import BuildLogger

    log_path = tmp_path / "build.log.jsonl"
    # 이전 빌드 잔재
    log_path.write_text(
        '{"ts":"2020-01-01T00:00:00.000Z","type":"line","stage":"old","text":"x"}\n',
        encoding="utf-8",
    )

    logger = BuildLogger(log_path)
    logger.start("wmts_gdal2tiles")
    logger.complete(ok=True)

    entries = _read_lines(log_path)
    assert len(entries) == 2
    assert all(e["stage"] == "wmts_gdal2tiles" for e in entries)


def test_logger_stage_change_updates_current_stage(tmp_path: Path) -> None:
    """start() 호출 후 모든 emit 은 새 stage 로 태깅된다."""
    from worker.services.build_logger import BuildLogger

    log_path = tmp_path / "build.log.jsonl"
    logger = BuildLogger(log_path)
    logger.start("pg2b3dm_shp_to_postgis")
    logger.line("loading shp")
    logger.start("pg2b3dm_extrude")
    logger.line("inserted=5")
    logger.start("pg2b3dm_tiler")
    logger.line("pg2b3dm 2.27")
    logger.complete(ok=True)

    entries = _read_lines(log_path)
    # stage 식별자별 라인 그룹화.
    stages_of_lines = [e["stage"] for e in entries if e["type"] == "line"]
    assert stages_of_lines == [
        "pg2b3dm_shp_to_postgis",
        "pg2b3dm_extrude",
        "pg2b3dm_tiler",
    ]


# ---------------------------------------------------------------------------
# Thread safety
# ---------------------------------------------------------------------------


def test_logger_is_thread_safe_under_concurrent_emit(tmp_path: Path) -> None:
    """2 스레드 × 100 line emit → 정확히 200 줄. 각 줄은 valid JSON."""
    from worker.services.build_logger import BuildLogger

    log_path = tmp_path / "build.log.jsonl"
    logger = BuildLogger(log_path)
    logger.start("mago_tiler")

    def worker(tag: str) -> None:
        for i in range(100):
            logger.line(f"[{tag}] {i}")

    t1 = threading.Thread(target=worker, args=("A",))
    t2 = threading.Thread(target=worker, args=("B",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    logger.complete(ok=True)

    # 파일 라인 수: stage(1) + 200 + complete(1) = 202.
    raw_lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) == 202, (
        f"expected 202 lines, got {len(raw_lines)}: "
        f"first={raw_lines[0]!r} last={raw_lines[-1]!r}"
    )
    # 각 줄이 valid JSON 이어야 함 (write 가 interleave 되어 JSON 이 깨지면 안 됨).
    for ln in raw_lines:
        json.loads(ln)

    entries = _read_lines(log_path)
    line_entries = [e for e in entries if e["type"] == "line"]
    assert len(line_entries) == 200


# ---------------------------------------------------------------------------
# 컨텍스트 매니저
# ---------------------------------------------------------------------------


def test_logger_context_manager_closes_on_exit(tmp_path: Path) -> None:
    """with 블록 종료 시 closed=True 가 되어 더 이상 emit 안 됨."""
    from worker.services.build_logger import BuildLogger

    log_path = tmp_path / "build.log.jsonl"
    with BuildLogger(log_path) as logger:
        logger.start("wmts_gdal2tiles")
        logger.line("inside")
    # exit 이후 emit 시도 — drop.
    logger.line("after exit")

    entries = _read_lines(log_path)
    # stage + line 만. complete 는 명시 호출 안 했음.
    assert len(entries) == 2
    assert logger.closed is True
