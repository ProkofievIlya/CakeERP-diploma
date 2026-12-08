import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../api/client';
import type { Schema } from '../../api/types';
import { money, num, signedPct, unitLabel } from '../../lib/format';
import { t } from '../../lib/i18n';

type Production = Schema<'OnecProduction'>;

const month = (iso: string) => {
  const [y, m] = iso.split('-');
  return `${m}.${y}`;
};

/** Production of a product by 1C data, so the technologist does not open 1C: norm vs actual consumption of
 * every component per month, defects with reasons and the cost that 1C calculates next to the planned one. */
export function OnecProduction({ id, prices }: { id: number; prices: boolean }) {
  const { data } = useQuery({
    queryKey: ['recipes', String(id), 'onec-production'],
    queryFn: () => api<Production>(`/recipes/${id}/onec-production/`),
  });
  const [picked, setPicked] = useState<string | null>(null);
  if (!data || (!data.facts.length && !data.defects.length && !data.costs.length)) return null;
  const current = data.facts.find((m) => m.month === picked) ?? data.facts[0];
  const flagged = current?.lines.filter((l) => l.flag).length ?? 0;
  return (
    <>
      {current && (
        <>
          <header className="row-between">
            <h3>
              {t('Норма і факт витрат')}{' '}
              {flagged > 0 && <span className="badge warn">{t('відхилень ≥ 5 %: {{n}}', { n: flagged })}</span>}
            </h3>
            <select value={current.month} aria-label={t('Місяць')} onChange={(e) => setPicked(e.target.value)}>
              {data.facts.map((m) => (
                <option key={m.month} value={m.month}>
                  {month(m.month)}
                </option>
              ))}
            </select>
          </header>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t('Складник')}</th>
                  <th className="r">{t('Норма')}</th>
                  <th className="r">{t('Факт')}</th>
                  <th className="r">{t('Відхилення')}</th>
                  <th className="r">{t('Відходи')}</th>
                </tr>
              </thead>
              <tbody>
                {current.lines.map((l) => (
                  <tr key={l.item_name} className={l.flag ? 'warn' : ''}>
                    <td>{l.semi ? <Link to={`/recipes/${l.semi}`}>{l.item_name}</Link> : l.item_name}</td>
                    <td className="r">
                      {num(l.norm_qty, 3)} {unitLabel(l.unit)}
                    </td>
                    <td className="r">
                      {num(l.qty, 3)} {unitLabel(l.unit)}
                    </td>
                    <td className="r">{l.deviation_pct != null ? signedPct(l.deviation_pct) : '—'}</td>
                    <td className="r">{l.waste_qty && Number(l.waste_qty) ? num(l.waste_qty, 3) : ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {data.defects.length > 0 && (
        <>
          <h3>{t('Брак і списання')}</h3>
          <ul className="mini-list">
            {data.defects.slice(0, 12).map((d) => (
              <li key={`${d.month}-${d.origin}-${d.reason}`}>
                <span>
                  {month(d.month)} · {d.origin === 'WRITEOFF' ? t('списання') : t('брак у виробництві')}
                  {d.reason ? `: ${d.reason}` : ''}
                </span>
                <b>{num(d.qty, 1)}</b>
              </li>
            ))}
          </ul>
        </>
      )}
      {data.costs.length > 0 && prices && (
        <>
          <h3>{t('Собівартість у 1С')}</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t('Місяць')}</th>
                  <th className="r">{t('Випуск')}</th>
                  <th className="r">{t('Собівартість 1С')}</th>
                  <th className="r">{t('з них сировина')}</th>
                  <th className="r">{t('Планова (CakeERP)')}</th>
                  <th className="r">{t('Різниця')}</th>
                </tr>
              </thead>
              <tbody>
                {data.costs.map((c) => (
                  <tr key={c.month}>
                    <td>{month(c.month)}</td>
                    <td className="r">
                      {num(c.qty, 0)} {unitLabel(c.unit)}
                    </td>
                    <td className="r">{money(c.unit_cost)}</td>
                    <td className="r">{money(c.materials)}</td>
                    <td className="r">{money(c.planned_full_cost)}</td>
                    <td className="r">{c.planned_diff_pct != null ? signedPct(c.planned_diff_pct) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted small">
            {t('Різниця — собівартість 1С проти планової повної собівартості програми за чинною рецептурою.')}
          </p>
        </>
      )}
    </>
  );
}
