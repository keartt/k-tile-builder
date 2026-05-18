---
name: tile-pipeline-builder
description: Cesium 타일 빌드 4종 파이프라인(WMTS / Terrain / 3DTiles-mago / 3DTiles-pg2b3dm) 구현 가이드. 외부 도구(gdal2tiles, cesium-terrain-builder, mago-3d-tiler, pg2b3dm)를 subprocess/Docker로 호출하고, 좌표계 변환(EPSG:5186/5187→4326), 빌드 산출물 메타데이터(bbox/zoom_min/zoom_max) 추출, PostGIS 3D extrude SQL, 로그 캡처를 다룰 때 반드시 사용. worker/ 디렉토리, build_tile 함수, .tif/.shp/glTF 입력 처리를 만들거나 수정할 때 트리거된다.
---

# Tile Pipeline Builder

4종 타일 빌드 파이프라인의 공통 골격과 도구별 상세는 references/로 분리.

## 1. 공통 인터페이스

모든 파이프라인은 동일한 시그니처를 따른다:

```python
# worker/runner.py
from uuid import UUID

def run_build(tileset_id: UUID) -> None:
    """백엔드가 BackgroundTasks로 호출하는 진입점."""
    # 1. DB에서 tileset row 로드 → tile_type 분기
    # 2. status='building'으로 업데이트, build_jobs row 생성
    # 3. 파이프라인 함수 호출
    # 4. 결과(BuildResult)로 tileset 업데이트
    # 5. 예외 발생 시 status='failed' + error_message
```

각 파이프라인 함수:

```python
# worker/pipelines/{wmts,terrain,mago,pg2b3dm}.py
def build(
    tileset_id: UUID,
    source_file_path: str,
    output_path: str,
    source_crs: str,
    output_crs: str = "EPSG:4326",
    params: dict | None = None,
) -> BuildResult:
    ...
```

`BuildResult`는 `tileset-schema` 스킬 참조.

## 2. Docker 호출 헬퍼

모든 도구가 Docker로 실행되므로 공통 헬퍼:

```python
# worker/docker_runner.py
import subprocess

def run_docker(
    image: str,
    args: list[str],
    volumes: dict[str, str],                       # {host_path: container_path}
    extra_hosts: dict[str, str] | None = None,     # {hostname: gateway_or_ip}
    env: dict[str, str] | None = None,             # 컨테이너 환경변수
    timeout: int = 3600,
) -> tuple[int, str]:
    cmd = ["docker", "run", "--rm", "--platform", "linux/amd64"]
    for host, cont in volumes.items():
        cmd += ["-v", f"{host}:{cont}"]
    for name, gateway in (extra_hosts or {}).items():
        cmd += ["--add-host", f"{name}:{gateway}"]
    for k, v in (env or {}).items():
        cmd += ["-e", f"{k}={v}"]
    cmd += [image] + args

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    log = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return proc.returncode, log
```

- `--platform linux/amd64`: macOS Apple Silicon에서 일부 도구(mago)가 arm64 미지원이라 강제.
- `--network host`는 사용하지 않는다 — macOS 미동작. 호스트 DB 접근은 `extra_hosts={"host.docker.internal": "host-gateway"}` 패턴으로 통일.
- timeout 초과 시 `subprocess.TimeoutExpired` → 호출자에서 잡아서 status=failed.

## 3. 좌표계 처리

```python
# worker/crs.py
from osgeo import gdal

def ensure_crs(input_path: str, expected_crs: str, output_path: str | None = None) -> str:
    """입력 파일의 CRS가 expected와 다르면 변환, 같으면 원본 경로 반환."""
    ds = gdal.Open(input_path)
    actual = _get_epsg(ds)
    if actual == expected_crs:
        return input_path
    out = output_path or input_path.replace(".tif", f"_{expected_crs.replace(':','_')}.tif")
    gdal.Warp(out, ds, dstSRS=expected_crs)
    return out
```

한국 좌표계 변환 검증은 반드시 샘플 좌표로 sanity check:
- EPSG:5186 (중부원점) → EPSG:4326: 서울 시청은 대략 `(126.978, 37.566)`
- 변환 후 bbox가 한반도 영역(124~132E, 33~43N) 밖이면 source_crs 의심.

## 4. 메타데이터 추출

빌드 완료 후 산출물에서 추출:

```python
# worker/metadata.py
import xml.etree.ElementTree as ET
import json, os

def extract_wmts_metadata(output_path: str) -> dict:
    """tilemapresource.xml에서 bbox, zoom_min/max 추출."""
    xml_path = os.path.join(output_path, "tilemapresource.xml")
    tree = ET.parse(xml_path)
    root = tree.getroot()
    bbox_el = root.find("BoundingBox")
    bbox = {
        "type": "Polygon",
        "coordinates": [[
            [float(bbox_el.get("minx")), float(bbox_el.get("miny"))],
            [float(bbox_el.get("maxx")), float(bbox_el.get("miny"))],
            [float(bbox_el.get("maxx")), float(bbox_el.get("maxy"))],
            [float(bbox_el.get("minx")), float(bbox_el.get("maxy"))],
            [float(bbox_el.get("minx")), float(bbox_el.get("miny"))],
        ]]
    }
    tilesets = root.find("TileSets").findall("TileSet")
    levels = [int(t.get("order")) for t in tilesets]
    return {"bbox": bbox, "zoom_min": min(levels), "zoom_max": max(levels)}

def extract_3dtiles_metadata(output_path: str) -> dict:
    """tileset.json의 root.boundingVolume.region 또는 box."""
    ...

def extract_terrain_metadata(output_path: str) -> dict:
    """layer.json의 bounds + maxzoom."""
    ...
```

## 5. 파이프라인별 가이드

각 도구의 상세 사용법, 옵션, 검증 방법은 references/에 분리:

| tile_type | reference 파일 |
|---|---|
| `wmts` | `references/wmts.md` |
| `terrain` | `references/terrain.md` |
| `3dtiles_mago` | `references/3dtiles-mago.md` |
| `3dtiles_pg2b3dm` | `references/3dtiles-pg2b3dm.md` |

해당 파이프라인 작업 시 그 reference 파일만 읽는다.

## 6. 로그 캡처 정책

- subprocess stdout/stderr 합본을 `build_jobs.log` 컬럼에 저장
- 너무 길면(>1MB) 마지막 200줄만 보존
- 실패 시 마지막 50줄을 `tilesets.error_message`에 별도 저장 (사용자 노출용)

## 7. 부분 실패 정리

```python
# worker/cleanup.py
import shutil, os

def cleanup_on_failure(output_path: str, preserve_log: bool = True):
    if os.path.exists(output_path):
        if preserve_log:
            log_files = [f for f in os.listdir(output_path) if f.endswith(".log")]
            # 로그만 별도 백업
            ...
        shutil.rmtree(output_path, ignore_errors=True)
```

## 8. 변경 통지

- 새 tile_type 추가 → backend-engineer에게 enum 추가 요청 + tileset-schema 업데이트 제안
- 산출물 디렉토리 구조 변경 → frontend-engineer에게 viewer_url_template 통지
- 외부 도구 버전/이미지 변경 → infra-engineer에게 통지
