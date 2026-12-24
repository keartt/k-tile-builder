# k_tile_builder

원천 공간정보 데이터를 업로드하면 **Cesium 호환 타일(Terrain / 3D Tiles)** 을 자동 생성하고, 생성된 타일을 웹 뷰어에서 즉시 확인하는 사내/연구용 서비스. 전체 스택을 Docker Compose 로 한 번에 시동한다.

> "원천 데이터 업로드 → 타일 자동 생성 → Cesium 뷰어에서 즉시 확인"

---

## 1. 빠른 시작

```bash
# 1) .env 점검 (메타데이터는 SQLite 자동 생성 — pg2b3dm 쓸 때만 POSTGIS_URL)
# 2) 시동
docker compose up -d --build

# 3) 접속
open http://localhost:8080
```

기본 외부 노출:

| 자원 | URL / 경로 | 설정 키 |
|---|---|---|
| 웹 UI (Nginx) | http://localhost:8080 | `WEB_PORT` |
| 헬스체크 | http://localhost:8080/health | — |
| API (Nginx 프록시) | http://localhost:8080/api/... | — |
| 타일 정적 서빙 | http://localhost:8080/tiles/{id}/... | — |
| bundled PostGIS (profile 활성 시, pg2b3dm 용) | localhost:5432 | `DB_PORT` |
| storage 디렉토리 | `./storage` (호스트 bind) | `STORAGE_HOST_PATH` |
| logs 디렉토리 | `./logs` (호스트 bind) | `LOG_HOST_PATH` |
| backend (uvicorn) | **외부 노출 안 함** — Nginx 프록시만 | — |

---

## 2. 시스템 흐름도

```
                         ┌──────────────────────────┐
                         │      브라우저 사용자       │
                         └────────────┬─────────────┘
                                      │  http://localhost:${WEB_PORT}
                                      ▼
                          ┌──────────────────────┐
                          │   frontend (Nginx)   │  React/Cesium SPA 정적 + 프록시
                          │   :80 (in container) │
                          └──┬────────────────┬──┘
                /api,/health │                │ /tiles
                             ▼                ▼
                          ┌──────────────────────┐
                          │   backend (FastAPI)  │  uvicorn :8000
                          │   - 업로드/검사 API  │  (호스트 미노출)
                          │   - 빌드 큐 등록     │
                          │   - SSE 라이브 로그  │
                          └──┬───────┬──────────┘
              SQLAlchemy │       │ subprocess(docker run --rm)
                         ▼       ▼
        ┌────────────────────┐   ┌──────────────────────────────────────────┐
        │ SQLite (메타데이터) │   │       sibling 빌드 컨테이너 (transient)   │
        │ storage/k_tile.db  │   │  tumgis/ctb-quantized-mesh   (Terrain)   │
        │                    │   │  gaia3d/mago-3d-tiler        (3DTiles)   │
        │ PostGIS+SFCGAL     │◀──┤  geodan/pg2b3dm              (3DTiles)   │
        │ (pg2b3dm 전용,선택)│   │  osgeo/gdal (ogr2ogr)         (적재)     │
        └────────────────────┘   └────────────────────┬─────────────────────┘
                                                      │  bind mount
                                                      ▼
                                          ┌────────────────────┐
                                          │  ./storage         │  ← 호스트 bind
                                          │   sources/{id}/   │
                                          │   tiles/{id}/     │
                                          │   inspect_tmp/    │
                                          └────────────────────┘
```

빌드 호출 시, backend 컨테이너는 호스트의 `/var/run/docker.sock` 을 통해 **sibling 컨테이너**(같은 Docker daemon 위의 형제 컨테이너)를 일회성(`docker run --rm`)으로 띄운다. bind mount 경로는 backend 안의 `/app/storage/...` 을 호스트 절대경로(`STORAGE_HOST_ROOT`)로 자동 변환한다 (entrypoint 가 `/proc/self/mountinfo` 에서 감지).

---

## 3. 폴더 구조

