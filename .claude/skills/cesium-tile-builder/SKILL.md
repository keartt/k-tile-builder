---
name: cesium-tile-builder
description: Cesium 타일 빌드 서비스(원천 공간정보→타일 자동 생성→Cesium 뷰어) 전체 개발 워크플로우 오케스트레이터. 이 프로젝트(k_tile_builder)에서 "구현해줘", "만들어줘", "다시 만들어줘", "WMTS만 추가", "Terrain 파이프라인 구축", "뷰어 수정", "업로드 페이지 보완", "이전 결과 개선", "재실행", "업데이트", "보완" 등 PRD 기반 구현/수정 요청이 들어오면 반드시 이 스킬을 트리거하라. 5인 전문가 팀(infra/backend/worker/frontend/QA)을 구성해 PRD Phase별로 협업한다.
---

# Cesium Tile Builder Orchestrator

PRD.md의 6 Phase 구현을 5인 전문가 팀으로 조율한다.

## Phase 0: 컨텍스트 확인

워크플로우 시작 시 반드시:

1. `PRD.md` 읽기 (단일 진실)
2. `_workspace/` 디렉토리 존재 여부 확인
3. 실행 모드 분기:
   - **`_workspace/` 미존재** → 초기 실행 (Phase 1부터 전체)
   - **`_workspace/` 존재 + 사용자가 부분 수정 요청** ("WMTS만 다시", "뷰어만 수정") → **부분 재실행**. 관련 에이전트만 호출하고 다른 산출물은 그대로 둠
   - **`_workspace/` 존재 + 사용자가 새 입력/대규모 변경** → 기존 `_workspace/`를 `_workspace_prev_{timestamp}/`로 백업 후 새 실행
4. `HISTORY.md` 의 변경 이력 확인 → 이전에 어떤 결정이 있었는지 파악 (CLAUDE.md 본문에는 더 이상 이력을 누적하지 않음)
5. `git status` 확인 — 깨끗하지 않으면 (a) 사용자에게 미커밋 변경분 처리 의도 확인, (b) 본 작업과 별도면 별도 stash/커밋으로 분리해 본 작업의 commit이 한 단위가 되도록 한다. git 미초기화 상태면 사용자에게 `git init` 여부 확인 후 진행 (미초기화 시 `HISTORY.md`의 commit 열은 `-`).

## Phase 1: 인프라 기반 구축 (PRD Phase 1)

**실행 모드: 에이전트 팀** — 2명 협업

**팀 구성 (3명 병렬):** infra-engineer + backend-engineer + frontend-engineer

> **실증된 실행 패턴 (2026-05-18 Phase 1 완료):**
> - 커스텀 에이전트가 `subagent_type`으로 등록 안 되는 환경이면 `subagent_type: "general-purpose"` + 에이전트 정의 파일을 첫 단계로 read하도록 프롬프트에 명시
> - Sub-agent 샌드박스가 `conda env create` / `chmod` / `npm install` 등을 거부하므로 **환경 구축 명령은 오케스트레이터(메인)가 직접 실행**
> - `Agent` 도구 + `run_in_background=true`로 3명 단일 메시지 병렬 디스패치
> - 모두 완료 후 오케스트레이터가 머지(alembic, 통합 검증) 직접 수행

**병렬 작업:**
1. **infra**: `environment.yml`(shapely + pydantic-settings 포함), DB runbook, `scripts/health.sh`, 외부 도구 호출 표
2. **backend**: FastAPI 골격(모델/스키마/GET·DELETE 라우터/health) — **upload는 Phase 2**
3. **frontend**: Vite+React 골격(JavaScript 전용 — `.jsx`/`.js`만, `.tsx`/`.ts` 금지; API 클라이언트/3 페이지 placeholder) — **Cesium 통합은 Phase 2**

