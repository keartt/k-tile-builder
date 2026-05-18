# WMTS 파이프라인 (gdal2tiles)

## 입력
- GeoTIFF (`.tif`, `.tiff`), 좌표계 부여 필수, 최대 ~5GB
- 항공정사영상, 위성영상

## 핵심 명령

```bash
gdal2tiles.py \
  -z 8-18 \                    # zoom 범위 (입력 해상도에 맞춰 조정)
  -p mercator \                # Cesium 4326 호환은 mercator 또는 geodetic
  --xyz \                      # XYZ 타일 좌표 (Cesium UrlTemplateImageryProvider 호환)
  --processes 4 \              # 병렬 처리
  /data/src/input.tif \
  /data/out
```

zoom 범위 자동 결정: 입력 해상도(m/pixel)에서 적정 max zoom 계산.
- 10cm/pixel 항공사진 → maxzoom 21
- 1m/pixel → maxzoom 18
- 5m/pixel → maxzoom 16

minzoom은 max - 6 정도가 무난.

## Docker 호출

```python
def build_wmts(tileset_id, source_file_path, output_path, source_crs, output_crs, params=None):
    # 1. 좌표계 보장
    src = ensure_crs(source_file_path, output_crs)

    # 2. zoom 범위 결정
    zoom_min = params.get("zoom_min", 8) if params else 8
    zoom_max = params.get("zoom_max", 18) if params else 18

    source_dir = os.path.dirname(src)
    source_file = os.path.basename(src)

    rc, log = run_docker(
        image="osgeo/gdal:ubuntu-small-3.8.0",
        args=[
            "gdal2tiles.py",
            "-z", f"{zoom_min}-{zoom_max}",
            "-p", "mercator",
            "--xyz",
            f"/data/src/{source_file}",
            "/data/out",
        ],
        volumes={
            source_dir: "/data/src",
            output_path: "/data/out",
        },
        timeout=1800,  # 30분
    )
    if rc != 0:
        return BuildResult(status="failed", log=log, error_message=log.splitlines()[-50:])

    meta = extract_wmts_metadata(output_path)
    return BuildResult(status="done", log=log, **meta)
```

## 산출물 구조

```
output_path/
├── tilemapresource.xml        # 메타데이터 (bbox, levels)
├── {z}/{x}/{y}.png            # XYZ 타일
└── openlayers.html            # 미리보기 (옵션)
```

## Cesium 사용

```javascript
const imagery = new Cesium.UrlTemplateImageryProvider({
  url: `/tiles/${tilesetId}/{z}/{x}/{y}.png`,
  minimumLevel: zoomMin,
  maximumLevel: zoomMax,
});
viewer.imageryLayers.addImageryProvider(imagery);
```

## 검증

1. `tilemapresource.xml` 존재 + 파싱 가능
2. `{zoom_min}/0/0.png` 같은 가장 낮은 줌의 타일 1개 이상 존재
3. bbox가 source_crs 영역과 4326 변환 결과 일치 (오차 1km 이내)
4. Cesium 뷰어에서 bbox 중심으로 zoom했을 때 타일 로드 확인

## 흔한 문제

- **빈 타일만 생성됨** → source GeoTIFF에 좌표계 미부여 또는 잘못 부여. `gdalinfo`로 확인.
- **타일이 흑백 또는 무지개색** → 단일 밴드 GeoTIFF를 RGB로 처리. `-b 1 -b 2 -b 3` 명시 또는 `gdal_translate -ot Byte`로 사전 변환.
- **maxzoom에서 타일 깨짐** → 원본 해상도 초과 zoom 요청. zoom_max를 낮춤.
- **CORS 오류** → 정적 서빙에 CORS 헤더 누락. `infra-setup` 참조.
