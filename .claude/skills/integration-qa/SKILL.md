---
name: integration-qa
description: Cesium 타일 빌드 서비스의 통합 정합성 검증. 각 파이프라인(WMTS/Terrain/3DTiles-mago/3DTiles-pg2b3dm) 완성 직후 점진적으로 실행하여 경계면 버그(API↔Worker 산출물↔Frontend 로딩 shape 불일치, 좌표계 변환 오류, 산출물 파일 구조 누락, CORS, MIME)를 탐지. pytest 통합 테스트 작성, 샘플 데이터 검증, 버그 보고서 작성 시 반드시 사용. tests/integration/, _workspace/qa_findings_*.md 작업 시 트리거된다.
---

# Integration QA

검증은 "파일이 있다"가 아니라 **"양쪽이 일치한다"**이다.

## 1. 핵심 원칙: 경계면 교차 비교

세 경계면에 집중한다:

### 경계면 A: API ↔ Worker
- 백엔드가 worker에게 넘긴 `(source_path, output_path, source_crs, output_crs)`와 실제 worker 산출물 위치가 일치하는가
- worker의 BuildResult로 백엔드가 업데이트한 `tilesets.bbox/zoom_min/zoom_max`가 실제 산출물 메타데이터와 정확히 일치하는가
- 좌표계 변환: source_crs 입력 → output_crs 결과가 sanity check 통과하는가 (서울 시청, 부산역 등 알려진 좌표)

### 경계면 B: API ↔ Frontend
- 백엔드 응답 JSON의 모든 필드를 프론트 타입(`Tileset`)이 정확히 정의하는가
- snake_case 일관성 (필드명에 임의의 camelCase 변환 없는지)
- 폴링 응답 `status` 값이 프론트 `TilesetStatus` 유니온과 정확히 매칭
- 날짜 포맷 (ISO 8601 + Z)
- null 가능 필드 (`bbox`, `zoom_min` 등) 처리

### 경계면 C: Worker 산출물 ↔ Frontend 정적 로드
- 각 tile_type 엔트리 파일이 `/tiles/{id}/...`에서 200 OK
- WMTS 샘플 타일 `/tiles/{id}/{zoom_min}/0/0.png` 응답 확인
- Terrain `/tiles/{id}/layer.json` 응답 확인, content-type 적절
- 3D Tiles `/tiles/{id}/tileset.json` + 참조 b3dm 파일 모두 응답
- CORS 헤더 (`Access-Control-Allow-Origin`)
- MIME 타입 (`.b3dm` → `application/octet-stream`)

## 2. 점진적 실행

PRD Phase 순서대로 각 파이프라인 완성 직후 즉시 검증:

| Phase | 검증 시점 |
|---|---|
| Phase 2 (WMTS) | WMTS 빌드 성공 직후 → A/B/C 모두 검증 |
| Phase 3 (Terrain) | Terrain 빌드 성공 직후 → A/B/C 검증 (B는 회귀만) |
| Phase 4 (3DTiles-mago) | 동일 |
| Phase 5 (3DTiles-pg2b3dm) | 동일 + DB 정합성(buildings_3d 테이블) 추가 |
| Phase 6 | 4개 파이프라인 회귀 일괄 + 새 사용자 시나리오 |

각 Phase 종료 시 `_workspace/qa_findings_phase{N}.md` 작성. 결과는 buggy 에이전트에게 SendMessage로 즉시 전달.

## 3. 샘플 데이터

PRD 9.1 명시. 가용성 떨어지면 대체:

| tile_type | 권장 샘플 | 대체 |
|---|---|---|
| `wmts` | 국토지리정보원 정사영상 샘플 | Natural Earth 공개 GeoTIFF |
| `terrain` | SRTM 30m 한반도 부분 | OpenTopography 공개 DEM |
| `3dtiles_mago` | 서울시 건물 SHP + 높이 | OSM 건물 → SHP 변환 |
| `3dtiles_pg2b3dm` | 동일 SHP 재사용 (mago와 비교) | 동일 |

샘플 데이터 경로: `tests/fixtures/{wmts,terrain,buildings}/...`

## 4. pytest 통합 테스트 골격

```python
# tests/integration/conftest.py
import pytest
from fastapi.testclient import TestClient

@pytest.fixture(scope="session")
def client():
    from backend.main import app
    return TestClient(app)

@pytest.fixture
def upload_wmts(client):
    def _upload():
        with open("tests/fixtures/wmts/sample.tif", "rb") as f:
            r = client.post(
                "/api/tilesets/upload",
                files={"file": ("sample.tif", f, "image/tiff")},
                data={
                    "name": "qa_wmts", "tile_type": "wmts",
                    "source_crs": "EPSG:4326",
                },
            )
        assert r.status_code == 202
        return r.json()
    return _upload
```