```
k_tile_builder/
├── docker-compose.yml             ← 3개 서비스 정의 (db / backend / frontend)
├── .env                           ← 단일 환경설정 파일
├── .dockerignore
├── environment.yml                ← conda env 정의 (backend 빌드 시 사용)
│
├── backend/                       ← FastAPI + Worker 호출 진입점
│   ├── Dockerfile                 (miniforge3 + docker.io CLI)
│   ├── docker-entrypoint.sh       (storage 준비 → uvicorn)
│   ├── main.py                    (FastAPI app, /tiles StaticFiles 마운트)
│   ├── config.py                  (env 기반 settings)
│   ├── api/routers/tilesets.py    (REST + SSE 라우터)
│   ├── schemas/                   (Pydantic 스키마)
│   ├── services/                  (upload, inspect, queue, crs_detect)
│   ├── db/
│   │   ├── models.py              (tilesets / build_jobs)
│   │   └── session.py             (기동 시 스키마 자동 생성)
│
├── worker/                        ← 빌드 파이프라인 (backend 와 동일 컨테이너)
│   ├── runner.py                  (build_tile 분기 진입점)
│   ├── terrain.py                 (ctb-tile 2-pass + layer.json patch)
│   ├── mago.py                    (mago-3d-tiler)
│   ├── pg2b3dm.py                 (PostGIS extrude → pg2b3dm)
│   ├── inspect.py / metadata.py
│   └── services/
│       ├── docker_env.py          ← 경로/네트워크 변환 (sibling 컨테이너용)
│       ├── process_streaming.py   (subprocess 라인 스트리밍)
│       ├── build_logger.py        (build.log.jsonl 기록)
│       ├── progress_parsers.py    (도구별 progress 파싱)
│       ├── extrude_sql.py         (PostGIS SFCGAL ST_Extrude)
│       ├── shp_to_postgis.py      (ogr2ogr 적재)
│       └── shp_to_geojson.py
│
├── frontend/                      ← React + Cesium SPA + Nginx 프록시
│   ├── Dockerfile                 (node 빌드 → nginx:alpine 서빙)
│   ├── nginx.conf                 (/api,/tiles,/health 프록시 + SPA fallback)
│   ├── package.json / vite.config.js
│   └── src/
│       ├── App.jsx / main.jsx
│       ├── api/                   (axios client, tilesets API 래퍼)
│       ├── pages/                 (TilesetList / Upload / Viewer / MultiViewer)
│       ├── components/            (CesiumViewer, BuildLogStream, UploadDropzone)
│       ├── components/ui/         (Apple 디자인 토큰 기반 컴포넌트)
│       ├── hooks/useBuildStatusPolling.js
│       ├── constants/tileTypes.js
│       └── styles/                (tokens.css / base.css / reset.css)
│
├── storage/                       ← 호스트 bind mount (.env 의 STORAGE_HOST_PATH)
│   ├── sources/{tileset_id}/      ← 원천 업로드
│   ├── inspect_tmp/               ← /api/tilesets/inspect 임시 (30분 TTL)
│   └── tiles/{tileset_id}/        ← 빌드 산출물
│       ├── layer.json             (terrain)
│       ├── tileset.json           (3dtiles)
│       └── build.log.jsonl        ← 빌드 라이브 로그
│
├── logs/                          ← 호스트 bind mount (현재 stdout 위주, 거의 미사용)
└── README.md                      ← 이 문서
```

---

## 4. 핵심 기능 / 화면

### REST API (Nginx 가 `/api/*` 로 프록시)

| Method | Path | 설명 |
|---|---|---|
| POST | `/api/tilesets/inspect` | 업로드 전 좌표계/속성 검사 (임시 보관) |
| POST | `/api/tilesets/upload` | 원천 업로드 + 빌드 큐 등록 |
| GET | `/api/tilesets` | 목록 |
| GET | `/api/tilesets/{id}` | 상세 |
| GET | `/api/tilesets/{id}/status` | 폴링용 상태 |
| DELETE | `/api/tilesets/{id}` | 삭제 |
| GET | `/api/tilesets/{id}/logs` | 빌드 로그 raw JSONL |
| GET | `/api/tilesets/{id}/logs/stream` | SSE 라이브 로그 |
| GET | `/tiles/{id}/...` | 타일 정적 서빙 |
| GET | `/health` | DB SELECT 1 헬스 |

### 프론트엔드 페이지

| 라우트 | 화면 |
|---|---|
| `/` | 타일셋 목록 (상태 칩, 타입 배지, bbox 칩) |
| `/upload` | 드래그앤드롭 업로드 + inspect 확인 + 빌드 시작 |
| `/viewer/{id}` | Cesium 단일 뷰어 (tile_type 분기 로드) |
| `/multi-viewer` | 여러 타일셋 합성 뷰어 (Terrain + 3DTiles 동시) |

### 3가지 빌드 파이프라인

