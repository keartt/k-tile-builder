/**
 * 빌드 상태 배지. tileset-schema 스킬 §1 enum에 대응.
 *
 * @param {{ status: import('../api/tilesets').Status | null | undefined }} props
 */
export function BuildStatusBadge({ status }) {
  const cfg = STATUS_STYLES[status] ?? STATUS_STYLES.unknown;
  return (
    <span
      style={{
        display: 'inline-block',
        padding: '2px 8px',
        borderRadius: 10,
        fontSize: 12,
        fontWeight: 600,
        color: cfg.color,
        background: cfg.bg,
        border: `1px solid ${cfg.border}`,
      }}
    >
      {cfg.label}
    </span>
  );
}

const STATUS_STYLES = {
  pending: { label: '대기', color: '#8a6d3b', bg: '#fcf8e3', border: '#faebcc' },
  building: { label: '빌드 중', color: '#1f5582', bg: '#e7f1fb', border: '#b8daff' },
  done: { label: '완료', color: '#155724', bg: '#d4edda', border: '#c3e6cb' },
  failed: { label: '실패', color: '#721c24', bg: '#f8d7da', border: '#f5c6cb' },
  unknown: { label: '알 수 없음', color: '#555', bg: '#eee', border: '#ccc' },
};