```python
# tests/integration/test_wmts_pipeline.py
import time, json, os

def test_wmts_end_to_end(client, upload_wmts):
    # 경계면 A: 업로드 → 빌드 완료까지
    tileset = upload_wmts()
    tid = tileset["id"]

    # 폴링
    for _ in range(60):
        s = client.get(f"/api/tilesets/{tid}/status").json()
        if s["status"] in ("done", "failed"): break
        time.sleep(2)
    assert s["status"] == "done", f"빌드 실패: {s}"

    full = client.get(f"/api/tilesets/{tid}").json()

    # 경계면 A 검증: DB값 vs 실제 산출물
    output_dir = full["output_path"]
    assert os.path.exists(os.path.join(output_dir, "tilemapresource.xml"))
    # tilemapresource.xml 직접 파싱하여 full["bbox"]와 비교
    from worker.metadata import extract_wmts_metadata
    actual = extract_wmts_metadata(output_dir)
    assert full["zoom_min"] == actual["zoom_min"]
    assert full["zoom_max"] == actual["zoom_max"]
    # bbox 비교 (소수점 6자리)
    assert _bbox_close(full["bbox"], actual["bbox"], tol=1e-6)

    # 경계면 B 검증: API 응답 shape
    REQUIRED_FIELDS = {"id", "name", "tile_type", "status", "bbox",
                       "zoom_min", "zoom_max", "created_at", "updated_at",
                       "viewer_url_template"}
    assert REQUIRED_FIELDS.issubset(full.keys()), f"누락: {REQUIRED_FIELDS - full.keys()}"
    assert full["tile_type"] == "wmts"

    # 경계면 C 검증: 정적 서빙
    r = client.get(f"/tiles/{tid}/{full['zoom_min']}/0/0.png")
    assert r.status_code == 200, "최저 zoom 타일 접근 실패"
    # CORS 헤더 (allowed origin 설정에서)
    r2 = client.get(f"/tiles/{tid}/{full['zoom_min']}/0/0.png",
                    headers={"Origin": "http://localhost:3000"})
    assert r2.headers.get("access-control-allow-origin"), "CORS 헤더 누락"
```

각 tile_type별로 유사한 테스트 작성. 공통 검증은 헬퍼로 추출.

## 5. Frontend ↔ API 정합성 검증

Frontend는 JavaScript 전용이므로 컴파일타임 타입 체크가 없다. 정적/런타임 양쪽으로 검증한다 — `vite build` 통과(import 그래프 무결성) + `_workspace/backend_api_contract.md`의 키 집합과 실제 API 응답을 비교하는 스크립트:

```python
# tests/integration/test_schema_alignment.py
def test_api_response_matches_frontend_types(client, upload_wmts):
    tileset = upload_wmts()
    # 프론트가 의존하는 키 집합 — _workspace/backend_api_contract.md를 단일 진실로 미러
    FRONTEND_KEYS = {
        "id", "name", "description", "tile_type", "status",
        "source_crs", "output_crs", "bbox", "zoom_min", "zoom_max",
        "created_at", "updated_at", "error_message", "viewer_url_template",
    }
    assert set(tileset.keys()) == FRONTEND_KEYS, \
        f"shape mismatch — API: {tileset.keys()}, FE: {FRONTEND_KEYS}"
```

## 6. 좌표계 변환 sanity check

```python
def test_korean_crs_conversion():
    """EPSG:5186 (중부원점) → EPSG:4326 변환의 알려진 좌표 검증."""
    from pyproj import Transformer
    t = Transformer.from_crs("EPSG:5186", "EPSG:4326", always_xy=True)
    # 서울 시청 5186 좌표 (대략)
    lon, lat = t.transform(199955, 552097)
    assert 126.97 < lon < 126.99
    assert 37.56 < lat < 37.58
```

worker가 GDAL/pyproj 사용하므로 양쪽 결과가 일치하는지도 별도 확인.

## 7. 버그 보고서 형식

`_workspace/qa_findings_phase{N}.md`:

```markdown
# QA Findings — Phase N

## Bug 1: WMTS 빌드 후 bbox가 NULL로 저장됨
- **경계면**: A (API ↔ Worker)
- **재현**:
  1. `POST /api/tilesets/upload` with sample.tif (EPSG:4326)
  2. 빌드 완료 후 `GET /api/tilesets/{id}` 호출
  3. 응답의 `bbox` 필드가 null
- **기대**: tilemapresource.xml의 BoundingBox에서 추출한 GeoJSON
- **실제**: null
- **원인 추정**: worker가 metadata 추출은 하지만 백엔드가 DB 업데이트에서 bbox 컬럼을 누락
- **책임자**: backend-engineer
- **우선순위**: P0 (뷰어 zoom-to 동작 안 함)
```

## 8. 회귀 방지

각 버그 fix 후 동일 테스트를 회귀 스위트에 영구 포함. 새 파이프라인 추가 시 전체 회귀 실행.

## 9. CORS 빠른 진단

```bash
curl -i -H "Origin: http://localhost:3000" http://localhost:8000/tiles/{id}/0/0/0.png
# Access-Control-Allow-Origin 헤더 확인
```

CORS 누락 시 Cesium은 콘솔에 "CORS error" 출력 후 타일 미로드. infra-engineer 또는 backend-engineer에게 통지.

## 10. 검증 자체의 검증

검증 스크립트 자체에 버그가 있을 수 있다. 처음 작성 시 일부러 알려진 버그(예: 실수로 tile_type을 "wmts " 공백 포함)를 만들어 테스트가 잡아내는지 확인.
