# Cesium 타일 빌드 서비스 PRD

## 1. 프로젝트 개요

### 1.1 목적
사용자가 원천 공간정보 데이터를 업로드하면 자동으로 Cesium에서 사용 가능한 타일(WMTS, Terrain, 3D Tiles)을 생성하고, 생성된 타일을 웹 뷰어에서 즉시 확인할 수 있는 웹 서비스를 구축한다.

### 1.2 한 줄 정의
**"원천 데이터 업로드 → 타일 자동 생성 → Cesium 뷰어에서 즉시 확인"** 파이프라인을 제공하는 사내/연구용 웹 서비스.

### 1.3 성공 기준
- [ ] 각 타일 유형별로 샘플 데이터 1건씩 업로드해서 타일 생성 성공
- [ ] 생성된 타일이 Cesium 뷰어에서 정상 렌더링
- [ ] 타일 빌드 작업 상태(대기/진행/완료/실패)를 실시간 또는 폴링으로 확인 가능
- [ ] 생성된 타일을 목록에서 선택하면 5초 이내에 뷰어 로딩

---

## 2. 범위 (Scope)

### 2.1 In-scope (이번 단계에서 만들 것)
- 4가지 타일 빌드 파이프라인:
  - WMTS (래스터 2D 타일)
  - Terrain (지형 3D 타일)
  - 3D Tiles - 건물 (mago3DTiler 기반)
  - 3D Tiles - 건물 (pg2b3dm 기반, PostGIS 경유)
- 원천 데이터 업로드 UI
- 빌드 작업 큐 및 상태 추적
- 타일 목록 조회 + 메타데이터(좌표계, 영역, 줌레벨 등) 표시
- Cesium 기반 뷰어 (선택한 타일 즉시 로드)

### 2.2 Out-of-scope (이번엔 안 할 것)
- 사용자 인증/권한 관리 (단일 사용자/사내용으로 가정)
- 타일 편집 기능 (생성 후 수정 불가, 재빌드만 가능)
- LOD2 이상 상세 3D 타일 (CityGML 파이프라인은 이후 단계)
- 실사 메시(Reality Mesh) 타일 빌드
- 타일 외부 공유 링크 / 권한 분리
- 모바일 최적화 UI

---

## 3. 원천 데이터 명세

### 3.1 WMTS용 원천 데이터
- **형식**: GeoTIFF (`.tif`, `.tiff`)
- **내용**: 항공정사영상 또는 위성영상
- **좌표계 요구사항**: 좌표계가 부여되어 있어야 함 (EPSG:5186, 5187, 4326, 3857 등)
- **권장 크기**: 최대 5GB
- **예시 출처**: 국토지리정보원 정사영상, 공간정보 오픈플랫폼
- 참고: https://t2ols.tistory.com/21
- 참고: https://gdal.org/en/stable/programs/gdal2tiles.html

### 3.2 Terrain용 원천 데이터
- **형식**: GeoTIFF (DEM)
- **내용**: 수치표고모델 (Digital Elevation Model)
- **좌표계 요구사항**: 좌표계 부여 + 단일 밴드(고도값)
- **해상도**: 5m, 30m, 90m 등
- **참고 출처**: 국토지리정보원 5m DEM, SRTM 30m
- 참고: https://t2ols.tistory.com/22
- 참고: https://github.com/geo-data/cesium-terrain-builder
- 참고: https://github.com/tum-gis/cesium-terrain-builder-docker

### 3.3 3D Tiles (건물)용 원천 데이터
**방법 A — mago3DTiler 경로:**
- 지원 형식: IFC, glTF/GLB, COLLADA(DAE), 3DS, OBJ, CityGML, KML/COLLADA, GeoJSON+높이, SHP+높이
- 필수 속성: 좌표계, 건물 높이(SHP/GeoJSON 사용 시)
- 참고: https://endofcap.tistory.com/2456
- 참고: https://github.com/Gaia3D/mago-3d-tiler

**방법 B — pg2b3dm 경로:**
- 입력: PostgreSQL/PostGIS 테이블 (3D geometry 컬럼 보유)
- 사전 작업: 건물 폴리곤 SHP를 PostGIS에 적재 → 높이 속성으로 extrude하여 3D 지오메트리 생성
- 필수 컬럼: 3D geometry, 좌표계 정보, 식별자(id)
- 참고: https://t2ols.tistory.com/43
- 참고: https://github.com/Geodan/pg2b3dm

