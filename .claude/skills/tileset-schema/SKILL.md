---
name: tileset-schema
description: Cesium 타일 빌드 서비스의 공통 데이터 스키마와 명명 규약을 정의. 타일셋 메타데이터 구조, tile_type/status enum, 파일 시스템 레이아웃, API 응답 형식, DB 컬럼명을 다룰 때 반드시 이 스킬을 사용하라. tilesets/build_jobs/buildings_3d 테이블이나 /api/tilesets 응답을 만들거나 수정할 때, 산출물 경로 규약(storage/tiles/{id}/...)을 결정할 때, 백엔드와 프론트엔드 사이의 contract를 협의할 때 트리거된다.
---

# Tileset Schema (공통 데이터 스키마)

모든 에이전트가 공유하는 단일 진실(source of truth). 백엔드 모델, 프론트엔드 타입, worker 입출력, QA 검증이 모두 이 스키마를 따른다.

## 1. Enum

### `tile_type`
| 값 | 의미 | 외부 도구 |
|---|---|---|
| `wmts` | 래스터 2D 타일 | gdal2tiles.py |
| `terrain` | 지형 3D 타일 (quantized-mesh) | cesium-terrain-builder |
| `3dtiles_mago` | 3D Tiles (mago 경로) | mago-3d-tiler |
| `3dtiles_pg2b3dm` | 3D Tiles (PostGIS 경유) | pg2b3dm |

문자열 비교는 정확히 위 값 사용. 변형 금지(`3d-tiles-mago` X).

### `status`
| 값 | 의미 |
|---|---|
| `pending` | 업로드 완료, 빌드 대기 중 |
| `building` | worker 실행 중 |
| `done` | 빌드 성공, 뷰어 로드 가능 |
| `failed` | 빌드 실패, error_message 참조 |

## 2. 메인 테이블: `tilesets`

```sql
CREATE TABLE tilesets (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL,
  description TEXT,
  tile_type TEXT NOT NULL,                  -- enum 위 참조
  status TEXT NOT NULL DEFAULT 'pending',   -- enum 위 참조
  source_file_path TEXT,                    -- storage/sources/{id}/{original_name}
  source_crs TEXT,                          -- 'EPSG:5186' 형식
  output_crs TEXT DEFAULT 'EPSG:4326',
  output_path TEXT,                         -- storage/tiles/{id}/
  bbox GEOMETRY(Polygon, 4326),             -- PostGIS, 빌드 완료 후 채움
  zoom_min INT,
  zoom_max INT,
  created_at TIMESTAMP DEFAULT now(),
  updated_at TIMESTAMP DEFAULT now(),
  error_message TEXT
);
```

## 3. API 응답 형식

**필드명은 snake_case** (FastAPI 기본). 프론트엔드는 그대로 사용하거나 클라이언트에서 일관되게 변환.

`GET /api/tilesets/{id}` 응답 예시:
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "name": "서울_정사영상_2024",
  "description": "국토지리정보원 샘플",
  "tile_type": "wmts",
  "status": "done",
  "source_crs": "EPSG:5186",
  "output_crs": "EPSG:4326",
  "bbox": {
    "type": "Polygon",
    "coordinates": [[[126.9,37.5],[127.0,37.5],[127.0,37.6],[126.9,37.6],[126.9,37.5]]]
  },
  "zoom_min": 8,
  "zoom_max": 18,
  "created_at": "2026-05-18T10:00:00Z",
  "updated_at": "2026-05-18T10:15:00Z",
  "error_message": null,
  "viewer_url_template": "/tiles/{id}/{z}/{x}/{y}.png"
}
```

- 시간: ISO 8601 UTC (`Z` 접미사)
- bbox: GeoJSON Polygon (Cesium에서 바로 사용 가능)
- `viewer_url_template`: tile_type별 진입 URL (아래 참조)

## 4. tile_type별 뷰어 진입 URL

백엔드 응답의 `viewer_url_template` 또는 프론트에서 합성:

| tile_type | URL 패턴 | Cesium API |
|---|---|---|
| `wmts` | `/tiles/{id}/{z}/{x}/{y}.png` | `UrlTemplateImageryProvider` |
| `terrain` | `/tiles/{id}` (layer.json 자동 탐색) | `CesiumTerrainProvider` |
| `3dtiles_mago` | `/tiles/{id}/tileset.json` | `Cesium3DTileset` |
| `3dtiles_pg2b3dm` | `/tiles/{id}/tileset.json` | `Cesium3DTileset` |

## 5. 파일 시스템 레이아웃

```
storage/
├── sources/
│   └── {tileset_id}/
│       └── {original_filename}       # 원천 파일 (GeoTIFF, SHP+사이드카, glTF 등)
└── tiles/
    └── {tileset_id}/                  # output_path
        ├── (wmts) {z}/{x}/{y}.png + tilemapresource.xml
        ├── (terrain) layer.json + {z}/{x}/{y}.terrain
        └── (3dtiles) tileset.json + content/*.b3dm
```

원천이 SHP인 경우 `.shp`, `.shx`, `.dbf`, `.prj` 사이드카 파일을 모두 함께 저장.

## 6. 작업 큐 메시지 (Worker 호출 인자)

백엔드 → worker 호출 시 표준 시그니처:

```python
def build_tile(
    tileset_id: UUID,
    tile_type: str,             # enum
    source_file_path: str,      # 절대 경로 권장
    output_path: str,           # 절대 경로
    source_crs: str,            # 'EPSG:5186'
    output_crs: str = 'EPSG:4326',
    params: dict = None,        # tile_type별 추가 파라미터
) -> BuildResult
```

`BuildResult`:
```python
{
  "status": "done" | "failed",
  "bbox": {"type": "Polygon", "coordinates": [...]} | None,
  "zoom_min": int | None,
  "zoom_max": int | None,
  "log": str,                   # subprocess stdout/stderr 합본 (최근 N줄)
  "error_message": str | None,
}
```

## 7. 명명 컨벤션 요약

| 항목 | 규약 |
|---|---|
| DB 컬럼 | `snake_case` |
| Python 변수/함수 | `snake_case` |
| JavaScript 변수/함수 (frontend) | `camelCase`. **API 응답 객체는 snake_case 그대로 유지** (mismatch 방지). 언어는 JS 전용 — TypeScript 사용 금지. |
| URL 경로 | `kebab-case` 또는 `snake_case` (PRD 기준 `snake_case` 유지) |
| 파일/디렉토리 | `snake_case` |
| Cesium 컴포넌트 | `PascalCase` (예: `TilesetViewer`) |
| 좌표계 | `EPSG:NNNN` 형식 문자열 |

## 8. 변경 절차

이 스키마를 변경해야 하면:
1. 변경 제안을 `_workspace/schema_proposal_{topic}.md`에 작성
2. 영향받는 에이전트(backend/frontend/worker/QA)에게 SendMessage로 통지
3. 합의 후 이 SKILL.md를 업데이트
4. `cesium-tile-builder` 스킬의 [`커밋 + 이력 기록 절차`](../cesium-tile-builder/SKILL.md#커밋--이력-기록-절차-모든-phase--후속-작업-공통) 에 따라 `HISTORY.md` 신규 행(`H{NNN}`) + git commit SHA 를 기록 (CLAUDE.md 본문에는 더 이상 기록하지 않음)
