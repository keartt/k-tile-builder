// 타일셋 유형 상수. tileset-schema 스킬 §3과 일치 (snake_case 유지).
// Pydantic Literal 정의를 그대로 미러링하므로 backend 변경 시 함께 갱신.

export const TILE_TYPES = ['terrain', '3dtiles_mago', '3dtiles_pg2b3dm'];
export const TILESET_STATUSES = ['pending', 'building', 'done', 'failed'];

export const TILE_TYPE_LABELS = {
  terrain: 'Terrain (지형 3D)',
  '3dtiles_mago': '3D Tiles (mago)',
  '3dtiles_pg2b3dm': '3D Tiles (pg2b3dm)',
};