**메인 머지 단계:**
1. `conda env create -f environment.yml` (메인 실행, 5~15분)
2. `npm install` (메인 실행, frontend/) — `package.json`에 typescript/@types/* 의존성 포함 금지
3. backend imports 검증 (`conda run -n k_tile_builder python -c "from backend.main import app"`)
4. `alembic init backend/alembic` → env.py 수정 (geoalchemy2 alembic_helpers, models 자동 import, settings.database_url 주입)
5. `alembic revision --autogenerate` → **spatial index 중복 라인 수동 제거** (GeoAlchemy2가 GiST 인덱스를 자동 생성하므로 마이그레이션에서 명시 시 DuplicateTable 발생)
6. `alembic upgrade head` → 3 테이블 + GiST 인덱스 + FK CASCADE 검증
7. uvicorn 시동 → /health, GET /api/tilesets, 404 확인 + pytest 통합 테스트

**산출물:**
- `environment.yml`, `scripts/health.sh`, `.gitignore`
- `backend/` (FastAPI + 모델 + alembic + 첫 migration)
- `frontend/` (Vite+React, **JavaScript 전용 — `.jsx`/`.js`만**, npm install 완료)
- `tests/integration/test_smoke.py`
- `_workspace/{infra,backend,frontend}_*.md`, `_workspace/99_phase1_report.md`

**docker-compose.yml은 생성하지 않는다** (DB는 로컬, 외부 도구는 transient).

## Phase 2: WMTS 파이프라인 (PRD Phase 2)

**실행 모드: 에이전트 팀** — 4명 협업

**팀 구성:** infra, backend, worker, frontend (이전 팀 해체 후 재구성)

작업:
1. 파일 업로드 API (`POST /api/tilesets/upload`) (backend)
2. WMTS worker 함수 (`gdal2tiles` subprocess/Docker) (worker)
3. infra-engineer가 osgeo/gdal Docker 이미지 검증 (infra)
4. 작업 큐 (BackgroundTasks) (backend)
5. 정적 타일 서빙 (backend + infra CORS 설정)
6. 업로드 페이지 동작화 + WMTS 뷰어 (frontend) — **JavaScript 전용 유지**, Cesium은 `vite-plugin-cesium` 활성화로 통합

이 단계 끝에 **첫 end-to-end 검증** — qa-engineer를 별도로 호출하여 Phase 2 QA 실행. 발견 사항 즉시 반영.

## Phase 3: Terrain 파이프라인 (PRD Phase 3)

**실행 모드: 에이전트 팀** — 4명 (Phase 2와 동일 구성 유지 또는 재구성)

작업:
1. ctb Docker 이미지 준비 (infra)
2. worker에 terrain 분기 + layer.json 메타데이터 추출 (worker)
3. CesiumTerrainProvider 뷰어 분기 (frontend)
4. QA: Phase 3 검증 (qa-engineer)

## Phase 4: 3D Tiles — mago (PRD Phase 4)

**실행 모드: 에이전트 팀** — 4명

작업:
1. mago-3d-tiler Docker 이미지 (infra)
2. worker에 3dtiles_mago 분기 + 다양한 입력 타입 처리 (worker)
3. Cesium3DTileset 뷰어 분기 (frontend)
4. QA: Phase 4 검증, mago/pg2b3dm 비교 준비

## Phase 5: 3D Tiles — pg2b3dm (PRD Phase 5)

**실행 모드: 에이전트 팀** — 4명 (infra가 PostGIS 확장 작업 비중 큼)

작업:
1. PostGIS에 SFCGAL 확장 활성화 또는 수동 extrude 함수 (infra)
2. SHP → PostGIS 적재 헬퍼 (worker)
3. extrude SQL + pg2b3dm 실행 (worker)
4. backend: 같은 엔드포인트로 tile_type만 분기 (backend, 작은 변경)
5. QA: mago 결과와 비교, DB 정합성 검증

## Phase 6: 마무리 (PRD Phase 6)

**실행 모드: 에이전트 팀** — 5명 전원

작업:
1. 에러 처리 강화 (각 영역 담당자)
2. 빌드 로그 조회 UI (frontend + backend 엔드포인트)
3. 통합 QA — 4개 파이프라인 회귀 + 사용자 시나리오 (qa-engineer 주도)
4. 최종 산출물 정리, README 작성 (사용자 요청 시)

## 데이터 전달 프로토콜

### 파일 기반 (구조화된 산출물)

```
_workspace/
├── infra_storage_layout.md         # infra → 전원
├── infra_tool_invocations.md       # infra → worker
├── backend_db_models.md            # backend → infra
├── backend_api_contract.md         # backend → frontend, qa
├── backend_worker_interface.md     # backend ↔ worker
├── worker_pipeline_contract.md     # worker → backend, qa
├── worker_tool_commands.md         # worker (참고)
├── frontend_pages.md               # frontend → qa
├── frontend_api_requests.md        # frontend → backend
├── qa_findings_phase{N}.md         # qa → 책임자별
└── qa_final_report.md              # qa → 사용자
```

### 메시지 기반

팀원 간 즉시 통지가 필요한 경우 `SendMessage`:
- "DB 컬럼 추가했으니 alembic revision 부탁"
- "API에 viewer_url_template 필드 추가됨"
- "이 타일이 Cesium에서 안 열려요 — `_workspace/qa_findings_phase2.md` Bug 3 참조"

### 태스크 기반

`TaskCreate`로 각 Phase의 작업을 등록. 의존성은 `addBlockedBy`로 표현. 완료 시 즉시 `TaskUpdate` → 다른 팀원이 다음 작업 시작.

## 에러 핸들링

| 에러 유형 | 처리 |
|---|---|
| 외부 도구 Docker pull 실패 | infra-engineer 1회 재시도 → 실패 시 사용자에게 네트워크/이미지명 확인 요청, 해당 파이프라인 skip하고 다음 진행 (보고서에 명시) |
| 좌표계 변환 결과가 한반도 밖 | worker가 immediately fail → backend가 status=failed + error_message → 사용자 입력 source_crs 재확인 요청 |
| QA에서 경계면 버그 발견 | 책임자에게 SendMessage + `_workspace/qa_findings_*.md` 기록 → 책임자가 수정 후 QA 재실행 (최대 2 라운드, 이후엔 사용자에게 보고) |
| 백엔드-프론트 contract 충돌 | 두 팀이 `_workspace/backend_api_contract.md`를 단일 진실로 합의. 변경 시 양쪽이 동시에 적용 |
| 팀원 응답 없음/타임아웃 | 리더가 1회 재시도 → 실패 시 해당 작업 일시 보류, 다른 작업 진행, 보고서에 누락 명시 |

## 팀 재구성 규칙

각 Phase 시작 시:
1. 이전 팀이 있으면 `TeamDelete`로 정리
2. `TeamCreate`로 새 팀 구성
3. 이전 산출물(`_workspace/`)을 모든 팀원이 읽을 수 있도록 안내

## 테스트 시나리오

### 정상 흐름
1. `_workspace/` 없는 상태에서 "PRD 기반으로 구현해줘" → Phase 1~6 순차 실행 → 모든 파이프라인 빌드+뷰어 동작
2. 각 Phase 끝에서 QA 통과 확인 → 다음 Phase 진입
3. 최종 `_workspace/qa_final_report.md` 산출

### 부분 재실행
1. 모든 Phase 완료 후 "WMTS 뷰어에서 타일이 안 보여요" → 오케스트레이터가 frontend-engineer + qa-engineer만 호출
2. `_workspace/frontend_pages.md` 읽고 변경분만 수정, `qa_findings_phase2.md`에 새 발견 추가
3. 다른 파이프라인 미영향 확인

### 에러 흐름
1. mago 파이프라인 빌드 중 Docker image pull 실패 → infra가 사용자에게 보고
2. 사용자가 "건너뛰고 pg2b3dm로 진행" 응답 → Phase 4 skip, Phase 5 진행
3. 최종 보고서에 "Phase 4 미완료" 명시

### 후속 작업 (`HISTORY.md` 추적 + git commit)
1. 첫 실행 종료 후 사용자가 "에러 메시지가 너무 짧아요. 로그 마지막 200줄까지 보여주세요"
2. worker-engineer에게 `error_message` 길이 정책 변경 요청
3. 변경 후 [`커밋 + 이력 기록 절차`](#커밋--이력-기록-절차-모든-phase--후속-작업-공통) 수행. 예: `H021 | 2026-05-19 | 에러 메시지 길이 확장 | worker/runner.py | 사용자 피드백 | a1b2c3d`

## 후속 작업 키워드 (트리거 강화)

다음 표현이 있으면 이 스킬이 트리거되어야 한다:
- "다시 만들어줘", "재실행", "재빌드"
- "{파이프라인}만 수정", "{페이지}만 보완"
- "이전 결과 개선", "업데이트", "보완"
- "에러 처리 강화", "로그 추가"
- "QA 다시 돌려줘", "{tile_type} 검증"

## 사용자 피드백 수집

각 Phase 완료 후 사용자에게 짧게 묻는다:
- "Phase N 결과에서 개선할 부분이 있나요? 없으면 다음 Phase로 진행합니다."

피드백이 있으면 해당 영역 에이전트를 추가 호출하고, 처리 후 [`커밋 + 이력 기록 절차`](#커밋--이력-기록-절차-모든-phase--후속-작업-공통) 를 따라 `HISTORY.md` 신규 행 + git commit 을 남긴다.

## 커밋 + 이력 기록 절차 (모든 Phase / 후속 작업 공통)

각 Phase 완료, 부분 재실행, 후속 수정, 피드백 반영이 끝나면 **반드시 다음 순서를 따른다.**

1. **변경 파일 검토** — `git status`, `git diff --stat` 으로 본 작업 범위를 확인. 본 작업과 무관한 파일(예: 사용자가 별도 편집한 메모)은 staging 에서 제외.
2. **git commit** — 본 작업 단위로 단일 커밋 생성. 메시지 1줄 요약(예: `Phase 3 terrain pipeline`, `fix: layer.json patch for quantized-mesh`). 다중 단계 작업은 단계별로 나눠 커밋해도 되며, 그 경우 마지막(혹은 merge) 커밋의 SHA 를 이력에 기록.
3. **commit SHA 조회** — `git rev-parse --short HEAD` (7자리 short SHA).
4. **`HISTORY.md` 신규 행 추가** — 표 최하단에 한 줄. 컬럼 순서: `ID | 날짜 | 변경 내용 | 대상 | 사유 | Git Commit`.
   - `ID`: 직전 행 ID + 1, 형식 `H{NNN}`.
   - `날짜`: `YYYY-MM-DD`.
   - `Git Commit`: 3단계에서 얻은 short SHA. 미커밋(드물게 문서만 수정 + 사용자가 commit 보류 요청)인 경우만 `-`.
5. **`HISTORY.md` 자체도 커밋** — 4단계의 표 갱신은 **별도 amend 커밋이 아니라 동일 작업 커밋에 포함**한다(즉, 3단계 이전에 `HISTORY.md` 까지 staging 한 뒤 한 번에 commit). 이렇게 해야 commit ↔ 이력 행이 atomic.
   - 운영상 ID/SHA 가 순환 종속이라 commit SHA 를 미리 알 수 없으면: **두 커밋 패턴**을 허용 — (a) 1st commit 으로 본 작업, (b) 2nd commit 으로 `HISTORY.md` 행 추가(이력 행의 commit 열은 1st commit SHA 인용). 본 패턴 사용 시 2nd commit 메시지는 `chore(history): record H{NNN}` 형식.
6. **사용자 보고** — 종료 보고에 `HISTORY.md H{NNN} (commit {SHA})` 를 1줄로 인용.

**git 미초기화 상태**: 1~3단계 skip, 4단계의 commit 열은 `-`. 첫 작업 진입 시 사용자에게 `git init` 여부를 한 번 확인하고, 거절 시 `-` 로 진행.

**예외**: 본 스킬과 무관한 단순 질의/조회/스킬 자체 수정(이 SKILL.md 단독 편집) 등은 본 절차 대상 아님. 단, 스킬/하네스 변경이 PRD 또는 코드 합의에 영향을 주면 기록 대상.
