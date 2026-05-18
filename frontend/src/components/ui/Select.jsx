/**
 * Select — Apple-style 단일 셀렉트. 우측 chevron SVG 배경 이미지.
 *
 * @param {{
 *   id?: string,
 *   value: string,
 *   onChange: (e: React.ChangeEvent<HTMLSelectElement>) => void,
 *   disabled?: boolean,
 *   required?: boolean,
 *   children: React.ReactNode,
 *   className?: string,
 * }} props
 */
export function Select({ className = '', children, ...rest }) {
  const cls = ['input', className].filter(Boolean).join(' ');
  return (
    <select className={cls} {...rest}>
      {children}
    </select>
  );
}
