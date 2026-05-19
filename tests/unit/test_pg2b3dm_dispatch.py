"""worker.runner / worker.pg2b3dm dispatch 및 입력 검증 단위 테스트.

Docker / PostgreSQL 없이 동작 — pg2b3dm 진입 전 검증 분기만 검증한다.
실제 빌드는 `tests/integration/test_pg2b3dm_pipeline.py` 에서 graceful skip 패턴.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest


# ---------------------------------------------------------------------------
# runner 분기 — 3dtiles_pg2b3dm 이 build_pg2b3dm 으로 위임되는지
# ---------------------------------------------------------------------------


def test_runner_dispatches_to_build_pg2b3dm(monkeypatch, tmp_path: Path) -> None:
    """runner.build_tile(tile_type='3dtiles_pg2b3dm', ...) 가 worker.pg2b3dm.build_pg2b3dm 을 호출한다."""
    from worker import runner

    captured: dict = {}

    def fake_build_pg2b3dm(tileset_id, src, out, source_crs, params, **kwargs):
        # H027 이후 runner 가 logger=BuildLogger 를 키워드로 전달 — **kwargs 로 흡수.
        captured["tileset_id"] = tileset_id
        captured["src"] = Path(src)
        captured["out"] = Path(out)
        captured["source_crs"] = source_crs
        captured["params"] = params
        captured["logger"] = kwargs.get("logger")
        return runner.BuildResult(
            status="done",
            bbox=None,
            zoom_min=None,
            zoom_max=None,
            log="ok",
            error_message=None,
        )

    # `from worker.pg2b3dm import build_pg2b3dm` 패턴이므로 모듈 어트리뷰트로 패치.
    import worker.pg2b3dm as pg2b3dm_module

    monkeypatch.setattr(pg2b3dm_module, "build_pg2b3dm", fake_build_pg2b3dm)

    src = tmp_path / "buildings.geojson"
    src.write_text(json.dumps({"type": "FeatureCollection", "features": []}))
    out = tmp_path / "out"

    ts_id = uuid4()
    result = runner.build_tile(
        tileset_id=ts_id,
        tile_type="3dtiles_pg2b3dm",
        source_file_path=src,
        output_path=out,
        source_crs="EPSG:5186",
        params={"height_column": "HEIGHT"},
    )

    assert result.status == "done"
    assert captured["tileset_id"] == ts_id
    assert captured["source_crs"] == "EPSG:5186"
    assert captured["params"] == {"height_column": "HEIGHT"}


# ---------------------------------------------------------------------------
# build_pg2b3dm 입력 검증 — 빠른 fail (Docker/DB 진입 전)
# ---------------------------------------------------------------------------


def test_build_pg2b3dm_missing_height_column_returns_friendly_error(
    tmp_path: Path,
) -> None:
    """height_column 미지정 → 친화적 에러 반환."""
    from worker.pg2b3dm import build_pg2b3dm

    src = tmp_path / "buildings.geojson"
    src.write_text(json.dumps({"type": "FeatureCollection", "features": []}))
    out = tmp_path / "out"
    out.mkdir()

    result = build_pg2b3dm(
        tileset_id=uuid4(),
        source_file_path=src,
        output_path=out,
        source_crs="EPSG:5186",
        params={},
    )

    assert result.status == "failed"
    assert "height_column required" in (result.error_message or "")


def test_build_pg2b3dm_missing_source_crs_returns_friendly_error(
    tmp_path: Path,
) -> None:
    """source_crs 미지정 → 친화적 에러 반환."""
    from worker.pg2b3dm import build_pg2b3dm

    src = tmp_path / "buildings.geojson"
    src.write_text(json.dumps({"type": "FeatureCollection", "features": []}))
    out = tmp_path / "out"
    out.mkdir()

    result = build_pg2b3dm(
        tileset_id=uuid4(),
        source_file_path=src,
        output_path=out,
        source_crs=None,
        params={"height_column": "HEIGHT"},
    )

    assert result.status == "failed"
    assert "source_crs required" in (result.error_message or "")


def test_build_pg2b3dm_unsupported_extension_returns_friendly_error(
    tmp_path: Path,
) -> None:
    """``.tif`` 같은 비-벡터 입력 → 친화적 에러."""
    from worker.pg2b3dm import build_pg2b3dm

    src = tmp_path / "raster.tif"
    src.write_bytes(b"\x49\x49\x2a\x00")
    out = tmp_path / "out"
    out.mkdir()

    result = build_pg2b3dm(
        tileset_id=uuid4(),
        source_file_path=src,
        output_path=out,
        source_crs="EPSG:5186",
        params={"height_column": "HEIGHT"},
    )

    assert result.status == "failed"
    assert "unsupported pg2b3dm input extension" in (result.error_message or "")
    assert ".tif" in (result.error_message or "")


def test_build_pg2b3dm_source_not_found_returns_friendly_error(
    tmp_path: Path,
) -> None:
    """존재하지 않는 source_file_path → 친화적 에러."""
    from worker.pg2b3dm import build_pg2b3dm

    src = tmp_path / "missing.shp"  # 일부러 생성하지 않음
    out = tmp_path / "out"
    out.mkdir()

    result = build_pg2b3dm(
        tileset_id=uuid4(),
        source_file_path=src,
        output_path=out,
        source_crs="EPSG:5186",
        params={"height_column": "HEIGHT"},
    )

    assert result.status == "failed"
    assert "source file not found" in (result.error_message or "")


# ---------------------------------------------------------------------------
# runner catch-all — 예외도 BuildResult 로 반환되는지
# ---------------------------------------------------------------------------


def test_runner_catches_exceptions_from_build_pg2b3dm(monkeypatch, tmp_path: Path) -> None:
    """build_pg2b3dm 내부 예외도 runner 가 잡아 BuildResult(failed) 로 변환."""
    from worker import runner

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic explosion")

    import worker.pg2b3dm as pg2b3dm_module

    monkeypatch.setattr(pg2b3dm_module, "build_pg2b3dm", boom)

    src = tmp_path / "x.geojson"
    src.write_text("{}")
    out = tmp_path / "out"

    result = runner.build_tile(
        tileset_id=uuid4(),
        tile_type="3dtiles_pg2b3dm",
        source_file_path=src,
        output_path=out,
        source_crs="EPSG:5186",
        params={"height_column": "HEIGHT"},
    )

    assert result.status == "failed"
    assert "synthetic explosion" in (result.error_message or "")
