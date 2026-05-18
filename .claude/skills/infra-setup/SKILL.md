---
name: infra-setup
description: Cesium 타일 빌드 서비스의 인프라 구성. 로컬 PostgreSQL+PostGIS 사용 정책(Docker 아님), conda 환경(k_tile_builder), alembic 마이그레이션, 외부 빌드 도구(gdal2tiles/cesium-terrain-builder/mago-3d-tiler/pg2b3dm)의 Docker 일회성 호출, 정적 파일 호스팅, 시동/종료 절차를 다룰 때 반드시 사용. environment.yml, alembic, 시동 스크립트, .env, Nginx 설정을 만들거나 수정할 때 트리거된다.
---

# Infra Setup

Cesium 타일 빌드 서비스의 인프라 자산과 시동 절차를 정의한다.

## 0. 컴포넌트 실행 정책 (Single Source of Truth)

| 컴포넌트 | 실행 방식 | 비고 |
|---|---|---|
| **PostgreSQL + PostGIS** | **로컬 호스트 설치** (Docker 아님) | 사용자가 미리 설치/시동, 이 프로젝트는 단순 클라이언트 |
| **FastAPI API** | 호스트 conda 환경 `k_tile_builder` | uvicorn 직접 실행 |
| **Worker** | API 프로세스 내부 `BackgroundTasks` | 별도 프로세스 없음 (Phase 초기) |
| **외부 빌드 도구** (gdal2tiles, ctb, mago-3d-tiler, pg2b3dm) | `docker run --rm` **일회성** | 빌드 요청 시마다 컨테이너 띄움 → 종료 시 자동 제거 |
| **React Frontend** | 시스템 nodejs + Vite dev 서버 | `npm run dev` |

> **docker-compose.yml은 생성하지 않는다.** DB가 로컬 설치고 외부 도구는 transient라 compose가 관리할 영구 컨테이너가 없다.

## 1. 사전 준비 (한 번만)

사용자가 직접 수행하는 단계. infra-engineer는 이 절차를 README/runbook으로 정리만 한다.

### 1-1. PostgreSQL + PostGIS 설치 (로컬)

**macOS:**
```bash
brew install postgresql@16
brew install postgis
brew services start postgresql@16
```

**Ubuntu/Debian:**
```bash
sudo apt install postgresql-16 postgresql-16-postgis-3
sudo systemctl enable --now postgresql
```

### 1-2. DB / 유저 생성

```bash
# 슈퍼유저로 진입
psql postgres

CREATE USER k_tile_user WITH PASSWORD 'your_password';
CREATE DATABASE k_tile OWNER k_tile_user;
\c k_tile
CREATE EXTENSION postgis;
CREATE EXTENSION IF NOT EXISTS postgis_sfcgal;   -- pg2b3dm용 ST_Extrude
GRANT ALL PRIVILEGES ON DATABASE k_tile TO k_tile_user;
```

이 값은 `postgres-ktile` MCP 서버 설정과 정확히 일치해야 한다. 변경 시 양쪽 동시 수정.

### 1-3. conda 환경 생성

```bash
conda env create -f environment.yml
conda activate k_tile_builder
```

`environment.yml`:
```yaml
name: k_tile_builder
channels:
  - conda-forge
dependencies:
  - python=3.11
  - pip
  - gdal>=3.8       # 좌표계 변환, 메타데이터 추출
  - pyproj
  - pip:
    - fastapi
    - uvicorn[standard]
    - sqlalchemy
    - geoalchemy2
    - psycopg2-binary
    - alembic
    - pydantic
    - python-multipart
    - aiofiles
    - httpx
    - pytest
```

### 1-4. Node 의존성 설치

```bash
cd frontend
npm install        # 시스템 nodejs 사용. node 별도 설치 안 함
```

`node -v` 확인 후 18+ 권장. Cesium은 16+에서도 동작하나 Vite 5+가 18+ 요구.

