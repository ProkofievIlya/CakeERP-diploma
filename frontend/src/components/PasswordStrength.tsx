import { passwordStrength } from '../lib/schemas';
import { t } from '../lib/i18n';

const LEVELS: Array<[string, string]> = [
  ['', 'var(--line)'],
  ['Слабкий', 'var(--danger)'],
  ['Середній', 'var(--warn)'],
  ['Добрий', 'var(--ok)'],
  ['Надійний', 'var(--ok)'],
];

/** Hint bar under a new password; the server applies the real rules. */
export function PasswordStrength({ value }: { value: string }) {
  if (!value) return null;
  const s = passwordStrength(value);
  const [label, color] = LEVELS[s];
  return (
    <div aria-live="polite">
      <div className="pwd-strength">
        <i style={{ width: `${Math.max(1, s) * 25}%`, background: color }} />
      </div>
      {label && <small className="muted">{t(label)}</small>}
    </div>
  );
}
