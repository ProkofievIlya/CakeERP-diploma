import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, qs } from '../api/client';
import type { Page, Schema } from '../api/types';
import { Pagination } from '../components/Pagination';
import { useListState } from '../components/useListState';
import { Badge, Empty, PageHeader, Tabs } from '../components/ui';
import { money, num } from '../lib/format';
import { t } from '../lib/i18n';
import { DownloadMenu } from '../components/DownloadMenu';
import MarginRisk from './costing/MarginRisk';

type Row = Schema<'CostingRow'>;
const PAGE_SIZE = 50;

/** Register of costings: planned cost and price of every production recipe, printable cards. */
export default function Costing() {
  const { search, setSearch, debounced, page, setPage } = useListState();
  const [kind, setKind] = useState('PRODUCT');
  const [params, setParams] = useSearchParams();
  const view = params.get('view') === 'margin' ? 'margin' : 'cost';
  const list = useQuery({
    queryKey: ['recipes', 'costing', debounced, kind, page],
    queryFn: () =>
      api<Page<Row>>(`/recipes/costing/${qs({ search: debounced || undefined, kind: kind || undefined, page })}`),
    placeholderData: keepPreviousData,
    enabled: view === 'cost',
  });
  return (
    <>
      <PageHeader
        title={t('Калькуляції')}
        sub={t(
          'Планова собівартість за чинною версією рецептури й останніми цінами з 1С. Калькуляційна карта й техкарта — у PDF для друку й погодження.',
        )}
      />
      <Tabs
        tabs={[
          ['cost', t('Собівартість')],
          ['margin', t('Маржа')],
        ]}
        value={view}
        onChange={(v) => setParams(v === 'margin' ? { view: 'margin' } : {}, { replace: true })}
      />
      {view === 'margin' ? (
        <>
          <div className="toolbar">
            <input
              type="search"
              placeholder={t('Пошук')}
              aria-label={t('Пошук')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <MarginRisk search={debounced} />
        </>
      ) : (
        costView()
      )}
    </>
  );

  function costView() {
    return (
      <>
        <div className="toolbar">
          <input
            type="search"
            placeholder={t('Пошук')}
            aria-label={t('Пошук')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <select
            value={kind}
            aria-label={t('Вид')}
            onChange={(e) => {
              setKind(e.target.value);
              setPage(1);
            }}
          >
            <option value="PRODUCT">{t('Вироби')}</option>
            <option value="SEMI">{t('Напівфабрикати')}</option>
            <option value="">{t('Вироби і напівфабрикати')}</option>
          </select>
          {list.data && <span className="muted">{t('знайдено: {{n}}', { n: list.data.count })}</span>}
          <DownloadMenu
            path="/recipes/costing/"
            params={{ search: debounced, kind }}
            name="kalkuliatsii"
            disabled={!list.data?.count}
          />
        </div>
        {list.error && <div className="error">{list.error.message}</div>}
        {list.data?.count === 0 ? (
          <Empty>{t('Нічого не знайдено')}</Empty>
        ) : (
          <div className="table-wrap">
            <table className="stack-table">
              <thead>
                <tr>
                  <th>{t('Найменування')}</th>
                  <th>{t('Версія')}</th>
                  <th className="r">{t('За 1 кг')}</th>
                  <th className="r">{t('Повна собівартість')}</th>
                  <th className="r">{t('Ціна продажу')}</th>
                  <th className="r">{t('Маржа, %')}</th>
                  <th className="r" title={t('на скільки % може подорожчати сировина, поки маржа не стане нульовою')}>
                    {t('Запас до збитку, %')}
                  </th>
                  <th>{t('Документи')}</th>
                </tr>
              </thead>
              <tbody>
                {list.data?.results.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <Link to={`/recipes/${r.id}`}>{r.name}</Link>
                      {!r.complete && (
                        <div>
                          <Badge kind="warn">{t('неповна: зауважень {{n}}', { n: r.issues })}</Badge>
                        </div>
                      )}
                    </td>
                    <td data-label={t('Версія')}>{r.version ? `v${r.version}` : '—'}</td>
                    <td data-label={t('За 1 кг')} className="r">
                      {money(r.cost_per_kg)}
                    </td>
                    <td data-label={t('Повна собівартість')} className="r">
                      {money(r.full_cost)}{' '}
                      <span className="muted small">{r.basis === 'pcs' ? t('/шт') : t('/кг')}</span>
                    </td>
                    <td data-label={t('Ціна продажу')} className="r">
                      {money(r.actual_price)}
                      {r.price_type && <div className="muted small">{r.price_type}</div>}
                    </td>
                    <td data-label={t('Маржа, %')} className="r">
                      {num(r.margin_pct, 2)}
                    </td>
                    <td data-label={t('Запас до збитку, %')} className="r">
                      {num(r.breakeven_pct, 1)}
                    </td>
                    <td className="actions docs-cell">
                      <DownloadMenu
                        inline
                        doc={`/recipes/${r.id}/costing-card/`}
                        label={t('Калькуляція')}
                        name="kalkuliatsiia"
                      />
                      <DownloadMenu
                        inline
                        doc={`/recipes/${r.id}/signoff-card/`}
                        label={t('На підпис')}
                        name="kalkuliatsiia-na-pidpys"
                      />
                      <DownloadMenu inline doc={`/recipes/${r.id}/tech-card/`} label={t('Техкарта')} name="tekhkarta" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Pagination page={page} pageSize={PAGE_SIZE} count={list.data?.count ?? 0} onPage={setPage} />
      </>
    );
  }
}