### 3.4 공통 메타데이터 (업로드 시 사용자 입력)
- 타일셋 이름 (필수)
- 설명 (선택)
- 원천 데이터 좌표계 (자동 인식 시도 + 사용자 확인)
- 출력 타일 좌표계 (기본: EPSG:4326 / Cesium 표준)

---

## 4. 시스템 아키텍처

### 4.1 컴포넌트 구성
```
┌─────────────────┐
│  React Frontend │ ← 업로드 / 목록 / Cesium 뷰어 (Vite dev / 시스템 nodejs)
└────────┬────────┘
         │ REST API (http://localhost:8000)
┌────────▼────────────────────┐
│  FastAPI + Worker           │ ← conda env: k_tile_builder
│  - 업로드 처리              │   (Worker는 BackgroundTasks로 동일 프로세스)
│  - 작업 큐                  │
│  - 타일 메타데이터          │
└────┬───────────────────┬────┘
     │ psycopg2          │ subprocess(docker run --rm)
     │                   │
┌────▼─────────────┐ ┌───▼──────────────────────────────┐
│ 로컬 PostgreSQL  │ │ 외부 빌드 도구 (일회성 컨테이너) │
│ + PostGIS        │ │ - osgeo/gdal (WMTS)              │
│ + SFCGAL         │ │ - tumgis/ctb (Terrain)           │
│ (Docker 아님,    │ │ - gaia3d/mago-3d-tiler (3D)      │
│  호스트 설치)    │◀┤ - geodan/pg2b3dm (3D)            │
└──────────────────┘ │   ↳ host.docker.internal로       │
                     │     호스트 DB 접근                │
                     └───────────────────────────────────┘
                                  │
                            ┌─────▼──────┐
                            │ 타일 저장소│ (./storage/tiles/{id}/)
                            └────────────┘
```

### 4.2 기술 스택 결정
- **Frontend**: React + Cesium.js (시스템 설치된 nodejs 사용, 별도 설치 안 함, Vite dev 서버). **JavaScript 전용 — TypeScript 사용 금지(`.tsx`/`.ts` 금지, `.jsx`/`.js`만 사용)**. 타입이 필요한 경계(예: API 응답 shape)는 JSDoc 주석 또는 `_workspace/backend_api_contract.md`로 문서화.
- **API 서버**: Python FastAPI — conda 환경 **`k_tile_builder`**
- **Worker**: Python — Phase 초기에는 FastAPI `BackgroundTasks` (동일 프로세스), 필요해지면 Celery + Redis로 마이그레이션

> **FastAPI 채택 근거** (Spring 등 JVM 스택 대비)
> 1. **공간정보 생태계의 중심이 Python** — GDAL 바인딩(`osgeo.gdal/osr`), pyproj, shapely, rasterio가 Worker의 좌표계 변환·메타데이터 추출·DB ↔ GeoJSON 변환에 필수. JVM에서는 JNI/CLI 우회가 필요해 운영 부담이 커진다.
> 2. **API와 Worker의 단일 프로세스 모델 유지** — `BackgroundTasks`로 같은 SQLAlchemy 세션·모델을 공유. 언어가 분리되면 별도 메시지 큐·중복 모델·계약 동기화 비용이 발생한다.
> 3. **PostGIS 신기능 대응 속도** — GeoAlchemy2가 GiST 자동 생성, `ST_GeomFromEWKT`, SFCGAL `ST_Extrude` 등 본 프로젝트가 의존하는 기능을 즉시 사용 가능.
>
> 외부 빌드 도구(mago=Java, ctb=C++, pg2b3dm=.NET)는 어떤 백엔드 언어든 Docker로 호출하므로 언어 선택과 무관하다. 따라서 "FastAPI 필수"가 아니라 **"Python Worker가 합리적이며 API도 같은 언어로 두는 게 가장 단순하다"**가 결정 근거다.
- **DB**: PostgreSQL + PostGIS + SFCGAL — **로컬 호스트에 직접 설치** (Docker 사용 안 함)
  - 접속: `postgresql://k_tile_user:your_password@localhost:5432/k_tile`
  - 동일 접속 정보를 Claude Code MCP 서버(`postgres-ktile`)에 등록하여 단일 진실 유지
- **타일 빌드 도구** (모두 `docker run --rm` 일회성 호출):
  - osgeo/gdal (gdal2tiles, WMTS)
  - tumgis/ctb-quantized-mesh (Terrain)
  - gaia3d/mago-3d-tiler (3D Tiles)
  - geodan/pg2b3dm (3D Tiles)
