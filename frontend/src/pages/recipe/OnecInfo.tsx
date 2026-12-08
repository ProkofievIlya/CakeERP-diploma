import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import type { Schema } from '../../api/types';
import { Badge } from '../../components/ui';
import { num, unitLabel } from '../../lib/format';
import { t } from '../../lib/i18n';
import { DownloadMenu } from '../../components/DownloadMenu';
import { useAuth } from '../../auth/useAuth';
import { OnecProduction } from './OnecProduction';

type Recipe = Schema<'Recipe'>;
type Output = Schema<'Output'>;

function shelfLife(hours: number | null | undefined): string {
  if (!hours) return '—';
  return hours % 24 === 0 && hours >= 48 ? t('{{n}} діб', { n: hours / 24 }) : t('{{n}} год', { n: hours });
}

function monthLabel(iso: string): string {
  const [y, m] = iso.split('-');
  return `${m}.${y}`;
}

/** What 1C knows about a product: barcode, mass, brand line, retail chain (private label), shelf life,
 * normative document and the monthly output. Shown only for recipes linked with 1C. */
export default function OnecInfo({ r }: { r: Recipe }) {
  const { can } = useAuth();
  const { data: out } = useQuery({
    queryKey: ['recipes', String(r.id), 'output'],
    queryFn: () => api<Output>(`/recipes/${r.id}/output/`),
    enabled: !!r.external_id,
  });
  if (!r.external_id) return null;
  const props = Object.entries((r.onec_props ?? {}) as Record<string, string>);
  return (
    <details className="card">
      <summary>
        <b>{t('Дані з 1С')}</b> {r.status === 'DISCONTINUED' && <Badge kind="warn">{t('Знятий з виробництва')}</Badge>}{' '}
        {out?.avg_month != null && (
          <span className="muted">
            {t('випуск {{n}} {{unit}}/міс.', { n: num(out.avg_month, 0), unit: unitLabel(out.unit) })}
          </span>
        )}
      </summary>
      <dl className="kv">
        <dt>{t('Штрихкод (ЕАН)')}</dt>
        <dd>{r.ean ? <code>{r.ean}</code> : <span className="muted">{t('не заповнено в 1С')}</span>}</dd>
        <dt>{t('Маса 1 шт')}</dt>
        <dd>{r.piece_mass_g ? `${num(r.piece_mass_g, 0)} ${t('г')}` : '—'}</dd>
        <dt>{t('Термін придатності')}</dt>
        <dd>{shelfLife(r.shelf_life_hours)}</dd>
        <dt>{t('Марка')}</dt>
        <dd>{r.brand || '—'}</dd>
        <dt>{t('Група (мережа)')}</dt>
        <dd>{r.group_1c || '—'}</dd>
        <dt>{t('Нормативний документ')}</dt>
        <dd>{r.normative_doc || '—'}</dd>
        {props.length > 0 && (
          <>
            <dt>{t('Інші властивості')}</dt>
            <dd className="small">
              {props.map(([k, v]) => (
                <div key={k}>
                  {k}: {v}
                </div>
              ))}
            </dd>
          </>
        )}
      </dl>
      {out && out.months.length > 0 && (
        <>
          <header className="row-between">
            <h3>{t('Випуск за місяцями')}</h3>
            <DownloadMenu path={`/recipes/${r.id}/output/`} name="vypusk" />
          </header>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {out.months.map((m) => (
                    <th key={m.month} className="num">
                      {monthLabel(m.month)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  {out.months.map((m) => (
                    <td key={m.month} className="num">
                      {num(m.qty, 0)} {unitLabel(m.unit)}
                    </td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>
        </>
      )}
      <OnecProduction id={r.id} prices={can('view.prices')} />
    </details>
  );
}
