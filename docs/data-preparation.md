# 원천 데이터 구축 가이드

국토지리정보원 등에서 받은 원천 데이터를 k_tile_builder 에 올릴 수 있는 형태로 만드는 방법.
핵심은 **좌표계가 박혀 있는 GeoTIFF / SHP** 로 만드는 것이다. "그냥 .tif" (좌표계·지리참조 없음)
는 빌드 도구가 위치를 알 수 없어 실패한다.

| 원천 | 원본 형식 | 대표 좌표계 | 올릴 형태 | tile_type |
|---|---|---|---|---|
| DEM (수치표고모델) | `.img` (ERDAS) | EPSG:5179 | GeoTIFF (EPSG:4326 권장) | `terrain` |
| 항공 정사영상 | 좌표 없는 `.tif` + `.tfw` | EPSG:5186 | GeoTIFF | (현재 빌드 파이프라인 없음) |
| 건물 폴리곤 | `.shp` (+ `.shx/.dbf/.prj`) | EPSG:5179 / 5186 | 사이드카 포함 `.zip` | `3dtiles_mago` / `3dtiles_pg2b3dm` |
| 3D 모델 | glTF/GLB/OBJ/IFC 등 | — | 파일 그대로 또는 `.zip` | `3dtiles_mago` |

> 명령은 GDAL CLI 기준. conda env `k_tile_builder` 에 GDAL 이 포함돼 있다
> (`conda activate k_tile_builder`). QGIS 설치 시 함께 오는 GDAL 도 동일하게 쓸 수 있다.

---

## 0. 공통: 좌표계 확인

```bash
gdalinfo input.tif          # 래스터
ogrinfo -so input.shp input # 벡터 (레이어명 = 파일명)
```

확인할 것:
- `Coordinate System is:` 아래에 `PROJCRS[...]` 와 `ID["EPSG",....]` 가 있는가
- `Corner Coordinates` 괄호 안 경위도가 실제 위치(한국이면 대략 124~132°E, 33~39°N)와 맞는가
- 래스터라면 `NoData Value` 가 지정돼 있는가 (DEM 바깥 영역이 0m 바닥으로 튀는 것 방지)

자주 보는 한국 좌표계:

| EPSG | 이름 | 주 사용처 |
|---|---|---|
| 5179 | Korea 2000 / Unified CS (UTM-K) | DEM, 도로명주소 건물, 국가 단위 데이터 |
| 5186 | Korea 2000 / Central Belt 2010 | 정사영상, 지자체 데이터(중부원점) |
| 5187 | Korea 2000 / East Belt 2010 | 동부원점 |
| 5185 | Korea 2000 / West Belt 2010 | 서부원점 |
| 4326 | WGS84 경위도 | Cesium 표준 출력 |

---

## 1. DEM (`.img`) → Terrain 용 GeoTIFF

국토지리정보원 DEM 은 보통 ERDAS Imagine `.img` (EPSG:5179) 로 제공된다.

### 1-1. GeoTIFF 로 변환

```bash
gdalinfo 37611.img                          # 좌표계 있는지 확인
gdal_translate -of GTiff 37611.img 37611.tif # GeoTIFF 로 변환 (좌표계 유지)
gdalinfo 37611.tif                          # 변환 결과 좌표계 재확인
```

### 1-2. (권장) EPSG:4326 으로 재투영

Terrain 빌드 도구(`ctb-tile`)는 **재투영을 하지 않고** 파일에 박힌 좌표계를 그대로 쓴다.
5179 그대로도 동작은 하지만 4326 이 가장 안정적이다.

```bash
gdalwarp -s_srs EPSG:5179 -t_srs EPSG:4326 \
  -r bilinear -dstnodata -9999 \
  -of GTiff -co COMPRESS=DEFLATE -co TILED=YES \
  37611.img 37611_4326.tif
```

- `-r bilinear` : 표고값 보간 (nearest 는 계단 현상)
- `-dstnodata -9999` : 영상 밖 영역을 NoData 로. 원본 NoData 가 다르면 맞춰 준다
- `.img` 를 바로 입력해도 되므로 1-1 을 건너뛰어도 된다

### 1-3. 여러 도엽 합치기

도엽 단위로 받은 DEM 여러 장은 한 장으로 합친 뒤 올린다.

```bash
gdalbuildvrt merged.vrt *.img
gdalwarp -t_srs EPSG:4326 -r bilinear -dstnodata -9999 \
  -co COMPRESS=DEFLATE -co TILED=YES -co BIGTIFF=IF_SAFER \
  merged.vrt merged_4326.tif
```

### 1-4. 업로드

- tile_type: `terrain`
- 파일: `.tif` / `.tiff` 하나

---

## 2. 항공 정사영상 (좌표 없는 `.tif`) → GeoTIFF

정사영상은 좌표계·지리참조 없이 `.tif` + 월드파일(`.tfw`) 로 오는 경우가 많다 (보통 EPSG:5186).
`gdalinfo` 에 `Coordinate System is:` 가 비어 있으면 지리참조가 없는 상태다.

### 2-1. GDAL 로 변환

`.tfw` 가 같은 폴더에 같은 이름으로 있으면 GDAL 이 위치는 읽는다. 좌표계만 지정해 주면 된다.

