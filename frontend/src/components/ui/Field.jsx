/**
 * Field — label + input + help/error 컨테이너.
 *
 * @param {{
 *   label?: string,
 *   htmlFor?: string,
 *   required?: boolean,
 *   help?: React.ReactNode,
 *   error?: React.ReactNode,
 *   children: React.ReactNode,
 * }} props
 */
export function Field({ label, htmlFor, required, help, error, children }) {
  return (
    <div className="field">
      {label && (
        <label
          className={`field__label${required ? ' field__label--required' : ''}`}
          htmlFor={htmlFor}
        >
          {label}
        </label>
      )}
      {children}
      {help && !error && <div className="field__help">{help}</div>}
      {error && <div className="field__error">{error}</div>}
    </div>
  );
}