### 1-5. Docker daemon 동작 확인

외부 빌드 도구가 컨테이너로 실행되므로 Docker Desktop / Docker Engine 동작 필수:

```bash
docker version
docker pull osgeo/gdal:ubuntu-small-3.8.0
docker pull tumgis/ctb-quantized-mesh
docker pull gaia3d/mago-3d-tiler:latest
docker pull geodan/pg2b3dm:latest
```

**macOS Apple Silicon 주의**: 일부 이미지는 amd64 전용. worker가 호출 시 `--platform linux/amd64` 자동 지정.

## 2. 일상 시동 (개발)

세 개 터미널에서 각각 실행:

```bash
# Terminal 1 — DB 동작 확인만 (이미 systemd/launchd가 띄워둠)
pg_isready -h localhost -p 5432 -U k_tile_user

# Terminal 2 — API + Worker (BackgroundTasks)
conda activate k_tile_builder
cd backend && uvicorn main:app --reload --host 0.0.0.0 --port 8000

# Terminal 3 — Frontend
cd frontend && npm run dev      # 기본 5173 (Vite) 또는 3000
```

DB는 이미 systemd/launchd가 부팅 시 자동 시동하므로 매번 명령 불필요. 멈춰 있다면:
- macOS: `brew services start postgresql@16`
- Linux: `sudo systemctl start postgresql`

## 3. 일상 종료

- API: `Ctrl+C` (uvicorn)
- Frontend: `Ctrl+C` (vite)
- DB: 평소엔 끄지 않음. 종료하려면 `brew services stop postgresql@16` / `sudo systemctl stop postgresql`
- 외부 도구 컨테이너: `--rm`이라 빌드 종료 시 자동 제거. 단, 중단된 빌드의 잔존 컨테이너는 `docker ps -a | grep -E "gdal|ctb|mago|pg2b3dm"` 후 수동 정리.

## 4. 외부 도구 Docker 호출 패턴 (참고)

worker가 subprocess로 호출. 직접 시동하지 않음 — 빌드 요청 시마다 transient.

```bash
# WMTS: gdal2tiles
docker run --rm \
  -v ${SOURCE_DIR}:/data/src:ro \
  -v ${OUTPUT_DIR}:/data/out \
  osgeo/gdal:ubuntu-small-3.8.0 \
  gdal2tiles.py -z 8-18 -p mercator /data/src/input.tif /data/out

# Terrain: cesium-terrain-builder
docker run --rm \
  -v ${SOURCE_DIR}:/data/src:ro \
  -v ${OUTPUT_DIR}:/data/out \
  tumgis/ctb-quantized-mesh \
  ctb-tile -f Mesh -C -N -o /data/out /data/src/dem.tif

# 3D Tiles mago
docker run --rm \
  -v ${SOURCE_DIR}:/data/src:ro \
  -v ${OUTPUT_DIR}:/data/out \
  gaia3d/mago-3d-tiler:latest \
  -input /data/src -output /data/out -inputType shp -crs 5186

# 3D Tiles pg2b3dm (호스트 로컬 PostgreSQL 접근)
# macOS/Linux 공통: host.docker.internal + --add-host (--network host는 macOS에서 미동작이라 사용 금지)
docker run --rm \
  --add-host=host.docker.internal:host-gateway \
  -e PGPASSWORD=your_password \
  -v ${OUTPUT_DIR}:/data/out \
  geodan/pg2b3dm \
  -h host.docker.internal -U k_tile_user -d k_tile \
  -c geom -t buildings_3d -o /data/out
```

`--network host`를 macOS에서 쓰면 호스트 포트 매핑이 동작하지 않으므로 **`host.docker.internal` + `--add-host=...:host-gateway`** 조합을 표준으로 한다. Linux도 동일 옵션이 동작.

worker-engineer에게는 이 패턴을 `_workspace/infra_tool_invocations.md`로 전달.

## 5. Alembic 초기 설정