```bash
# 위치(.tfw) + 좌표계(EPSG:5186) 를 박은 GeoTIFF 생성
gdal_translate -a_srs EPSG:5186 -of GTiff \
  -co COMPRESS=JPEG -co PHOTOMETRIC=YCBCR -co TILED=YES \
  ortho.tif ortho_geo.tif
```

`.tfw` 가 없고 영상 범위(좌상단/우하단 좌표)만 아는 경우:

```bash
gdal_translate -a_srs EPSG:5186 -a_ullr <ulx> <uly> <lrx> <lry> ortho.tif ortho_geo.tif
```

### 2-2. QGIS 로 변환

GUI 를 쓰려면: https://bongra.tistory.com/226

요약: 레이어 추가 → 좌표계를 EPSG:5186 으로 지정 → 레이어 우클릭 **내보내기 → 다른 이름으로 저장**
→ 형식 GeoTIFF, 좌표계 EPSG:5186 (또는 4326) 으로 저장.

### 2-3. 확인

```bash
gdalinfo ortho_geo.tif | grep -A4 "Corner Coordinates"
```

괄호 안 경위도가 실제 촬영 지역과 맞으면 성공.

> 현재 서비스에는 영상(imagery) 타일 파이프라인이 없다 (WMTS 제거).
> 정사영상은 GeoTIFF 로 준비만 해두고 외부 뷰어/QGIS 에서 확인한다.

---

## 3. 건물 폴리곤 SHP → 3D Tiles

### 3-1. 준비물

SHP 는 사이드카와 함께 **zip 하나로 묶어** 올린다.

| 파일 | 필수 | 역할 |
|---|---|---|
| `.shp` | O | 도형 |
| `.shx` | O | 인덱스 |
| `.dbf` | O | 속성 (높이 컬럼 포함) |
| `.prj` | O (권장) | 좌표계. 없으면 업로드 시 `source_crs` 직접 입력 |
| `.cpg` | 권장 | 속성 인코딩 (`UTF-8` / `CP949`). 없으면 한글 깨짐 |

```bash
zip buildings.zip buildings.shp buildings.shx buildings.dbf buildings.prj buildings.cpg
```

### 3-2. 높이 컬럼

폴리곤을 위로 밀어올릴(extrude) **높이 컬럼**이 필요하다. 업로드 화면의 inspect 단계에서
컬럼 목록을 보고 고른다.

- 높이(m) 컬럼이 있으면 그대로 사용 (예: `HEIGHT`, `BLD_HGT`)
- 층수만 있으면 `height_scale` 로 환산 (예: 층수 × 3)
- 값이 없거나 0 인 건물은 `height_default` 로 채워짐

층수 컬럼으로 높이 컬럼을 미리 만들어 두려면:

```bash
ogr2ogr -dialect SQLite \
  -sql "SELECT *, GRND_FLR * 3.0 AS height FROM buildings" \
  buildings_h.shp buildings.shp
```

### 3-3. 도형 정리 (pg2b3dm 실패 시)

`3dtiles_pg2b3dm` 은 자기교차(self-intersecting) 폴리곤을 거부한다. 빌드 로그에 rejected 가 많으면:

```bash
ogr2ogr -makevalid fixed.shp buildings.shp
```

또는 QGIS **벡터 → 도형 도구 → 도형 수정(Fix geometries)**.

### 3-4. 인코딩 (한글 깨짐)

`.cpg` 가 없고 속성이 CP949 라면:

```bash
echo CP949 > buildings.cpg
# 또는 UTF-8 로 변환
ogr2ogr -lco ENCODING=UTF-8 --config SHAPE_ENCODING CP949 out.shp buildings.shp
```

### 3-5. 어느 파이프라인?

| | `3dtiles_mago` | `3dtiles_pg2b3dm` |
|---|---|---|
| 추가 인프라 | 없음 | PostGIS(+SFCGAL) 필요 (`.env` 의 `POSTGIS_URL`) |
| 입력 | SHP/GeoJSON + 높이, glTF/OBJ/IFC 등 3D 모델 | SHP/GeoJSON/GPKG + 높이 |
| 특징 | 설정 간단 | 대용량 건물, 속성(InfoBox) 보존 |

---

## 4. 업로드 전 체크리스트

- [ ] `gdalinfo` / `ogrinfo` 에 좌표계(EPSG)가 찍힌다
- [ ] Corner / Extent 경위도가 실제 위치와 맞다
- [ ] DEM 은 NoData 가 지정돼 있다
- [ ] DEM 은 가능하면 EPSG:4326 으로 재투영했다
- [ ] SHP 는 `.shp/.shx/.dbf/.prj(/.cpg)` 를 zip 하나로 묶었다
- [ ] SHP 에 높이(또는 층수) 컬럼이 있다

## 5. 예시 데이터 (`test_input/`)

| 경로 | 내용 |
|---|---|
| `test_input/dem/output.tif` | DEM GeoTIFF, EPSG:5179, 90m, Float32, NoData -9999 |
| `test_input/정사영상 convert/convert.tif` | 정사영상 GeoTIFF, EPSG:5186, 약 0.25m, RGB |
| `test_input/tile- shp - polygon/test-in.zip` | 건물 폴리곤 SHP zip, EPSG:5179, 약 25만 건 |
