import { api } from './client';

// API 응답 shape은 _workspace/backend_api_contract.md (Pydantic 스키마와 일치)를 단일 진실로 따른다.
// snake_case 그대로 유지 (백엔드 미러).

/**
 * @typedef {'wmts' | 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm'} TileType
 * @typedef {'pending' | 'building' | 'done' | 'failed'} Status
 *
 * @typedef {{ type: 'Polygon', coordinates: number[][][] }} BboxPolygon
 *
 * @typedef {Object} ColumnInfo
 * @property {string} name
 * @property {string} type                            // OGR field type 문자열 (e.g. "Real", "Integer", "String")
 * @property {boolean} numeric
 * @property {Array<number | string | null>} sample_values
 *
 * @typedef {Object} InspectResponse
 * @property {string} inspect_token
 * @property {string} format                          // 'shp' | 'geojson' | 'gpkg' | 'glb' | 'gltf' | 'obj' | 'ifc' | ...
 * @property {ColumnInfo[]} columns                   // 비-벡터 입력에선 []
 * @property {number | null} feature_count
 * @property {string | null} source_crs
 * @property {string} expires_at                      // ISO 8601 UTC
 *
 * @typedef {Object} BuildParams
 * @property {string} [height_column]
 * @property {number} [height_scale]
 * @property {number} [height_default]
 * @property {string} [altitude_column]
 *
 * @typedef {Object} TilesetSummary
 * @property {string} id
 * @property {string} name
 * @property {TileType} tile_type
 * @property {Status} status
 * @property {string} created_at
 * @property {string} updated_at
 *
 * @typedef {Object} TilesetRead
 * @property {string} id
 * @property {string} name
 * @property {string | null} description
 * @property {TileType} tile_type
 * @property {Status} status
 * @property {string | null} source_crs
 * @property {string} output_crs
 * @property {string | null} source_file_path
 * @property {string | null} output_path
 * @property {BboxPolygon | null} bbox
 * @property {number | null} zoom_min
 * @property {number | null} zoom_max
 * @property {string} created_at
 * @property {string} updated_at
 * @property {string | null} error_message
 * @property {string | null} viewer_url_template
 * @property {BuildParams | null} [build_params]      // Phase 4 보강 (contract §9)
 *
 * @typedef {Object} TilesetStatus
 * @property {Status} status
 * @property {string} updated_at
 * @property {string | null} error_message
 */

/** @returns {Promise<TilesetSummary[]>} */
export async function listTilesets() {
  const { data } = await api.get('/api/tilesets');
  return data;
}

/** @param {string} id @returns {Promise<TilesetRead>} */
export async function getTileset(id) {
  const { data } = await api.get(`/api/tilesets/${id}`);
  return data;
}

/** @param {string} id @returns {Promise<TilesetStatus>} */
export async function getTilesetStatus(id) {
  const { data } = await api.get(`/api/tilesets/${id}/status`);
  return data;
}

/** @param {string} id */
export async function deleteTileset(id) {
  await api.delete(`/api/tilesets/${id}`);
}

/**
 * SHP 컬럼 사전 조회 (Phase 4 보강, contract §8).
 *
 * 백엔드는 `storage/inspect_tmp/{inspect_token}/` 에 30분 TTL 로 파일을 보존하고
 * `inspect_token` 을 응답한다. 이어지는 `uploadTileset({ inspect_token, build_params, ... })`
 * 호출이 토큰을 사용해 정식 위치로 이동시킨다.
 *
 * @param {{
 *   file: File,
 *   onUploadProgress?: (evt: { loaded: number, total?: number }) => void,
 * }} args
 * @returns {Promise<InspectResponse>}
 */
export async function inspectTileset({ file, onUploadProgress }) {
  const formData = new FormData();
  formData.append('file', file);

  const { data } = await api.post('/api/tilesets/inspect', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
    onUploadProgress,
  });
  return data;
}

/**
 * 원천 데이터 업로드 + 빌드 시작 (Phase 2, Phase 4 보강).
 *
 * `inspect_token` 이 주어지면 `file` 은 무시되고 백엔드가 inspect_tmp 디렉토리의
 * 파일을 정식 위치로 이동시켜 사용한다. `build_params` 는 JSON 문자열로 직렬화된다.
 *
 * @param {{
 *   file?: File | null,
 *   inspect_token?: string,
 *   build_params?: BuildParams | null,
 *   name: string,
 *   tile_type: TileType,
 *   source_crs?: string,
 *   output_crs?: string,
 *   description?: string,
 *   onUploadProgress?: (evt: { loaded: number, total?: number }) => void,
 * }} args
 * @returns {Promise<TilesetRead>}
 */
export async function uploadTileset({
  file,
  inspect_token,
  build_params,
  name,
  tile_type,
  source_crs,
  output_crs,
  description,
  onUploadProgress,
}) {
  const formData = new FormData();

  // contract §9: inspect_token 이 있으면 file 은 보내지 않는다.
  if (inspect_token) {
    formData.append('inspect_token', inspect_token);
  } else if (file) {
    formData.append('file', file);
  }

  formData.append('name', name);
  formData.append('tile_type', tile_type);
  if (source_crs !== undefined && source_crs !== '') {
    formData.append('source_crs', source_crs);
  }
  if (output_crs !== undefined && output_crs !== '') {
    formData.append('output_crs', output_crs);
  }
  if (description !== undefined && description !== '') {
    formData.append('description', description);
  }
  if (build_params && Object.keys(build_params).length > 0) {
    formData.append('build_params', JSON.stringify(build_params));
  }

  const { data } = await api.post('/api/tilesets/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
    onUploadProgress,
  });
  return data;
}