```bash
conda activate k_tile_builder
cd backend
alembic init alembic
```

`backend/alembic/env.py`:
```python
from backend.db.models import Base
from geoalchemy2 import alembic_helpers   # PostGIS 타입 인식
target_metadata = Base.metadata
```

`alembic.ini`의 `sqlalchemy.url`은 비우고 `env.py`에서 환경변수로:
```python
import os
config.set_main_option("sqlalchemy.url",
    os.getenv("DATABASE_URL",
        "postgresql://k_tile_user:your_password@localhost:5432/k_tile"))
```

첫 마이그레이션:
```bash
alembic revision --autogenerate -m "initial schema"
alembic upgrade head
```

PostGIS 확장은 이미 1-2에서 enable했으므로 마이그레이션에서 다시 만들지 않는다.

## 6. 정적 파일 서빙

**개발/MVP**: FastAPI `StaticFiles`로 충분.

```python
from fastapi.staticfiles import StaticFiles
app.mount("/tiles", StaticFiles(directory="storage/tiles"), name="tiles")
```

**CORS** (Cesium 필수):
```python
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
    allow_methods=["GET"],
    allow_headers=["*"],
)
```

**Production**: Nginx로 분리. 같은 도메인이면 CORS 불필요.

## 7. 저장소 디렉토리

```
storage/
├── sources/    # 원천 파일
└── tiles/      # 빌드 산출물
```

`.gitignore`:
```
storage/
__pycache__/
.env
node_modules/
frontend/dist/
```

업로드 크기 제한: FastAPI에서 5GB (PRD 명시).

## 8. macOS Darwin 주의사항

- 일부 Docker 이미지는 amd64 전용 (mago 등) → `--platform linux/amd64` 강제 (worker_runner에 기본 적용).
- 외부 도구가 호스트 PostgreSQL 접근 시 `host.docker.internal` 사용 (위 4번 참조).
- bind mount 성능: macOS는 native filesystem이 더 빠르므로 외부 도구 호출 시 `storage/`를 그대로 mount. named volume은 부적합 (worker가 결과를 호스트에서 직접 읽어야 함).

## 9. 헬스체크

```bash
# DB
PGPASSWORD=your_password psql -h localhost -U k_tile_user -d k_tile -c "SELECT postgis_version();"

# API
curl -f http://localhost:8000/health

# Frontend
curl -f http://localhost:5173/         # Vite 기본

# Docker daemon
docker info | grep "Server Version"
```

스크립트로 묶으려면 `scripts/health.sh`로 저장 권장.

## 10. DB 접속 정보 (단일 진실)

| 항목 | 값 |
|---|---|
| host (호스트) | `localhost` |
| host (Docker 컨테이너 내부) | `host.docker.internal` (macOS/Windows), `host.docker.internal` + `--add-host=...:host-gateway` (Linux) |
| port | 5432 |
| user | `k_tile_user` |
| password | `your_password` (개발 placeholder — production은 `.env`로 분리) |
| database | `k_tile` |
| 접속 URI | `postgresql://k_tile_user:your_password@localhost:5432/k_tile` |

이 값은 다음과 정확히 일치해야 한다:
- `postgres-ktile` MCP 서버 설정 (`~/.claude.json`)
- `environment.yml` 의존성에서 사용하는 코드 디폴트
- `tile-pipeline-builder/references/3dtiles-pg2b3dm.md`의 docker run 명령

변경 시 위 4개를 모두 수정. infra-engineer가 변경 후 다른 에이전트에게 SendMessage.

## 11. 변경 시 통지

- DB 모델 변경 → backend-engineer의 모델 변경 후 alembic revision 생성 → 완료 후 backend-engineer에게 SendMessage
- 새 외부 도구 추가 → Docker 이미지 검증 후 worker-engineer에게 호출 명령어 전달
- DB credential 변경 → MCP 설정 + 본 문서 + 3dtiles-pg2b3dm reference 동시 수정
