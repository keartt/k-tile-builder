# syntax=docker/dockerfile:1.6
#
# backend (FastAPI + worker) 컨테이너.
# - conda env (environment.yml) 그대로 사용 — GDAL Python 바인딩 동일 버전 보장.
# - 외부 빌드 도구(ctb-tile / mago / pg2b3dm / ogr2ogr)는 호스트 docker.sock 을
#   통한 sibling container 로 실행 → docker.io CLI 설치 필요.
# - storage / logs 는 호스트 bind mount 로 마운트 (compose 파일에서 지정).

FROM condaforge/miniforge3:24.7.1-2

# docker CLI (sibling container 호출용) + 필수 도구.
RUN apt-get update \
    && apt-get install -y --no-install-recommends docker.io ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# conda env 생성. 빌드 캐시 효율을 위해 dependency 정의만 먼저 복사.
COPY environment.yml ./
RUN mamba env create -f environment.yml -p /opt/conda/envs/k_tile_builder \
    && mamba clean -afy

# 앱 코드. backend/worker 만 컨테이너에 들어간다.
COPY backend ./backend
COPY worker ./worker

# conda env 의 python/uvicorn/alembic 을 PATH 우선으로.
# conda activate 를 거치지 않으므로 activate.d 가 넣던 PROJ/GDAL 데이터 경로를 직접 지정.
# 없으면 osgeo.osr 가 proj.db 를 못 열어 좌표계 감지·bbox 재투영이 조용히 실패한다.
ENV PATH="/opt/conda/envs/k_tile_builder/bin:${PATH}" \
    PROJ_DATA=/opt/conda/envs/k_tile_builder/share/proj \
    GDAL_DATA=/opt/conda/envs/k_tile_builder/share/gdal \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STORAGE_ROOT=/app/storage \
    LOG_ROOT=/app/logs

EXPOSE 8000

ENTRYPOINT ["/usr/bin/tini", "--", "/app/backend/docker-entrypoint.sh"]
