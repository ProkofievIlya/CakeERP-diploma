import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api, ApiError, qs } from '../api/client';
import { LineChart } from '../charts/LineChart';
import type { CostChange, PriceChange, Schema } from '../api/types';
import { ChangeBadge } from '../components/ChangeBadge';
import { Empty, PageHeader } from '../components/ui';
import { todayIso } from '../lib/dates';
import { money, num, perUnit, unitLabel } from '../lib/format';
import { locale, t } from '../lib/i18n';
import { DownloadMenu } from '../components/DownloadMenu';

interface Changes {
  date_from: string;
  date_to: string;
  prices: PriceChange[];
  costs: CostChange[];
}
type Selected = { kind: 'price' | 'cost'; id: number; name: string };

// categorical slot 1 of the validated palette (styles.css --series-1)
const BLUE = 'var(--series-1)';
const PRESETS: Array<[number, string]> = [
  [7, '7 днів'],
  [30, '30 днів'],
  [90, '90 днів'],
  [365, 'Рік'],
];

const daysAgo = (n: number) => {
  const d = new Date();
  d.setDate(d.getDate() - (n - 1));
  return todayIso(d);
};
const daysOf = (from: string, to: string) =>
  Math.max(1, Math.round((Date.parse(to) - Date.parse(from)) / 86_400_000) + 1);

function History({ sel, days }: { sel: Selected; days: number }) {
  const path = sel.kind === 'price' ? 'price-history' : 'cost-history';
  const key = sel.kind === 'price' ? 'ingredient' : 'recipe';
  const { data, error } = useQuery({
    queryKey: ['analytics', path, sel.id, days],
    queryFn: () =>
      api<Array<Record<string, string | number | null>>>(`/analytics/${path}/${qs({ [key]: sel.id, days })}`),
    retry: false,
  });
  const field = sel.kind === 'price' ? 'price' : 'cost_per_kg';
  const rows = data ?? [];
  return (
    <section className="card chart-card">
      <header>
        <div>
          <h3>{sel.name}</h3>
          <p className="muted">
            {sel.kind === 'price' ? t('Закупівельна ціна за днями') : t('Планова собівартість 1 кг за днями')}
          </p>
        </div>
        <DownloadMenu
          path={`/analytics/${path}/`}
          params={{ [key]: sel.id, days }}
          name={sel.kind === 'price' ? 'dynamika-tsiny' : 'dynamika-sobivartosti'}
          disabled={!rows.length}
        />
      </header>
      {error ? (
        <div className="box warn">{error instanceof ApiError ? error.message : String(error)}</div>
      ) : rows.length ? (
        <LineChart
          x={rows.map((r) => String(r.date))}
          label={sel.name}
          format={(v) => money(String(v))}
          series={[
            {
              key: field,
              label: sel.kind === 'price' ? t('Ціна') : t('Собівартість'),
              color: BLUE,
              values: rows.map((r) => (r[field] == null ? null : Number(r[field]))),
            },
          ]}
        />
      ) : (
        <Empty>{data ? t('Історії за період немає') : t('Завантаження…')}</Empty>
      )}
    </section>
  );
}

type CostExplain = Schema<'CostExplain'>;

/** Why the cost per kg changed: the price effect of every raw material at the current composition. */
function Explain({ recipe, from, to }: { recipe: number; from: string; to: string }) {
  const { data, error } = useQuery({
    queryKey: ['analytics', 'cost-explain', recipe, from, to],
    queryFn: () => api<CostExplain>(`/analytics/cost-explain/${qs({ recipe, date_from: from, date_to: to })}`),
    retry: false,
  });
  if (error) return <div className="box warn">{error instanceof ApiError ? error.message : String(error)}</div>;
  if (!data) return null;
  return (
    <section className="card">
      <header className="row-between">
        <h3>
          {t('Чому змінилася собівартість')} <ChangeBadge pct={data.change_pct} />
        </h3>
        <DownloadMenu
          path="/analytics/cost-explain/"
          params={{ recipe, date_from: from, date_to: to }}
          name="chomu-zminylas-sobivartist"
        />
      </header>
      <p>
        {t('Собівартість 1 кг: {{a}} → {{b}} (різниця {{d}})', {
          a: money(data.cost_from),
          b: money(data.cost_to),
          d: money(data.delta),
        })}
      </p>
      {data.impact_month != null && (
        <p>
          <b>{t('Вплив на місячний випуск: {{m}} на місяць', { m: money(data.impact_month) })}</b>{' '}
          <span className="muted small">
            {t('(випуск з 1С ≈ {{kg}} кг/міс.)', { kg: num(data.output_kg_month, 0) })}
          </span>
        </p>
      )}
      {!data.complete && <div className="box warn">{t('Розрахунок неповний: не для всієї сировини є ціна.')}</div>}
      {data.versions.length > 0 && (
        <p className="muted small">
          {t('За період затверджено версії: {{v}}. Склад узято з чинної версії.', {
            v: data.versions.map((v) => `v${v.no}`).join(', '),
          })}
        </p>
      )}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Сировина')}</th>
              <th className="r">{t('На 1 кг')}</th>
              <th className="r">{t('Ціна було')}</th>
              <th className="r">{t('Ціна стало')}</th>
              <th className="r">{t('Внесок, ₴/кг')}</th>
              <th className="r">{t('Частка, %')}</th>
              {data.impact_month != null && <th className="r">{t('₴ на місяць')}</th>}
            </tr>
          </thead>
          <tbody>
            {data.factors.map((f) => (
              <tr key={f.ingredient}>
                <td>{f.name}</td>
                <td className="r">
                  {num(f.qty, 3)} {unitLabel(f.unit)}
                </td>
                <td className="r">{perUnit(f.price_from, f.unit)}</td>
                <td className="r">{perUnit(f.price_to, f.unit)}</td>
                <td className="r">
                  <b>{money(f.effect)}</b>
                </td>
                <td className="r">{num(f.share_pct, 1)}</td>
                {data.impact_month != null && <td className="r">{money(f.effect_month)}</td>}
              </tr>
            ))}
            <tr>
              <td colSpan={4}>{t('Інше (ручна собівартість НФ, відсутні ціни)')}</td>
              <td className="r">{money(data.other)}</td>
              <td />
              {data.impact_month != null && <td />}
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  );
}

