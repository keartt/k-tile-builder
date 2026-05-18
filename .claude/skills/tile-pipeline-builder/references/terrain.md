# Terrain 파이프라인 (cesium-terrain-builder)

## 입력
- DEM GeoTIFF (단일 밴드, 고도값)
- 좌표계 부여 필수 (4326 또는 변환 가능)
- 해상도: 5m / 30m / 90m
- 예시: 국토지리정보원 5m DEM, SRTM 30m

## 도구
- `tumgis/ctb-quantized-mesh` Docker 이미지 (cesium-terrain-builder + 의존성)
- 출력 형식: quantized-mesh (Cesium `CesiumTerrainProvider` 호환)

## 핵심 명령

```bash
# 1단계: tile 생성
ctb-tile \
  -f Mesh \                    # 형식: quantized-mesh
  -C \                         # 압축
  -N \                         # 빈 타일 생략
  -o /data/out \
  /data/src/dem.tif

# 2단계: layer.json 생성 (Cesium이 메타데이터로 사용)
ctb-tile -l -o /data/out /data/src/dem.tif
```

두 단계는 반드시 순서대로. `layer.json`이 없으면 Cesium이 로드 못 함.

## Docker 호출

```python
def build_terrain(tileset_id, source_file_path, output_path, source_crs, output_crs, params=None):
    # 1. 좌표계가 4326이 아니면 변환 (ctb는 4326 입력이 가장 안정적)
    src = ensure_crs(source_file_path, "EPSG:4326")
    source_dir = os.path.dirname(src)
    source_file = os.path.basename(src)

    # 2. 타일 생성
    rc, log1 = run_docker(
        image="tumgis/ctb-quantized-mesh",
        args=["ctb-tile", "-f", "Mesh", "-C", "-N",
              "-o", "/data/out", f"/data/src/{source_file}"],
        volumes={source_dir: "/data/src", output_path: "/data/out"},
        timeout=7200,  # 2시간
    )
    if rc != 0:
        return BuildResult(status="failed", log=log1)

    # 3. layer.json 생성
    rc, log2 = run_docker(
        image="tumgis/ctb-quantized-mesh",
        args=["ctb-tile", "-l", "-o", "/data/out", f"/data/src/{source_file}"],
        volumes={source_dir: "/data/src", output_path: "/data/out"},
        timeout=300,
    )
    log = log1 + "\n" + log2
    if rc != 0:
        return BuildResult(status="failed", log=log)

    meta = extract_terrain_metadata(output_path)
    return BuildResult(status="done", log=log, **meta)
```

## 산출물 구조

```
output_path/
├── layer.json                  # 메타데이터: bounds, available, maxzoom
└── {z}/{x}/{y}.terrain         # quantized-mesh 타일
```

## 메타데이터 추출

```python
def extract_terrain_metadata(output_path):
    with open(os.path.join(output_path, "layer.json")) as f:
        meta = json.load(f)
    bounds = meta["bounds"]  # [west, south, east, north]
    bbox = {
        "type": "Polygon",
        "coordinates": [[
            [bounds[0], bounds[1]],
            [bounds[2], bounds[1]],
            [bounds[2], bounds[3]],
            [bounds[0], bounds[3]],
            [bounds[0], bounds[1]],
        ]]
    }
    return {
        "bbox": bbox,
        "zoom_min": 0,
        "zoom_max": meta.get("maxzoom") or max(
            int(level["startX"]) for level in meta.get("available", [])
        ),
    }
```

## Cesium 사용

```javascript
const terrainProvider = new Cesium.CesiumTerrainProvider({
  url: `/tiles/${tilesetId}`,
  requestVertexNormals: true,
});
viewer.terrainProvider = terrainProvider;
```

## 검증

1. `layer.json` 존재 + 유효한 JSON
2. `0/0/0.terrain` 또는 가장 낮은 레벨 타일 1개 이상 존재
3. Cesium 뷰어에서 bbox 영역으로 카메라 이동 → 지형 융기 확인
4. layer.json의 bounds가 DEM 원본 좌표계 4326 변환과 일치

## 흔한 문제

- **빌드는 성공했는데 Cesium에서 평평함** → `layer.json` 누락 또는 path 오류. `requestVertexNormals` 옵션 확인.
- **타일 생성이 매우 느림** → 입력 DEM 해상도가 너무 높음. zoom range 제한 또는 사전 downsample.
- **Mesh가 깨져 보임** → DEM에 NoData 값이 있음. ctb는 `-N` 옵션으로 빈 타일 생략하지만 부분 NoData는 처리 못 함. `gdal_fillnodata.py`로 사전 보간.
- **Apple Silicon 빌드 실패** → 이미지가 amd64 only. `--platform linux/amd64` 강제 (docker_runner에 기본 적용됨).
