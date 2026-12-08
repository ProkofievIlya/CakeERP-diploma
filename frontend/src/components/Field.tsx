import type { ReactNode } from 'react';
import { t } from '../lib/i18n';

/** Label + control; the error stays outside the label so it does not become part of the accessible name. */
export function Field({ label, error, children }: { label: string; error?: string; children: ReactNode }) {
  return (
    <div className={error ? 'field has-error' : 'field'}>
      <label>
        <span>{label}</span>
        {children}
      </label>
      {error && (
        <small className="error" role="alert">
          {t(error)}
        </small>
      )}
    </div>
  );
}