export default function Analytics() {
  const [from, setFrom] = useState(() => daysAgo(30));
  const [to, setTo] = useState(todayIso);
  const [sel, setSel] = useState<Selected | null>(null);
  const { data, error, isFetching, isLoading } = useQuery({
    queryKey: ['analytics', 'changes', from, to],
    queryFn: () => api<Changes>(`/analytics/changes/${qs({ date_from: from, date_to: to })}`),
    placeholderData: (prev) => prev,
    retry: false,
  });
  const preset = PRESETS.find(([n]) => from === daysAgo(n) && to === todayIso())?.[0];
  const date = (d: string) => new Date(d + 'T00:00:00').toLocaleDateString(locale());

  return (
    <>
      <PageHeader
        title={t('Динаміка цін і собівартості')}
        sub={t(
          'Дані з аналітичної бази (SQLite): закупівельні ціни з 1С і щоденні знімки планової собівартості. Оберіть рядок, щоб побачити графік.',
        )}
      />
      <div className="toolbar filters" role="group" aria-label={t('Період')}>
        {PRESETS.map(([n, label]) => (
          <button
            key={n}
            type="button"
            className={preset === n ? 'chip active' : 'chip'}
            aria-pressed={preset === n}
            onClick={() => {
              setFrom(daysAgo(n));
              setTo(todayIso());
            }}
          >
            {t(label)}
          </button>
        ))}
        <label className="inline">
          {t('з')}{' '}
          <input type="date" value={from} max={to} onChange={(e) => e.target.value && setFrom(e.target.value)} />
        </label>
        <label className="inline">
          {t('по')}{' '}
          <input type="date" value={to} min={from} onChange={(e) => e.target.value && setTo(e.target.value)} />
        </label>
        <DownloadMenu
          path="/analytics/changes/"
          params={{ date_from: from, date_to: to }}
          name="zminy"
          disabled={!data || (!data.prices.length && !data.costs.length)}
        />
      </div>

      {error && (
        <div className="box warn" role="alert">
          {error instanceof ApiError ? error.message : String(error)}
        </div>
      )}
      {isLoading && <div>{t('Завантаження…')}</div>}
      {sel && <History sel={sel} days={daysOf(from, to)} />}
      {sel?.kind === 'cost' && <Explain recipe={sel.id} from={from} to={to} />}
      {data && (
        <div className={`grid2${isFetching ? ' refetching' : ''}`}>
          <section className="card">
            <h2>{t('Зміни закупівельних цін')}</h2>
            {data.prices.length === 0 ? (
              <Empty>{t('Ціни за період не змінювались')}</Empty>
            ) : (
              <div className="table-wrap">
                <table className="stack-table">
                  <thead>
                    <tr>
                      <th>{t('Сировина')}</th>
                      <th className="r">{t('Було')}</th>
                      <th className="r">{t('Стало')}</th>
                      <th className="r">{t('Зміна')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.prices.map((r) => (
                      <tr key={r.ingredient_id}>
                        <td>
                          <button
                            type="button"
                            className="link"
                            onClick={() => setSel({ kind: 'price', id: r.ingredient_id, name: r.ingredient })}
                          >
                            {r.ingredient}
                          </button>
                          <div className="muted small">
                            {date(r.first_date)} → {date(r.last_date)}
                          </div>
                        </td>
                        <td className="r" data-label={t('Було')}>
                          {perUnit(r.first_price, r.unit)}
                        </td>
                        <td className="r" data-label={t('Стало')}>
                          {perUnit(r.last_price, r.unit)}
                        </td>
                        <td className="r" data-label={t('Зміна')}>
                          <ChangeBadge pct={r.change_pct} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section className="card">
            <h2>{t('Зміни планової собівартості, за 1 кг')}</h2>
            {data.costs.length === 0 ? (
              <Empty>{t('Собівартість за період не змінювалась')}</Empty>
            ) : (
              <div className="table-wrap">
                <table className="stack-table">
                  <thead>
                    <tr>
                      <th>{t('Рецептура')}</th>
                      <th className="r">{t('Було')}</th>
                      <th className="r">{t('Стало')}</th>
                      <th className="r">{t('Зміна')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.costs.map((r) => (
                      <tr key={r.recipe_id}>
                        <td>
                          <button
                            type="button"
                            className="link"
                            onClick={() => setSel({ kind: 'cost', id: r.recipe_id, name: r.recipe })}
                          >
                            {r.recipe}
                          </button>
                          {!r.complete && <div className="muted small">{t('неповна собівартість')}</div>}
                        </td>
                        <td className="r" data-label={t('Було')}>
                          {money(r.first_cost)}
                        </td>
                        <td className="r" data-label={t('Стало')}>
                          {money(r.last_cost)}
                        </td>
                        <td className="r" data-label={t('Зміна')}>
                          <ChangeBadge pct={r.change_pct} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}
    </>
  );
}
