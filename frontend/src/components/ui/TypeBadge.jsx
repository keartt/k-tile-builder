import { TILE_TYPE_LABELS } from '../../constants/tileTypes';

/**
 * TypeBadge — tile_type 표시 chip (neutral parchment).
 *
 * @param {{ type: 'wmts' | 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm' }} props
 */
export function TypeBadge({ type }) {
  const label = TILE_TYPE_LABELS[type] ?? type;
  return <span className="type-badge">{label}</span>;
}
