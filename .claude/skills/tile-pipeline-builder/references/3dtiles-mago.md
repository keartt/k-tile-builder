# 3D Tiles 파이프라인 — mago-3d-tiler

## 입력 (다양)
- **IFC** (BIM 모델)
- **glTF / GLB**
- **COLLADA (DAE)**
- **3DS, OBJ**
- **CityGML** (LOD1~LOD2)
- **KML + COLLADA**
- **SHP + 높이 속성** (LOD1 박스, 가장 일반적인 한국 사용 사례)
- **GeoJSON + 높이 속성**

## 도구
- `gaia3d/mago-3d-tiler` Docker 이미지 (Java 17 jar 래퍼)
- 라이선스: Apache 2.0 (PRD 11번 미정 항목 — 사용 전 최종 확인)

## 핵심 명령

```bash
# SHP + 높이 → LOD1 박스
java -jar mago-3d-tiler.jar \
  -input /data/src \
  -inputType shp \
  -output /data/out \
  -crs 5186 \
  -heightColumn HEIGHT \
  -altitudeColumn ALT
```

Docker 이미지의 경우 entrypoint가 jar 실행이므로 args만 전달:
```bash
docker run --rm gaia3d/mago-3d-tiler:latest \
  -input /data/src -inputType shp -output /data/out -crs 5186 -heightColumn HEIGHT
```

## 입력 타입별 옵션

| inputType | 옵션 | 비고 |
|---|---|---|
| `shp` | `-heightColumn`, `-altitudeColumn` | SHP는 보통 LOD1 |
| `geojson` | `-heightColumn` | 동일 |
| `3ds`, `obj`, `dae`, `gltf`, `glb`, `ifc`, `citygml` | 좌표/높이 옵션 불필요 (지오메트리 자체에 포함) | - |

## Docker 호출

```python
def build_3dtiles_mago(tileset_id, source_file_path, output_path, source_crs, output_crs, params=None):
    params = params or {}
    input_type = params.get("input_type") or _detect_input_type(source_file_path)
    source_dir = os.path.dirname(source_file_path)

    args = [
        "-input", "/data/src",
        "-output", "/data/out",
        "-inputType", input_type,
        "-crs", source_crs.replace("EPSG:", ""),
    ]
    if input_type in ("shp", "geojson"):
        height_col = params.get("height_column", "HEIGHT")
        args += ["-heightColumn", height_col]
        if "altitude_column" in params:
            args += ["-altitudeColumn", params["altitude_column"]]

    rc, log = run_docker(
        image="gaia3d/mago-3d-tiler:latest",
        args=args,
        volumes={source_dir: "/data/src", output_path: "/data/out"},
        timeout=3600,
    )
    if rc != 0:
        return BuildResult(status="failed", log=log)

    meta = extract_3dtiles_metadata(output_path)
    return BuildResult(status="done", log=log, **meta)

def _detect_input_type(path):
    ext = os.path.splitext(path)[1].lower()
    return {
        ".shp": "shp", ".geojson": "geojson", ".json": "geojson",
        ".gltf": "gltf", ".glb": "glb", ".dae": "dae",
        ".3ds": "3ds", ".obj": "obj", ".ifc": "ifc",
        ".gml": "citygml", ".xml": "citygml",
    }.get(ext, "shp")
```

## SHP 입력 처리 (사이드카 파일)

SHP는 `.shp`, `.shx`, `.dbf`, `.prj`, `.cpg` 5개 파일이 같은 디렉토리에 있어야 함. 업로드 시 백엔드가 ZIP을 풀어 동일 basename으로 저장하도록 협의.

## 산출물 구조

```
output_path/
├── tileset.json                # 루트 메타데이터, Cesium 진입점
└── data/
    └── *.b3dm                  # 배치 3D 모델 (LOD1 박스)
```

## 메타데이터 추출

```python
def extract_3dtiles_metadata(output_path):
    with open(os.path.join(output_path, "tileset.json")) as f:
        ts = json.load(f)
    bv = ts["root"]["boundingVolume"]
    if "region" in bv:
        # [west, south, east, north, minHeight, maxHeight] (radians for lat/lon)
        import math
        w, s, e, n, _, _ = bv["region"]
        coords = [[math.degrees(w), math.degrees(s)],
                  [math.degrees(e), math.degrees(s)],
                  [math.degrees(e), math.degrees(n)],
                  [math.degrees(w), math.degrees(n)],
                  [math.degrees(w), math.degrees(s)]]
        bbox = {"type": "Polygon", "coordinates": [coords]}
    elif "box" in bv:
        # box는 ECEF 중심+축. 4326 변환 별도 필요 — TODO 또는 사용자 노출
        bbox = None
    else:
        bbox = None
    return {"bbox": bbox, "zoom_min": None, "zoom_max": None}
```

3D Tiles는 zoom 개념이 없음. zoom_min/max는 NULL.

## Cesium 사용

```javascript
const tileset = await Cesium.Cesium3DTileset.fromUrl(
  `/tiles/${tilesetId}/tileset.json`
);
viewer.scene.primitives.add(tileset);
await viewer.zoomTo(tileset);
```

## 검증

1. `tileset.json` 존재 + 유효한 JSON + `root.boundingVolume` 존재
2. `data/*.b3dm` 파일 1개 이상 존재
3. tileset.json이 참조하는 모든 content URI가 실제 파일로 존재
4. Cesium 뷰어에서 zoomTo 후 박스/건물 렌더링 확인

## 흔한 문제

- **건물이 지하로 들어감** → altitudeColumn 미지정 또는 잘못된 컬럼. 지표면 고도 보정 필요.
- **건물이 띄워져 있음** → 동일 사유 반대. 0으로 가정한 절대 고도가 실제는 100m라 100m 띄움.
- **mago jar OutOfMemory** → Docker run에 `-e JAVA_TOOL_OPTIONS="-Xmx4g"` 추가.
- **CityGML 처리 실패** → LOD2 이상은 PRD out-of-scope. LOD1 SHP 경로 권장.
- **좌표가 엉뚱한 곳** → -crs 옵션 누락 또는 SHP의 .prj와 충돌. .prj 우선시되는 경우 있으니 양쪽 확인.
