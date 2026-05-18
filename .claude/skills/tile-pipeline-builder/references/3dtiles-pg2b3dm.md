# 3D Tiles 파이프라인 — pg2b3dm (PostGIS 경유)

## 입력
- 2D 폴리곤 SHP + 높이 속성 → PostGIS에 적재 후 3D extrude → pg2b3dm

## 사전 작업: SHP → PostGIS → 3D 변환

### 1단계: ogr2ogr로 SHP 적재

```bash
ogr2ogr \
  -f PostgreSQL \
  "PG:host=localhost port=5432 user=k_tile_user password=your_password dbname=k_tile" \
  /data/src/buildings.shp \
  -nln buildings_2d_{tileset_id} \
  -s_srs EPSG:5186 \
  -t_srs EPSG:4326 \
  -lco GEOMETRY_NAME=geom \
  -lco FID=id \
  -overwrite
```

테이블명에 tileset_id를 포함시켜 다른 빌드와 격리.

### 2단계: 2D 폴리곤 + 높이 → 3D PolyhedralSurfaceZ

PostGIS에는 `ST_Extrude`가 없으므로 직접 SQL로 변환. SFCGAL 확장이 있다면 `ST_Extrude` 사용 가능 (PostGIS 빌드에 SFCGAL 포함되어야 함).

**방법 A: SFCGAL 사용 (권장)**
```sql
-- postgis 확장 외에 sfcgal 활성화
CREATE EXTENSION IF NOT EXISTS postgis_sfcgal;

CREATE TABLE buildings_3d_{tileset_id} AS
SELECT
  id,
  ST_Extrude(geom::geometry, 0, 0, COALESCE(height, 5.0))::geometry(PolyhedralSurfaceZ, 4326) AS geom,
  jsonb_build_object('name', name, 'height', height) AS attributes
FROM buildings_2d_{tileset_id};

CREATE INDEX ON buildings_3d_{tileset_id} USING gist(geom);
```

**방법 B: SFCGAL 없이 (수동 구성)**
- 폴리곤 외곽선 + 천장/바닥 폴리곤을 조합하여 PolyhedralSurfaceZ를 만드는 PL/pgSQL 함수 작성
- 보다 복잡하지만 SFCGAL 의존성 제거. 별도 함수 정의 필요.

기본은 SFCGAL 사용. **로컬 PostgreSQL이므로 사전 준비(infra-setup §1-2)에서 `CREATE EXTENSION postgis_sfcgal` 실행했는지 확인.** 미설치면 OS 패키지 추가 설치 필요 (Ubuntu: `postgresql-16-postgis-3-sfcgal`, macOS: postgis formula에 포함).

### 3단계: pg2b3dm 실행

DB가 호스트(로컬 설치 PostgreSQL)에 있으므로 컨테이너 내부에서 `host.docker.internal` + `--add-host`로 접근. macOS/Linux 양쪽 표준:

```bash
docker run --rm \
  --add-host=host.docker.internal:host-gateway \
  -e PGPASSWORD=your_password \
  -v ${OUTPUT_DIR}:/data/out \
  geodan/pg2b3dm:latest \
  -h host.docker.internal -p 5432 -U k_tile_user -d k_tile \
  -c geom \
  -t buildings_3d_{tileset_id} \
  -a name,height \
  -o /data/out
```

- `-c geom`: geometry 컬럼명
- `-t`: 테이블명
- `-a`: b3dm batchTable로 내보낼 속성
- `--add-host=host.docker.internal:host-gateway`: Linux에서도 동일 호스트명으로 접근 가능 (Docker 20.10+). macOS Docker Desktop은 기본 제공이지만 명시해도 무해.
- **`--network host` 사용 금지**: macOS에서는 동작하지 않으므로 위 패턴으로 통일.

호스트 PostgreSQL의 `pg_hba.conf`가 Docker 브리지 네트워크에서의 접속을 허용해야 함:
```
# /etc/postgresql/16/main/pg_hba.conf (Linux) 또는 ~/Library/Application Support/Postgres/...
host    k_tile    k_tile_user    172.17.0.0/16    md5
host    k_tile    k_tile_user    192.168.0.0/16   md5
```
변경 후 PostgreSQL 재시작 (`brew services restart postgresql@16` 또는 `sudo systemctl restart postgresql`).

## Docker 호출

