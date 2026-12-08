import { num } from '../lib/format';
import { t } from '../lib/i18n';
import { Badge } from './ui';

/** Price growth is bad for the cost of goods: up = danger, down = ok. */
export function ChangeBadge({ pct }: { pct: string | null }) {
  if (pct == null) return <Badge>{t('невідомо')}</Badge>;
  const v = Number(pct);
  return (
    <Badge kind={v > 0 ? 'danger' : 'ok'}>
      {v > 0 ? '▲' : '▼'} {num(String(Math.abs(v)), 1)} %
    </Badge>
  );
}