| tile_type | 원천 | 도구 (sibling 컨테이너) | 산출물 진입점 |
|---|---|---|---|
| `terrain` | GeoTIFF DEM | `tumgis/ctb-quantized-mesh` (2-pass) | `layer.json` |
| `3dtiles_mago` | IFC/glTF/GLB/COLLADA/3DS/OBJ/CityGML/KML/GeoJSON+높이/SHP+높이 | `gaia3d/mago-3d-tiler` | `tileset.json` |
| `3dtiles_pg2b3dm` | 건물 SHP → ogr2ogr 적재 → SFCGAL `ST_Extrude` → PostGIS | `osgeo/gdal` → `geodan/pg2b3dm` | `tileset.json` (1.1 implicit) |

---

## 5. 외부 라이브러리 / 도구

### Backend (Python, conda env `k_tile_builder`)
- **FastAPI** — REST 서버
- **Uvicorn** — ASGI 서버
- **SQLAlchemy 2** — ORM (메타데이터 SQLite, `create_all` 로 스키마 자동 생성)
- **psycopg2-binary** — pg2b3dm 파이프라인용 PostGIS 드라이버
- **Pydantic v2 / pydantic-settings** — 스키마 / 설정
- **GDAL (osgeo)** — 좌표계 변환, 메타데이터 추출 (conda-forge)
- **pyproj** — 좌표계 보조
- **python-multipart / aiofiles** — 파일 업로드
- **python-dotenv** — `.env` 로드

### Frontend (Node 20, Vite)
- **React 18 / react-router-dom 6** — SPA
- **CesiumJS 1.121** — 3D 뷰어
- **vite-plugin-cesium** — Cesium asset 자동 처리
- **@tanstack/react-query 5** — 서버 상태/캐시
- **axios** — HTTP 클라이언트

### 인프라 / 런타임
- **Docker Compose v2** — 오케스트레이션
- **postgis/postgis:16-3.4** — bundled PostGIS (pg2b3dm 사용 시에만)
- **nginx:1.27-alpine** — 정적 + 리버스 프록시
- **condaforge/miniforge3** — backend base 이미지 (GDAL 일관성)
- **docker.io CLI** — backend 컨테이너 안에서 sibling 호출용

### 빌드 시 일회성 호출되는 외부 이미지
- `tumgis/ctb-quantized-mesh` — Terrain (`ctb-tile`)
- `gaia3d/mago-3d-tiler` — 3D Tiles (Java)
- `geodan/pg2b3dm` — 3D Tiles (.NET, PostGIS 입력)
- `osgeo/gdal:ubuntu-small-*` — ogr2ogr 적재 단계

---

## 6. `.env` 설정

```
COMPOSE_PROFILES=          # 'bundled-db' 면 PostGIS 컨테이너 시작 (pg2b3dm 용)
DATABASE_URL=              # 비우면 SQLite storage/k_tile.db (없으면 스키마까지 자동 생성)
POSTGIS_URL=               # pg2b3dm 전용. 비우면 pg2b3dm 빌드만 불가

DB_USER=k_tile_user        # bundled PostGIS 자격증명
DB_PASSWORD=changeme
DB_NAME=k_tile
DB_PORT=5432
DB_HOST_FOR_CONTAINERS=host.docker.internal   # bundled PostGIS 면 'db'

WEB_PORT=8080
CORS_ORIGINS=*

VITE_CESIUM_ION_TOKEN=

STORAGE_HOST_PATH=./storage
LOG_HOST_PATH=./logs

DEFAULT_OUTPUT_CRS=EPSG:4326
```

### DB 구성
- **메타데이터(tilesets / build_jobs)** — 기본 SQLite. 별도 DB 서버 불필요. 파일이 없으면 기동 시 생성.
- **pg2b3dm 파이프라인** — `geodan/pg2b3dm` 이 PostgreSQL 에서만 읽고, 압출에 SFCGAL `ST_Extrude` 가 필요해 **PostGIS 필수**. Terrain / mago 만 쓰면 PostGIS 없이 동작. `buildings_3d` 테이블·확장은 첫 빌드 시 worker 가 자동 생성.

### pg2b3dm 용 bundled PostGIS
```
COMPOSE_PROFILES=bundled-db
POSTGIS_URL=postgresql://k_tile_user:changeme@db:5432/k_tile
DB_HOST_FOR_CONTAINERS=db
```

### pg2b3dm 용 호스트 로컬 PostgreSQL
```
POSTGIS_URL=postgresql://k_tile_user:your_password@host.docker.internal:5432/k_tile
DB_HOST_FOR_CONTAINERS=host.docker.internal
```
- `host.docker.internal` 사용
- 호스트 PostgreSQL 점검:
  - `postgresql.conf` → `listen_addresses = '*'`
  - `pg_hba.conf` → `host all all 172.16.0.0/12 md5` 추가
  - `pg_ctl reload` 또는 `brew services restart postgresql`

