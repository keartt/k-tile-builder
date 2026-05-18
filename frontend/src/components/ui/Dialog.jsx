import { useEffect } from 'react';

/**
 * Dialog — 가벼운 modal. portal 없이 fixed overlay. ESC 닫기 지원.
 *
 * @param {{
 *   open: boolean,
 *   title: string,
 *   children: React.ReactNode,
 *   onClose: () => void,
 *   actions?: React.ReactNode,
 * }} props
 */
export function Dialog({ open, title, children, onClose, actions }) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="dialog-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="dialog-title"
      onClick={onClose}
    >
      <div className="dialog" onClick={(e) => e.stopPropagation()}>
        <h2 id="dialog-title" className="dialog__title">{title}</h2>
        <div className="dialog__body">{children}</div>
        {actions && <div className="dialog__actions">{actions}</div>}
      </div>
    </div>
  );
}