- **타일 정적 호스팅**: FastAPI `StaticFiles` (MVP/개발) → Production 단계에서 Nginx 분리

### 4.3 외부 도구 실행 방식
모든 외부 빌드 도구는 빌드 요청 시마다 **`docker run --rm` 일회성 컨테이너**로 호출 (영구 컨테이너 없음). Docker 사용 이유:
- mago3DTiler(Java 17), ctb(C++/proj4), pg2b3dm(.NET) 등 런타임이 다양해서 호스트 설치 시 의존성 충돌 위험
- `--rm` 옵션으로 빌드 종료 시 자동 정리, 잔존 컨테이너 관리 부담 없음

**호스트 DB 접근**: pg2b3dm 컨테이너는 호스트의 로컬 PostgreSQL에 접근해야 하므로 `host.docker.internal` + `--add-host=host.docker.internal:host-gateway` 패턴을 표준으로 사용 (macOS/Linux 공통). `--network host`는 macOS Docker Desktop에서 동작하지 않으므로 사용 금지.

**Apple Silicon**: 일부 이미지가 amd64 전용이므로 `--platform linux/amd64` 강제.

### 4.4 실행 환경 / 시동 절차
컴포넌트별 시동 정책:

| 컴포넌트 | 시동 방식 | 비고 |
|---|---|---|
| PostgreSQL+PostGIS | systemd/launchd 자동 시동 | 사용자가 1회 셋업, 이후 OS가 관리 |
| FastAPI + Worker | `uvicorn main:app --reload` (conda env activate 후) | 수동 시동 |
| Frontend | `npm run dev` (Vite, 기본 5173) | 수동 시동 |
| 외부 빌드 도구 | worker가 빌드 요청마다 transient `docker run` | 별도 시동 불필요 |

**docker-compose.yml은 생성하지 않는다** — DB는 호스트 설치고 외부 도구는 transient라 compose가 관리할 영구 컨테이너가 없음.

개발 환경 기본 셋업은 3개 터미널: ① DB 헬스체크(`pg_isready`) ② API(`uvicorn`) ③ Frontend(`npm run dev`).

---

## 5. 데이터 모델 (PostgreSQL)

### 5.1 주요 테이블
```sql
-- 타일셋
tilesets (
  id UUID PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  tile_type TEXT NOT NULL,  -- 'wmts' | 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm'
  status TEXT NOT NULL,     -- 'pending' | 'building' | 'done' | 'failed'
  source_file_path TEXT,
  source_crs TEXT,
  output_path TEXT,         -- 빌드 완료 후 타일 위치
  bbox GEOMETRY(Polygon, 4326),  -- 영역
  zoom_min INT,
  zoom_max INT,
  created_at TIMESTAMP,
  updated_at TIMESTAMP,
  error_message TEXT
)

-- 빌드 작업 로그
build_jobs (
  id UUID PRIMARY KEY,
  tileset_id UUID REFERENCES tilesets(id),
  started_at TIMESTAMP,
  finished_at TIMESTAMP,
  log TEXT,
  status TEXT
)

-- pg2b3dm용 건물 데이터 (3D geometry 보유)
buildings_3d (
  id SERIAL PRIMARY KEY,
  tileset_id UUID,
  geom GEOMETRY(PolyhedralSurfaceZ, 4326),
  attributes JSONB
)
```

---

## 6. API 명세 (FastAPI)

### 6.1 엔드포인트 목록
| Method | Path | 설명 |
|---|---|---|
| POST | `/api/tilesets/upload` | 원천 데이터 업로드 + 빌드 시작 |
| GET | `/api/tilesets` | 타일셋 목록 조회 |
| GET | `/api/tilesets/{id}` | 타일셋 상세 (상태 포함) |
| GET | `/api/tilesets/{id}/status` | 빌드 상태 폴링용 |
| DELETE | `/api/tilesets/{id}` | 타일셋 삭제 |
| GET | `/tiles/{id}/...` | 빌드된 타일 정적 서빙 |

### 6.2 업로드 요청 예시
```json
POST /api/tilesets/upload
- multipart/form-data
- fields:
  - file: (binary)
  - name: "서울_정사영상_2024"
  - tile_type: "wmts"
  - source_crs: "EPSG:5186"
  - output_crs: "EPSG:4326"
```

---

## 7. 프론트엔드 화면 구성

