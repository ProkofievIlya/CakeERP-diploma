import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api, ApiError, qs } from '../api/client';
import type { Schema } from '../api/types';
import { Badge, Empty, PageHeader, Tabs } from '../components/ui';
import { Pagination } from '../components/Pagination';
import { useListState } from '../components/useListState';
import { num, perUnit, signedMoney, signedPct, unitLabel } from '../lib/format';
import { locale, t } from '../lib/i18n';
import { SupplierHistoryModal } from './suppliers/SupplierHistoryModal';
import { SupplierPricesModal } from './SupplierPricesModal';
import { LevelBadge } from './suppliers/LevelBadge';
import { DownloadMenu } from '../components/DownloadMenu';

type Row = Schema<'SupplierComparison'>;
type Stability = Schema<'SupplierStability'>;
type View = 'compare' | 'stability';

const PAGE_SIZE = 50;
const ONLY: Array<[string, string]> = [
  ['', 'Уся сировина з постачальниками'],
  ['cheaper', 'Є дешевше, ніж у собівартості'],
  ['multi', 'Два й більше актуальних постачальники'],
  ['rose', 'Хтось підняв ціну за 30 днів'],
];

const date = (d: string | null | undefined) => (d ? new Date(d + 'T00:00:00').toLocaleDateString(locale()) : '—');

