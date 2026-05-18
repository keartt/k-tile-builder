/**
 * Button — Apple 디자인 시스템 베이스.
 *
 * variants:
 *  - primary : Action Blue pill CTA (main action)
 *  - secondary: ghost pill (border 1px primary, text primary)
 *  - dark    : near-black utility (rounded 8px) — global-nav 액션
 *  - pearl   : near-white capsule (rounded 11px) — product card secondary
 *  - ghost   : transparent (sub-nav meta 등)
 *  - danger  : red ghost pill (삭제)
 *
 * sizes: md (default) | lg (store hero)
 *
 * @param {{
 *   variant?: 'primary' | 'secondary' | 'dark' | 'pearl' | 'ghost' | 'danger',
 *   size?: 'md' | 'lg',
 *   type?: 'button' | 'submit' | 'reset',
 *   block?: boolean,
 *   disabled?: boolean,
 *   onClick?: (e: React.MouseEvent<HTMLButtonElement>) => void,
 *   className?: string,
 *   children: React.ReactNode,
 * }} props
 */
export function Button({
  variant = 'primary',
  size = 'md',
  type = 'button',
  block = false,
  disabled = false,
  onClick,
  className = '',
  children,
  ...rest
}) {
  const classes = [
    'btn',
    `btn--${size}`,
    `btn--${variant}`,
    block ? 'btn--block' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <button
      type={type}
      className={classes}
      disabled={disabled}
      onClick={onClick}
      {...rest}
    >
      {children}
    </button>
  );
}