### 7.1 페이지
1. **타일셋 목록 페이지** (`/`)
   - 카드/테이블 뷰
   - 상태 표시 (대기/진행률/완료/실패)
   - 타일 유형 필터
   - "새 타일 빌드" 버튼

2. **업로드 페이지** (`/upload`)
   - 타일 유형 선택 (라디오)
   - 파일 드래그앤드롭
   - 메타데이터 입력 (이름, 좌표계 등)
   - 빌드 시작 버튼

3. **뷰어 페이지** (`/viewer/{id}`)
   - Cesium 위젯 전체화면
   - 좌측 패널: 타일 메타데이터, 카메라 이동 컨트롤
   - 타일 유형에 따라 로드 방식 자동 분기:
     - WMTS → `UrlTemplateImageryProvider`
     - Terrain → `CesiumTerrainProvider`
     - 3D Tiles → `Cesium3DTileset`

---

## 8. 작업 분할 (구현 순서 제안)

### Phase 1: 기반 구축
1. 로컬 PostgreSQL + PostGIS + SFCGAL 설치 가이드(runbook) 작성, `k_tile_user`/`k_tile` 생성, `postgres-ktile` MCP 연동 확인
2. conda 환경 `k_tile_builder` 생성 (`environment.yml`)
3. FastAPI 프로젝트 골격 (DB 연결, alembic 마이그레이션)
4. 데이터 모델 + 기본 CRUD API
5. React 프로젝트 골격 + 라우팅 + API 클라이언트 (`npm install`로 시스템 nodejs 사용)

### Phase 2: WMTS 파이프라인 (가장 단순, MVP) — **진행 보류 (2026-05-18)**
5. 파일 업로드 API + 저장 ✅
6. gdal2tiles 호출하는 worker 함수 (subprocess) ✅ (`--s_srs` 전달 포함, 합성 GeoTIFF로 E2E 통과)
7. 작업 큐 (간단히 시작: BackgroundTasks → 나중에 Celery) ✅
8. 타일 정적 서빙 ✅
9. React 업로드 UI + Cesium WMTS 뷰어 ✅

**보류 사유:** 주 데이터 소스인 국토지리정보원 정사영상은 GeoTIFF 태그·`.tfw`/`.prj` 사이드카 없이 배포되며, georef 정보가 한국식 별도 XML(`<정사영상메타데이터>` — 좌표계 EPSG:5186 + 도엽번호 + 지상표본거리)로만 제공된다. GDAL이 이 XML을 인식하지 못해 `gdal2tiles`가 `unknown SRS` 또는 `no georeference`로 종료된다. 임시 워크어라운드(`gdal_translate -a_srs -a_ullr`로 수동 georef 부여)는 가능하나, 서비스화하려면 §11에 적힌 4가지 보강이 필요해 한 phase 분량으로 분리. **Phase 3 (Terrain) 부터 먼저 진행한 뒤 재개**.

### Phase 3: Terrain 파이프라인
10. cesium-terrain-builder Docker 이미지 준비
11. Worker에 terrain 빌드 분기 추가
12. Cesium Terrain Provider 뷰어 연동

### Phase 4: 3D Tiles 파이프라인 (mago3DTiler)
13. mago-3d-tiler jar 통합 (Docker화)
14. SHP/glTF 등 다양한 입력 처리
15. Cesium 3DTileset 뷰어 연동

### Phase 5: 3D Tiles 파이프라인 (pg2b3dm)
16. PostGIS에 SHP 적재 헬퍼 (ogr2ogr)
17. 2D 폴리곤 + 높이 → 3D extrude SQL
18. pg2b3dm 실행 worker
19. 뷰어 연동

### Phase 6: 마무리
20. 에러 처리 강화
21. 빌드 로그 조회 UI
22. 통합 테스트

---

## 9. 검증 방법

### 9.1 각 파이프라인 검증 데이터
- **WMTS**: 국토지리정보원 정사영상 샘플 (소용량 GeoTIFF)
- **Terrain**: SRTM 30m 한반도 일부
- **3D Tiles (mago)**: 건물 SHP + 높이 속성 → LOD1 박스
- **3D Tiles (pg2b3dm)**: 동일 SHP를 PostGIS 경로로 처리

### 9.2 자동화 가능한 체크
- API 통합 테스트 (pytest)
- 타일셋 빌드 → 결과 디렉토리 존재 + tilemapresource.xml 또는 tileset.json 유효성
- React 컴포넌트 단위 테스트 (선택)

