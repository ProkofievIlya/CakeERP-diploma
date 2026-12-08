import { useEffect, type ReactNode } from 'react';
import { t } from '../lib/i18n';

/** Dialog over the page: closes on the backdrop, the ✕ button and Escape; `footer` stays pinned at the bottom. */
export function Modal({
  title,
  onClose,
  children,
  footer,
  className,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  className?: string;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div
        className={className ? `modal ${className}` : 'modal'}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <header>
          <h2>{title}</h2>
          <button type="button" className="link" onClick={onClose} aria-label={t('Закрити')}>
            ✕
          </button>
        </header>
        {children}
        {footer && <footer className="modal-footer">{footer}</footer>}
      </div>
    </div>
  );
}
