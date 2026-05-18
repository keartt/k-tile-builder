/**
 * TextInput — pill 또는 rounded-8 모양. 토큰 기반.
 *
 * @param {{
 *   id?: string,
 *   type?: string,
 *   value: string,
 *   onChange: (e: React.ChangeEvent<HTMLInputElement>) => void,
 *   placeholder?: string,
 *   disabled?: boolean,
 *   pill?: boolean,
 *   required?: boolean,
 *   step?: string | number,
 *   min?: string | number,
 *   max?: string | number,
 *   inputMode?: string,
 *   autoComplete?: string,
 * }} props
 */
export function TextInput({ pill = false, className = '', ...rest }) {
  const cls = ['input', pill ? 'input--pill' : '', className].filter(Boolean).join(' ');
  return <input className={cls} {...rest} />;
}