---

## 10. 주요 리스크와 가정

### 10.1 리스크
- **mago3DTiler/ctb는 빌드 시간이 길 수 있음** → 비동기 worker 필수, 진행률 표시 어려울 수 있음
- **좌표계 변환 이슈** → 한국 좌표계(5186/5187)와 Cesium 표준(4326) 변환 검증 필요
- **대용량 파일 업로드** → 청크 업로드 또는 사전 업로드 후 경로만 전달하는 방식 고려
- **Docker socket 마운트 / DinD** → API/Worker가 호스트 conda 프로세스로 실행되므로 호스트의 docker CLI를 직접 사용 (DinD 불필요, 보안 영향 적음). 단, Docker daemon이 실행 중이어야 빌드 가능 → 헬스체크에 포함.
- **호스트 DB ↔ 컨테이너 네트워킹** → `host.docker.internal` 미해결 또는 호스트 PostgreSQL의 `pg_hba.conf`가 Docker 브리지(172.17.0.0/16) 접속 차단 시 pg2b3dm 실패. 사전 준비 runbook에 명시 필요.

### 10.2 가정
- 단일 사용자 또는 사내 소수 사용자 환경
- 타일 저장은 로컬 파일시스템으로 시작 (나중에 S3 등 확장 가능)
- 한국 좌표계 사용 데이터가 주 대상
- 개발 환경: macOS Darwin (Apple Silicon 가능) — Docker 이미지는 `linux/amd64` 강제, 호스트 DB 접근은 `host.docker.internal` 사용
- PostgreSQL + PostGIS + SFCGAL은 사용자가 사전에 로컬 설치 (Docker 미사용)
- Docker daemon이 실행 중이어야 외부 빌드 도구 호출 가능 (Docker Desktop 또는 Docker Engine)

---

## 11. 미정/추후 결정 항목

- [x] **작업 큐**: 결정됨 — Phase 초기 FastAPI `BackgroundTasks`, 동시 빌드 2개 이상 또는 30분+ 작업 일상화 시 Celery+Redis로 마이그레이션
- [x] **DB 실행 방식**: 결정됨 — 로컬 호스트 PostgreSQL+PostGIS+SFCGAL (Docker 미사용)
- [x] **Python 런타임**: 결정됨 — conda env `k_tile_builder`
- [x] **Node 런타임**: 결정됨 — 시스템 nodejs 그대로 사용
- [ ] 타일 저장소 위치 및 백업 정책
- [ ] mago3DTiler 라이선스 확인 (Apache 2.0으로 알려져 있지만 확인 필요)
- [ ] 동시 빌드 작업 수 제한 정책
- [ ] 좌표계 자동 감지 라이브러리 (pyproj? GDAL?) — 초기 디폴트는 GDAL(`osgeo.osr`) + 사용자 확인 입력
- [ ] Production 호스팅: Nginx 도입 시점 + CORS/리버스 프록시 설정
- [ ] **WMTS 재개 — 국토지리정보원 정사영상 메타데이터 XML 자동 georef** (Phase 2 보류 사유):
  - (a) `<정사영상메타데이터>` XML 파서 (`backend/services/ngii_metadata.py` 신설 예상) — `<좌표계>`, `<해당도엽번호>`, `<지상표본거리>` 추출
  - (b) 도엽번호(8자리, 1:5000) → bbox(EPSG:5186 ULX/ULY/LRX/LRY) 변환 공식 — 모도엽 1:50000을 10×10 분할 규칙. 1개 도엽으로 정답 검증 후 적용
  - (c) 업로드 폼/저장 레이어: TIFF + XML 동시 업로드 또는 zip 패키지 수용 (`save_upload` 변경 + 멀티파트 필드 추가)
  - (d) 워커 진입 직전 `gdal_translate -a_srs EPSG:5186 -a_ullr <ULX> <ULY> <LRX> <LRY>` 로 in‑place georef 부여 후 `gdal2tiles` 호출 — 또는 `.tfw`+`.prj` 사이드카 생성 후 그대로 호출
  - 재개 조건: Phase 3~5가 끝나 가시화 가치를 확보한 시점, 또는 사용자가 별도 데이터 소스(이미 georef 된 GeoTIFF)로 WMTS 수요를 먼저 충족하지 못할 때
- [ ] DB 비밀번호 관리 — 개발은 placeholder `your_password`, production은 `.env` 분리 필요