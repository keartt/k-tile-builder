"""작업 큐 추상화 (BackgroundTasks → 추후 Celery 교체 시 이 모듈만 수정)."""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import BackgroundTasks
from geoalchemy2.shape import from_shape
from shapely.geometry import shape as shapely_shape

from ..config import settings
from ..db.models import BuildJob, Tileset
from ..db.session import SessionLocal


def enqueue_build(background_tasks: BackgroundTasks, tileset_id: UUID) -> None:
    """`run_build`를 BackgroundTasks에 등록. 인터페이스를 단일 호출로 고정."""
    background_tasks.add_task(run_build, tileset_id)


def run_build(tileset_id: UUID) -> None:
    """워커 실행 + DB 상태 갱신.

    BackgroundTasks는 request scope DB 세션을 공유하지 않으므로 새 세션을 연다.
    예외는 status='failed' + error_message로 기록하고 swallow.
    """
    db = SessionLocal()
    job: BuildJob | None = None
    try:
        tileset = db.get(Tileset, tileset_id)
        if tileset is None:
            return

        output_dir = (settings.tiles_dir / str(tileset_id)).resolve()
        # 재빌드 대비: 기존 산출물 제거 후 새로 생성 (infra_storage_layout §3)
        if output_dir.exists():
            shutil.rmtree(output_dir, ignore_errors=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        tileset.status = "building"
        tileset.output_path = str(output_dir)
        tileset.error_message = None
        tileset.updated_at = datetime.now(timezone.utc)

        job = BuildJob(
            id=uuid4(),
            tileset_id=tileset_id,
            status="building",
        )
        db.add(job)
        db.commit()
        db.refresh(tileset)

        # circular import 회피 — 함수 내부 import
        from worker.runner import build_tile  # type: ignore[import-not-found]

        result = build_tile(
            tileset_id=tileset_id,
            tile_type=tileset.tile_type,
            source_file_path=tileset.source_file_path or "",
            output_path=str(output_dir),
            source_crs=tileset.source_crs or "",
            output_crs=tileset.output_crs or settings.default_output_crs,
            # Phase 4 보강 — 업로드 시 받은 build_params 를 worker 에 패스스루.
            # 3dtiles_mago 의 height_column/height_scale/height_default/altitude_column
            # 이 여기 흐른다. 다른 tile_type 은 worker 단에서 무시.
            params=tileset.build_params,
        )

        _apply_result(db, tileset, job, result)

    except Exception as exc:  # worker import 실패/실행 실패 모두 포착
        db.rollback()
        try:
            tileset = db.get(Tileset, tileset_id)
            if tileset is not None:
                tileset.status = "failed"
                tileset.error_message = str(exc)
                tileset.updated_at = datetime.now(timezone.utc)
            if job is not None:
                job_in_db = db.get(BuildJob, job.id)
                if job_in_db is not None:
                    job_in_db.status = "failed"
                    job_in_db.finished_at = datetime.now(timezone.utc)
                    job_in_db.log = str(exc)
            db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()


def _apply_result(db, tileset: Tileset, job: BuildJob, result) -> None:
    """`BuildResult` (dict 또는 객체) → tileset/job 컬럼 갱신."""
    get = _result_getter(result)

    status = get("status") or "failed"
    bbox = get("bbox")
    zoom_min = get("zoom_min")
    zoom_max = get("zoom_max")
    log = get("log") or ""
    error_message = get("error_message")

    tileset.status = status
    tileset.zoom_min = zoom_min
    tileset.zoom_max = zoom_max
    tileset.error_message = error_message
    tileset.updated_at = datetime.now(timezone.utc)

    if bbox is not None:
        try:
            geom = shapely_shape(bbox)
            tileset.bbox = from_shape(geom, srid=4326)
        except Exception:
            pass

    job.status = status
    job.finished_at = datetime.now(timezone.utc)
    job.log = log

    db.commit()


def _result_getter(result):
    """dict / dataclass / pydantic / 일반 객체 공통 접근."""
    if isinstance(result, dict):
        return lambda key: result.get(key)
    return lambda key: getattr(result, key, None)
