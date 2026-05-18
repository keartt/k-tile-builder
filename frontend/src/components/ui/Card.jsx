/**
 * Card — store-utility-card 베이스. 1px hairline, radius 18px, padding 24px.
 *
 * @param {{
 *   variant?: 'default' | 'flat' | 'parchment',
 *   className?: string,
 *   children: React.ReactNode,
 *   onClick?: () => void,
 *   as?: 'div' | 'article' | 'section' | 'a' | 'button',
 *   href?: string,
 * }} props
 */
export function Card({
  variant = 'default',
  className = '',
  children,
  onClick,
  as: As = 'div',
  ...rest
}) {
  const cls = [
    variant === 'flat' ? 'card--flat' : variant === 'parchment' ? 'card--parchment' : 'card',
    onClick ? 'card--clickable' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <As className={cls} onClick={onClick} {...rest}>
      {children}
    </As>
  );
}