/** Price comparison: who is cheaper for each ingredient, who raised the price, the money it means per month. */
function Comparison() {
  const { search, setSearch, debounced, page, setPage } = useListState();
  const [only, setOnly] = useState('');
  const [open, setOpen] = useState<Row | null>(null);
  const { data, error, isFetching } = useQuery({
    queryKey: ['supplier-comparison', debounced, only, page],
    queryFn: () =>
      api<Schema<'SupplierComparisonPage'>>(
        `/ingredients/supplier-comparison/${qs({ search: debounced, only, page, page_size: PAGE_SIZE })}`,
      ),
  });
  return (
    <>
      <div className="toolbar">
        <input
          type="search"
          placeholder={t('Пошук сировини')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          value={only}
          aria-label={t('Показати')}
          onChange={(e) => {
            setOnly(e.target.value);
            setPage(1);
          }}
        >
          {ONLY.map(([k, label]) => (
            <option key={k} value={k}>
              {t(label)}
            </option>
          ))}
        </select>
        <span className="muted">{data ? t('знайдено: {{n}}', { n: data.count }) : ''}</span>
        {isFetching && <span className="muted">…</span>}
        <DownloadMenu
          path="/ingredients/supplier-comparison/"
          params={{ search: debounced, only }}
          name="postachalnyky"
          disabled={!data?.count}
        />
      </div>
      <p className="muted small">
        {t(
          'Ціни — з прибуткових накладних 1С за рік. У порівнянні — закупівлі не старші за 90 днів. Економія за місяць = потреба за випуском з 1С × різниця з ціною собівартості.',
        )}
      </p>
      {error && <div className="error">{error.message}</div>}
      {data && data.results.length === 0 && <Empty>{t('Нічого не знайдено')}</Empty>}
      {data && data.results.length > 0 && (
        <div className="table-wrap">
          <table className="suppliers-table">
            <thead>
              <tr>
                <th>{t('Сировина')}</th>
                <th className="r">{t('Ціна собівартості')}</th>
                <th>{t('Найдешевший')}</th>
                <th>{t('Постачальники')}</th>
                <th className="r">{t('Потреба за місяць')}</th>
                <th className="r">{t('За місяць')}</th>
              </tr>
            </thead>
            <tbody>
              {data.results.map((r) => (
                <tr key={r.ingredient}>
                  <td>
                    <button type="button" className="link" onClick={() => setOpen(r)}>
                      {r.name}
                    </button>
                  </td>
                  <td className="r">{r.current_price ? perUnit(r.current_price, r.unit) : t('немає ціни')}</td>
                  <td>
                    {r.best_supplier ? (
                      <>
                        {r.best_supplier}
                        <div className="muted small">
                          {perUnit(r.best_price, r.unit)}{' '}
                          <span
                            className={Number(r.best_diff_pct) < 0 ? 'ok' : Number(r.best_diff_pct) > 0 ? 'warn' : ''}
                          >
                            {signedPct(r.best_diff_pct)}
                          </span>
                        </div>
                      </>
                    ) : (
                      <span className="muted">{t('немає свіжих закупівель')}</span>
                    )}
                  </td>
                  <td>
                    <ul className="supplier-chips">
                      {r.suppliers.map((s) => (
                        <li key={s.supplier} className={s.fresh ? undefined : 'muted'}>
                          {s.supplier}: {perUnit(s.last_price, r.unit)}
                          {s.rose && (
                            <Badge kind="danger">
                              {t('підняв')} {signedPct(s.rise_pct)}
                            </Badge>
                          )}
                          {!s.fresh && <span className="small"> ({date(s.last_date)})</span>}
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td className="r">
                    {r.usage_month ? `${num(r.usage_month, 1)} ${unitLabel(r.unit)}` : <span className="muted">—</span>}
                  </td>
                  <td className={`r ${Number(r.best_effect_month) < 0 ? 'ok' : ''}`}>
                    {signedMoney(r.best_effect_month)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pagination page={page} pageSize={PAGE_SIZE} count={data?.count ?? 0} onPage={setPage} />
      {open && (
        <SupplierPricesModal
          item={{ id: open.ingredient, name: open.name, unit: open.unit }}
          onClose={() => setOpen(null)}
        />
      )}
    </>
  );
}

/** How reliable the suppliers' prices are over a year (the analytics database). */
function StabilityView() {
  const [open, setOpen] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const { data, error } = useQuery({
    queryKey: ['analytics', 'suppliers'],
    queryFn: () => api<Stability[]>('/analytics/suppliers/'),
    retry: false,
  });
  const rows = (data ?? []).filter((r) => r.supplier.toLowerCase().includes(search.trim().toLowerCase()));
  return (
    <>
      <div className="toolbar">
        <input
          type="search"
          placeholder={t('Пошук постачальника')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <span className="muted">{data ? t('знайдено: {{n}}', { n: rows.length }) : ''}</span>
        <DownloadMenu path="/analytics/suppliers/" name="nadiinist-postachalnykiv" disabled={!data?.length} />
      </div>
      <p className="muted small">
        {t(
          'За рік. Коливання — середній коефіцієнт варіації цін по сировині: до 5 % — стабільні, до 15 % — помірні, більше — нестабільні.',
        )}
      </p>
      {error && <div className="box warn">{error instanceof ApiError ? error.message : String(error)}</div>}
      {data && rows.length === 0 && <Empty>{t('Закупівель з постачальником за рік немає')}</Empty>}
      {rows.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t('Постачальник')}</th>
                <th>{t('Ціни')}</th>
                <th className="r">{t('Коливання')}</th>
                <th className="r">{t('Сировини')}</th>
                <th className="r">{t('Закупівель')}</th>
                <th className="r">{t('Підвищень / знижень')}</th>
                <th className="r">{t('Середня зміна')}</th>
                <th className="r">{t('Остання закупівля')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.supplier}>
                  <td>
                    <button type="button" className="link" onClick={() => setOpen(r.supplier)}>
                      {r.supplier}
                    </button>
                  </td>
                  <td>
                    <LevelBadge level={r.level} />
                  </td>
                  <td className="r">{r.cv_pct == null ? '—' : `${num(r.cv_pct, 1)} %`}</td>
                  <td className="r">{r.ingredients}</td>
                  <td className="r">{r.purchases}</td>
                  <td className="r">
                    {r.rises} / {r.falls}
                  </td>
                  <td className={`r ${Number(r.avg_change_pct) > 0 ? 'warn' : ''}`}>{signedPct(r.avg_change_pct)}</td>
                  <td className="r">{date(r.last_date)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open && <SupplierHistoryModal supplier={open} onClose={() => setOpen(null)} />}
    </>
  );
}

export default function Suppliers() {
  const [view, setView] = useState<View>('compare');
  return (
    <>
      <PageHeader
        title={t('Постачальники')}
        sub={t('Хто дешевший, хто підняв ціну, скільки це коштує на місяць і наскільки стабільні ціни')}
      />
      <Tabs<View>
        tabs={[
          ['compare', t('Порівняння цін')],
          ['stability', t('Стабільність цін')],
        ]}
        value={view}
        onChange={setView}
      />
      {view === 'compare' ? <Comparison /> : <StabilityView />}
    </>
  );
}
