import { api } from './client';

// API 응답 shape은 _workspace/backend_api_contract.md (Pydantic 스키마와 일치)를 단일 진실로 따른다.
// snake_case 그대로 유지 (백엔드 미러).

/**
 * @typedef {'wmts' | 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm'} TileType
 * @typedef {'pending' | 'building' | 'done' | 'failed'} Status
 *
 * @typedef {{ type: 'Polygon', coordinates: number[][][] }} BboxPolygon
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
 * 원천 데이터 업로드 + 빌드 시작 (Phase 2).
 *
 * @param {{
 *   file: File,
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
  name,
  tile_type,
  source_crs,
  output_crs,
  description,
  onUploadProgress,
}) {
  const formData = new FormData();
  formData.append('file', file);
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

  const { data } = await api.post('/api/tilesets/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    // 업로드는 큰 파일을 다루므로 axios 인스턴스 기본 타임아웃을 우회한다.
    timeout: 0,
    onUploadProgress,
  });
  return data;
}
