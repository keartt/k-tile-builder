# k_tile_builder — 변경 이력

하네스 기반 작업(스킬 `cesium-tile-builder` / `tileset-schema` 트리거 시)의 변경 내역을 누적 기록.
신규 행은 **최하단에 추가**, ID는 단조 증가(`H{NNN}`).

기록 절차는 `.claude/skills/cesium-tile-builder/SKILL.md` 와 `.claude/skills/tileset-schema/SKILL.md` 참조.

| ID   | 날짜       | 변경 내용 | 대상 | 사유 | Git Commit |
|------|------------|----------|------|------|------------|
| H001 | 2026-05-18 | 초기 구성 (에이전트 5인 + 스킬 7개) | 전체 | PRD.md 기반 신규 구축 | - |
| H002 | 2026-05-18 | postgres-ktile MCP 등록 (k_tile_user/k_tile) | .mcp + infra-setup + 3dtiles-pg2b3dm | DB 접속 정보를 MCP와 일치시켜 단일 진실 유지 | - |
| H003 | 2026-05-18 | 실행 정책 확정: DB는 로컬 PostgreSQL(Docker X), Python은 conda env `k_tile_builder`, Node는 시스템 nodejs, 외부 빌드 도구만 일회성 Docker. 시동은 수동(3-terminal). | infra-engineer, infra-setup, tile-pipeline-builder + pg2b3dm reference | 사용자 결정 — docker-compose 폐기, host.docker.internal로 통일 | - |
| H004 | 2026-05-18 | PRD.md §4 컴포넌트 다이어그램/기술 스택/실행 방식 갱신, §4.4 시동 절차 추가, §8 Phase 1 단계 갱신, §10.2 가정 보강, §11 미정 항목 4건 결정 처리 | PRD.md | 하네스와 PRD 정합성 유지 | - |
| H005 | 2026-05-18 | Phase 1 실행 완료 (3명 병렬 + 메인 머지 패턴). 산출물: backend/, frontend/, environment.yml, scripts/health.sh, alembic 초기 마이그레이션 적용. 통합 테스트 2/2, /health/api 모두 통과. | backend/, frontend/, tests/, _workspace/ | PRD Phase 1 구현 | - |
| H006 | 2026-05-18 | 오케스트레이터 Phase 1 섹션 갱신: 팀 구성 2→3명, 실증된 디스패치 패턴(general-purpose + 정의 파일 read), 메인이 환경 구축 명령 실행, GeoAlchemy2 spatial index 충돌 해결법 명시 | cesium-tile-builder/SKILL.md | Phase 1 실행 경험 반영 (하네스 진화 7-2) | - |
| H007 | 2026-05-18 | PRD §4.2에 FastAPI 채택 근거 명시 (Python worker와의 단일 프로세스 모델 + 공간정보 생태계) | PRD.md | 사용자 질의 — 선택 근거가 문서화되지 않았던 점 보완 | - |
| H008 | 2026-05-18 | Frontend TypeScript 제거 → JavaScript 전용으로 전환 (`.jsx`/`.js`만, `.tsx`/`.ts` 금지). PRD §4.2, 오케스트레이터 SKILL.md, frontend-engineer.md, `_workspace/frontend_pages.md` 동기화 | frontend/, PRD.md, .claude/skills/cesium-tile-builder, .claude/agents/frontend-engineer.md, _workspace/ | 사용자 결정 — Phase 2 진입 전 단순화 | - |
| H009 | 2026-05-18 | Phase 2 실행 완료 (WMTS 파이프라인 + 업로드 + Cesium 뷰어). 산출물: `backend/services/{upload,crs_detect,queue}.py`, `worker/` 신규 패키지(runner/wmts/metadata), frontend `components/`+`hooks/`+동작화된 Upload/Viewer. E2E 통과 (upload→build→/tiles 응답). | backend/, worker/, frontend/, tests/fixtures/wmts/, _workspace/ | PRD Phase 2 구현 | - |
| H010 | 2026-05-18 | gdal 이미지 레지스트리 변경 — `docker.io/osgeo/gdal`은 3.6.3까지만 제공, 3.8.x부터 `ghcr.io/osgeo/gdal`. pull 후 `docker tag`로 짧은 이름 alias하는 패턴 채택. | _workspace/infra_tool_invocations.md | docker.io 풀 실패 → ghcr 전환 | - |
| H011 | 2026-05-18 | WMTS bbox 추출 P0 fix — `tilemapresource.xml`의 `<SRS>EPSG:3857</SRS>` 라벨은 misleading(값은 실제로 degrees). `worker/metadata.py`에서 값 크기를 1차 기준으로 사용해 잘못된 3857→4326 변환을 차단. | worker/metadata.py, _workspace/99_phase2_report.md §2 | Phase 2 머지 단계 smoke test에서 발견 | - |
| H012 | 2026-05-18 | `worker/wmts.py` `--s_srs` 전달 누락 수정 + 자주 발생하는 `unknown SRS`/`no georeference` 케이스를 사용자 친화적 메시지로 매핑. | worker/wmts.py | 사용자 테스트 빌드 `gdal2tiles exited with code 2` 보고 → 디버깅 결과 `source_crs` 미전달 + 입력 TIFF georef 미내장 두 가지 원인 노출 | - |
| H013 | 2026-05-18 | **WMTS 파이프라인 진행 보류**. 워커 본체(gdal2tiles + `--s_srs`)는 합성 GeoTIFF로 E2E 통과 확인 완료. 보류 사유: 주 데이터 소스인 국토지리정보원 정사영상은 GeoTIFF 태그 없이 배포되고 georef 정보가 별도 한국식 XML(`<정사영상메타데이터>` 스키마, 도엽번호 + EPSG:5186 + 0.25m GSD)로만 제공됨. 자동 변환을 위해선 ① XML 파서, ② 도엽번호→bbox(EPSG:5186) 격자 공식, ③ 업로드 폼의 멀티파일/zip 수용, ④ 워커 진입 직전 `gdal_translate -a_srs/-a_ullr`로 in‑place georef 보정 — 4가지 보강이 필요해 한 phase 분량. 재개 트리거는 §11 신규 항목 참고. | PRD.md §8 Phase 2 / §11, CLAUDE.md | 사용자 결정 — 실제 데이터 적합성 확인을 다음 사이클로 미루고 Terrain/3DTiles로 가시성 확보 | - |
| H014 | 2026-05-18 | Phase 3 실행 완료 (Terrain 파이프라인). 산출물: `worker/terrain.py` 신규(2-pass ctb-tile), `worker/metadata.py` `extract_terrain_metadata` + `bbox_from_geotiff` (Phase 4/5 재사용 예정), `CesiumViewer.jsx` terrain 분기 (`CesiumTerrainProvider.fromUrl` + isDestroyed 가드 then/catch), `backend/main.py` `.terrain` MIME 등록, fixture `sample_dem.tif` (256×256 EPSG:4326), 통합 테스트 7개 추가(총 9/9). | worker/, frontend/, backend/, tests/, _workspace/ | PRD Phase 3 구현 | - |
| H015 | 2026-05-18 | ctb-tile `layer.json bounds` P0 트랩 — `bounds` 값이 DEM 영역이 아닌 **TMS 루트** `[0,-90,180,90]` 로 항상 채워짐. `worker/metadata.bbox_from_geotiff(source)` 로 원천 GeoTIFF geotransform+SRS 에서 직접 4326 bbox 산출, terrain build_result 의 1차 source 로 사용. 회귀 방지 테스트 `test_terrain_bbox_reflects_source_extent` 가 TMS 루트 sentinel 차단. | worker/terrain.py, worker/metadata.py, tests/ | infra-engineer smoke test 단계 발견 | - |
| H016 | 2026-05-18 | Phase 3 QA fix 2건: (a) `.terrain` MIME `text/plain` → `application/octet-stream` 명시 등록 (이중 gzip 위험 차단), (b) `CesiumViewer.jsx` 의 `.catch` 핸들러에 `isDestroyed` 가드 추가 (StrictMode 더블 마운트 안전). | backend/main.py, frontend/src/components/CesiumViewer.jsx, tests/integration/test_terrain_pipeline.py | qa-engineer Note P2/P3 발견 → 즉시 반영 | - |
| H017 | 2026-05-18 | 참조 문서 `.claude/skills/tile-pipeline-builder/references/terrain.md` 의 `-N` 설명 오류 확인(실제는 "Write Oct-Encoded Per-Vertex Normals", 문서에는 "빈 타일 skip"). `_workspace/infra_tool_invocations.md` §2 는 정정 완료. references 파일 자체 정정은 후속 작업. | _workspace/infra_tool_invocations.md (정정 완료), references/terrain.md (후속) | infra-engineer 실측 발견 | - |
| H018 | 2026-05-18 | terrain P0 bug fix — `tumgis/ctb-quantized-mesh` 이미지가 `-f Mesh` 로 quantized-mesh 타일을 만들면서도 `layer.json` 에는 `format: "heightmap-1.0"`, `schema` 오타, `extensions` 누락 상태로 기록 → Cesium 이 `.terrain` 바이트를 65×65 heightmap 으로 해석하다 `RangeError: Invalid typed array length: 4225` 로 검은 화면. `worker/terrain.py` 의 pass-2 직후 `_patch_layer_json` 후처리 추가: format→`quantized-mesh-1.0`, schema→`scheme`, extensions에 `octvertexnormals` (`-N` 사용). 회귀 테스트 `test_terrain_layer_json_patched_for_cesium` 가 차단. 기존 빌드 산출물 1건(`835a7b85...`) 재빌드 완료. | worker/terrain.py, tests/integration/test_terrain_pipeline.py | 사용자 브라우저 콘솔 에러 보고 | - |
| H019 | 2026-05-18 | Cesium Viewer InfoBox/SelectionIndicator 비활성화 — `infoBox: false, selectionIndicator: false`. 사유: sandbox iframe(`allow-scripts` 누락) 에 Cesium 이 내부 스타일 주입을 시도해 "Blocked script execution in 'about:blank'" 콘솔 경고가 일관되게 발생. WMTS/Terrain 뷰어는 피처 선택이 필요 없음. Phase 4 (3D Tiles 피처 클릭) 진입 시 재고. | frontend/src/components/CesiumViewer.jsx | 사용자 콘솔 경고 보고 | - |
| H020 | 2026-05-18 | terrain P0 bug fix 2탄 — `ctb-tile -C` 산출 `.terrain` 파일이 디스크에 gzip 압축 상태로 저장되는데 기본 `StaticFiles` 가 `Content-Encoding: gzip` 헤더를 부착하지 않아 브라우저가 raw gzip 바이트를 Cesium 으로 전달 → `RangeError: Invalid typed array length: 2017542741` (vertexCount 잘못 읽음) 검은 화면. `backend/main.py` 에 `TileStaticFiles(StaticFiles)` 서브클래스 신설 — `.terrain` 응답에만 `content-encoding: gzip` 부착. 디스크는 압축 상태 유지(용량 절감). 회귀 테스트 `test_terrain_static_serving_tile` 가 헤더+on-disk gzip magic+디코드된 본문 사이즈를 3중 검증. | backend/main.py, tests/integration/test_terrain_pipeline.py | 사용자 보고 "Invalid typed array length: 2017542741" | - |
| H021 | 2026-05-18 | 이력 기록 체계 전환: `HISTORY.md` 신설(`H001~H020` 마이그레이션 + `ID`/`Git Commit` 컬럼 추가), `CLAUDE.md` 변경 이력 테이블 제거 후 포인터화. `cesium-tile-builder/SKILL.md` 에 "커밋 + 이력 기록 절차" 섹션 + Phase 0 git 점검 단계 추가, `tileset-schema/SKILL.md` §8 갱신. 동일 커밋에서 `git init -b main` + baseline commit(77 files) 완료. | HISTORY.md, CLAUDE.md, .claude/skills/cesium-tile-builder/SKILL.md, .claude/skills/tileset-schema/SKILL.md, .git/ (신규) | 사용자 요청 — 이력을 CLAUDE.md 밖으로 분리 + git 기반 추적 도입 | c5c0f75 |
| H022 | 2026-05-18 | Phase 4 실행 완료 (3DTiles-mago 파이프라인). 산출물: `worker/mago.py` 신규(`build_mago` + 11종 inputType 자동 감지 + JAVA OOM 옵션 + 친화적 에러 매핑), `worker/metadata.extract_3dtiles_metadata` (region radians→degrees + children 재귀 union), `worker/runner.py` 3dtiles_mago 분기 연결, `backend/services/upload.py` ZIP 자동 해제(path traversal 5중 방어 + 우선순위 기반 primary 파일 선택 — SHP 사이드카 대응), `backend/main.py` `.glb` MIME 명시(QA P1 fix), `frontend/src/components/CesiumViewer.jsx` 3DTiles 분기(`Cesium3DTileset.fromUrl` + zoomTo), fixture `sample_buildings.geojson` (4 폴리곤 EPSG:4326), 통합/단위 테스트 6개 추가(총 16/16). infra 실측 4가지(multi-arch 이미지 → `--platform` 제거, mount `:ro` 제거, `-tilesVersion 1.0 -outputType b3dm` 명시, inputType enum 정정) 반영. QA: P0 0건, P1 1건(즉시 fix), P2 2건(Phase 6 보류). | worker/mago.py, worker/metadata.py, worker/runner.py, backend/services/upload.py, backend/main.py, frontend/src/components/CesiumViewer.jsx, tests/fixtures/3dtiles_mago/, tests/integration/test_{mago_pipeline,upload_zip}.py, _workspace/ | PRD Phase 4 구현 | (commit pending) |

---

## 신규 행 추가 규칙

1. **ID 부여**: 직전 행의 ID + 1. 형식 `H{NNN}` (zero-pad 3자리). 빈 ID 재사용 금지.
2. **날짜**: 작업 완료일(ISO `YYYY-MM-DD`).
3. **변경 내용 / 대상 / 사유**: 기존 행과 동일 톤. 1줄 요약 + 핵심 파일/모듈 명시.
4. **Git Commit**:
   - 본 행에 해당하는 작업을 로컬 git에 `git commit` 한 뒤 short SHA(7자리) 기록.
   - 작업이 여러 커밋에 걸치면 마지막(merge) 커밋 SHA. 예: `a1b2c3d`
   - git 미초기화 / 의도적으로 커밋 안 한 행은 `-`.
5. **추가 직후** 작업 종료 보고에 `HISTORY.md H{NNN}` 와 commit SHA를 함께 인용.