```python
def build_3dtiles_pg2b3dm(tileset_id, source_file_path, output_path, source_crs, output_crs, params=None):
    params = params or {}
    table_2d = f"buildings_2d_{tileset_id.hex}"
    table_3d = f"buildings_3d_{tileset_id.hex}"
    height_col = params.get("height_column", "height")

    # 1. SHP → PostGIS (호스트 로컬 PostgreSQL)
    source_dir = os.path.dirname(source_file_path)
    rc, log_load = run_docker(
        image="osgeo/gdal:ubuntu-small-3.8.0",
        args=[
            "ogr2ogr", "-f", "PostgreSQL",
            "PG:host=host.docker.internal port=5432 "
            "user=k_tile_user password=your_password dbname=k_tile",
            f"/data/src/{os.path.basename(source_file_path)}",
            "-nln", table_2d,
            "-s_srs", source_crs, "-t_srs", "EPSG:4326",
            "-lco", "GEOMETRY_NAME=geom",
            "-overwrite",
        ],
        volumes={source_dir: "/data/src"},
        extra_hosts={"host.docker.internal": "host-gateway"},
        timeout=600,
    )
    if rc != 0: return BuildResult(status="failed", log=log_load)

    # 2. extrude SQL — 호스트 psql 직접 사용 (Docker 불필요)
    sql = f"""
    DROP TABLE IF EXISTS {table_3d};
    CREATE TABLE {table_3d} AS
    SELECT id,
           ST_Extrude(geom::geometry, 0, 0, COALESCE({height_col}, 5.0))::geometry(PolyhedralSurfaceZ, 4326) AS geom,
           jsonb_build_object('height', {height_col}) AS attributes
    FROM {table_2d};
    CREATE INDEX ON {table_3d} USING gist(geom);
    """
    _run_psql(sql)  # psycopg2 또는 sqlalchemy로 호스트에서 직접 실행

    # 3. pg2b3dm
    rc, log_build = run_docker(
        image="geodan/pg2b3dm:latest",
        args=["-h", "host.docker.internal", "-p", "5432",
              "-U", "k_tile_user", "-d", "k_tile",
              "-c", "geom", "-t", table_3d,
              "-a", height_col,
              "-o", "/data/out"],
        volumes={output_path: "/data/out"},
        extra_hosts={"host.docker.internal": "host-gateway"},
        env={"PGPASSWORD": "your_password"},
        timeout=3600,
    )
    log = log_load + "\n" + log_build
    if rc != 0: return BuildResult(status="failed", log=log)

    meta = extract_3dtiles_metadata(output_path)
    return BuildResult(status="done", log=log, **meta)
```

`docker_runner.run_docker`는 `extra_hosts: dict[str,str]` 파라미터를 받아 `--add-host=name:value`로 변환하도록 확장한다 (`tile-pipeline-builder/SKILL.md §2`).

**호스트 DB는 로컬 설치 PostgreSQL** — `host.docker.internal`이 컨테이너 내부에서 호스트를 가리킨다. macOS Docker Desktop은 기본 제공, Linux는 `--add-host=host.docker.internal:host-gateway`로 활성화.

## 산출물 구조

mago와 동일:
```
output_path/
├── tileset.json
└── *.b3dm
```

## Cesium 사용

mago와 동일 (`Cesium3DTileset.fromUrl`).

## 검증

mago의 검증 + 추가:
1. PostgreSQL에 `buildings_3d_{tileset_id}` 테이블 존재 + row count > 0
2. `SELECT ST_GeometryType(geom) FROM ...` 결과가 `ST_PolyhedralSurface` (정확히 이 타입)
3. extrude된 row의 ST_ZMax(geom) - ST_ZMin(geom)이 원본 height와 일치

## 흔한 문제

- **`function st_extrude does not exist`** → 호스트 PostgreSQL에 SFCGAL 미설치. `CREATE EXTENSION postgis_sfcgal;` 실행 또는 OS 패키지 설치 (Ubuntu: `postgresql-16-postgis-3-sfcgal`).
- **pg2b3dm이 PostgreSQL 연결 실패** → ① `host.docker.internal` 미해결 (Linux면 `--add-host` 누락 확인) ② 호스트 `pg_hba.conf`가 Docker 브리지(172.17.0.0/16) 접속 미허용 ③ 호스트 PostgreSQL `listen_addresses = '*'` 미설정.
- **건물이 0 높이로 보임** → 높이 컬럼이 NULL이거나 잘못된 컬럼명. COALESCE로 디폴트 5m 주거나 사용자 검증.
- **테이블이 누적되어 DB 부풀음** → 빌드 완료 후 임시 테이블 `buildings_2d_{id}`는 삭제하고 `buildings_3d_{id}`만 보존 (또는 둘 다 삭제하고 b3dm만 보관).
- **mago vs pg2b3dm 결과 차이** → 동일 SHP로 둘 다 빌드 시 미세 차이 정상 (extrude 알고리즘 차이). QA에서 두 결과의 bbox가 1km 이내 일치하는지만 확인.

## tileset.json 정리

pg2b3dm은 tileset.json의 boundingVolume을 box로 출력하는 경향. 4326 bbox 추출하려면 별도 변환:

```python
def _box_to_bbox_4326(box):
    # box: [cx, cy, cz, hx, 0, 0, 0, hy, 0, 0, 0, hz] — ECEF
    # Cesium의 Cesium.Cartesian3.fromArray + Ellipsoid.WGS84.cartesianToCartographic 로직을 pyproj로 구현
    # 또는 SFCGAL/PostGIS에서 ST_Envelope 사용해 미리 계산
    ...
```

복잡하므로 초기엔 bbox NULL 허용하고, 프론트에서 zoomTo(tileset)으로 충분.