---

## 7. 로그 / 디버깅

| 로그 종류 | 위치 / 명령 |
|---|---|
| backend (uvicorn / entrypoint) | `docker compose logs -f backend` |
| frontend Nginx (access + error) | `docker compose logs -f frontend` |
| 전체 한 화면 | `docker compose logs -f` |
| 빌드 파이프라인 (per tileset) | 호스트 `./storage/tiles/{tileset_id}/build.log.jsonl` |

UI 의 빌드 상세에서는 SSE 로 `/api/tilesets/{id}/logs/stream` 을 실시간 표시. Nginx 가 `proxy_buffering off` 로 그대로 흘려준다.

---

## 8. 자주 쓰는 명령

```bash
# 시동 (build 포함)
docker compose up -d --build

# 코드 수정 후 재기동만 (rebuild 불필요)
docker compose up -d

# 종료
docker compose down

# 로그
docker compose logs -f backend
docker compose logs -f frontend

# 컨테이너 셸 진입
docker exec -it k_tile_builder-backend-1 bash

# .env 가 어떻게 해석되는지 미리보기
docker compose --env-file .env config

# 특정 서비스만 다시 빌드
docker compose up -d --build frontend
```

---

## 9. 데이터 모델 (요약)

```sql
-- SQLite (storage/k_tile.db)
tilesets (
  id UUID PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  tile_type TEXT,          -- 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm'
  status TEXT,             -- 'pending' | 'building' | 'done' | 'failed'
  source_file_path TEXT,
  source_crs TEXT,
  output_path TEXT,
  bbox JSON,               -- GeoJSON Polygon (4326)
  zoom_min INT, zoom_max INT,
  build_params JSON,
  error_message TEXT,
  created_at / updated_at TIMESTAMP
)

build_jobs (
  id UUID PRIMARY KEY,
  tileset_id UUID REFERENCES tilesets(id) ON DELETE CASCADE,
  started_at / finished_at TIMESTAMP,
  status TEXT, log TEXT
)

-- PostGIS (POSTGIS_URL, pg2b3dm 전용 — worker 가 자동 생성)
buildings_3d (
  id SERIAL PRIMARY KEY,
  tileset_id UUID,
  geom GEOMETRY(PolyhedralSurfaceZ, 4326),
  attributes JSONB
)
```

---

## 10. 트러블슈팅

| 증상 | 원인 / 해결 |
|---|---|
| `목록을 불러오지 못했습니다: 502` | backend 기동 실패. `docker compose logs backend` 확인. SQLite 기본이면 storage bind mount 쓰기 권한 점검. |
| pg2b3dm 빌드 `requires PostGIS` | `.env` 의 `POSTGIS_URL` 미설정. 위 "pg2b3dm 용 PostGIS" 참고. 호스트 부분이 `localhost` 면 안 됨 → `host.docker.internal` 또는 `db`. |
| pg2b3dm 빌드 `connection refused` | sibling 컨테이너에서 DB 못 봄. `DB_HOST_FOR_CONTAINERS` 값과 호스트 PG `listen_addresses`/`pg_hba.conf` 점검. |
| 타일 생성됐는데 빈 디렉토리 | `STORAGE_HOST_ROOT` 자동 감지 실패. backend 로그의 `[entrypoint] auto-detected STORAGE_HOST_ROOT=...` 줄을 확인하고, 없으면 `.env` 에 절대경로로 직접 세팅. |
| Apple Silicon 에서 amd64 이미지 경고 | terrain/pg2b3dm 은 `--platform linux/amd64` 강제. 정상. |
| Cesium 화면에서 RangeError | terrain `.terrain` 응답에 `Content-Encoding: gzip` 미부착 → backend `TileStaticFiles` 가 처리하므로 nginx `gzip off` 이어야 함 (nginx.conf 에 명시되어 있음). |

## 11. 참고
- 원천 데이터 준비(DEM .img→GeoTIFF, 정사영상, SHP): [`docs/data-preparation.md`](docs/data-preparation.md)
- Cesium Terrain Builder: https://github.com/tum-gis/cesium-terrain-builder-docker
- mago-3d-tiler: https://github.com/Gaia3D/mago-3d-tiler
- pg2b3dm: https://github.com/Geodan/pg2b3dm
