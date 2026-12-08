import type { ReactNode } from 'react';
import { daysUntil } from '../lib/dates';
import { locale, t } from '../lib/i18n';

export function PageHeader({ title, sub, actions }: { title: ReactNode; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <div className="sub">{sub}</div>}
      </div>
      {actions && <div className="actions">{actions}</div>}
    </div>
  );
}

export function Badge({ kind, children }: { kind?: 'ok' | 'warn' | 'danger' | 'info'; children: ReactNode }) {
  return <span className={`badge ${kind ?? ''}`}>{children}</span>;
}

const STATUS: Record<string, [string, 'ok' | 'warn' | 'danger' | 'info' | undefined]> = {
  DRAFT: ['Чернетка', undefined],
  POSTED: ['Проведено', 'ok'],
  CANCELLED: ['Скасовано', 'danger'],
  PENDING: ['На погодженні', 'warn'],
  APPROVED: ['Чинна', 'ok'],
  SUPERSEDED: ['Замінена', undefined],
};

export function StatusBadge({ status }: { status: string }) {
  const [label, kind] = STATUS[status] ?? [status, undefined];
  const text = t(label);
  return <Badge kind={kind}>{text}</Badge>;
}

export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
}: {
  tabs: Array<[T, string]>;
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map(([k, label]) => (
        <button
          key={k}
          type="button"
          role="tab"
          aria-selected={k === value}
          className={k === value ? 'active' : ''}
          onClick={() => onChange(k)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

export function Empty({ children }: { children?: ReactNode }) {
  return <div className="empty">{children ?? t('Немає даних')}</div>;
}

export function ExpiryBadge({ date }: { date: string | null }) {
  if (!date) return <span className="muted">—</span>;
  const d = daysUntil(date);
  const text = new Date(date + 'T00:00:00').toLocaleDateString(locale());
  if (d < 0)
    return (
      <Badge kind="danger">
        {text} · {t('прострочено')}
      </Badge>
    );
  if (d <= 2)
    return (
      <Badge kind="warn">
        {text} · {d === 0 ? t('сьогодні') : t('{{n}} дн.', { n: d })}
      </Badge>
    );
  return <span>{text}</span>;
}
