/**
 * StatusBadge — tileset-schema enum (pending/building/done/failed) chip.
 *
 * @param {{ status: 'pending' | 'building' | 'done' | 'failed' | null | undefined, withDot?: boolean }} props
 */
export function StatusBadge({ status, withDot = true }) {
  const cfg = STATUS_CFG[status] ?? STATUS_CFG.unknown;
  const cls = `status-badge status-badge--${cfg.mod}`;

  return (
    <span className={cls}>
      {withDot && <span className="status-badge__dot" aria-hidden="true" />}
      {cfg.label}
    </span>
  );
}

const STATUS_CFG = {
  pending:  { label: '대기',     mod: 'pending'  },
  building: { label: '빌드 중',   mod: 'building' },
  done:     { label: '완료',     mod: 'done'     },
  failed:   { label: '실패',     mod: 'failed'   },
  unknown:  { label: '알 수 없음', mod: 'neutral'  },
};
