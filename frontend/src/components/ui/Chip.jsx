/**
 * Chip — configurator-option-chip 기반 토글 칩.
 *
 * @param {{
 *   selected?: boolean,
 *   disabled?: boolean,
 *   onClick?: () => void,
 *   children: React.ReactNode,
 *   className?: string,
 *   type?: 'button',
 * }} props
 */
export function Chip({
  selected = false,
  disabled = false,
  onClick,
  children,
  className = '',
  type = 'button',
}) {
  const cls = [
    'chip',
    selected ? 'chip--selected' : '',
    disabled ? 'chip--disabled' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <button
      type={type}
      className={cls}
      onClick={onClick}
      disabled={disabled}
      aria-pressed={selected}
    >
      {children}
    </button>
  );
}
