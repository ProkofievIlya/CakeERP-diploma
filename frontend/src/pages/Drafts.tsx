import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api, ApiError, post, qs } from '../api/client';
import type { Page, Schema } from '../api/types';
import { useAuth } from '../auth/useAuth';
import { Pagination } from '../components/Pagination';
import { useToast } from '../components/toast';
import { Badge, Empty, PageHeader, Tabs } from '../components/ui';
import { useListState } from '../components/useListState';
import { num, unitLabel } from '../lib/format';
import { t } from '../lib/i18n';
import { DownloadMenu } from '../components/DownloadMenu';

type Row = Schema<'DraftRow'>;
type Summary = Schema<'DraftSummary'>;
type Result = Schema<'ApproveDraftsResult'>;
type Filter = 'ready' | 'issues' | 'all';
type Sort = 'output' | 'name';
const PAGE_SIZE = 50;
const KIND: Record<string, string> = { PRODUCT: 'Виріб', SEMI: 'Напівфабрикат' };

/** Review of recipe drafts that came from 1C: which are ready for approval, which need attention and why. */
export default function Drafts() {
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const { search, setSearch, debounced, page, setPage } = useListState();
  const [filter, setFilter] = useState<Filter>('ready');
  const [reason, setReason] = useState('');
  const [sort, setSort] = useState<Sort>('output');
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [result, setResult] = useState<Result | null>(null);

  const summary = useQuery({
    queryKey: ['drafts', 'summary'],
    queryFn: () => api<Summary>('/recipe-versions/drafts-summary/'),
  });
  const list = useQuery({
    queryKey: ['drafts', 'list', filter, reason, debounced, page, sort],
    queryFn: () =>
      api<Page<Row>>(
        `/recipe-versions/drafts/${qs({
          ready: filter === 'all' ? undefined : filter === 'ready' ? 'true' : 'false',
          reason: filter === 'issues' ? reason : undefined,
          search: debounced,
          sort: sort === 'output' ? 'output' : undefined,
          page,
          page_size: PAGE_SIZE,
        })}`,
      ),
    placeholderData: keepPreviousData,
  });
  const approve = useMutation({
    mutationFn: (versions: number[] | null) =>
      post<Result>('/recipe-versions/approve-drafts/', versions ? { versions } : {}),
    onSuccess: (r) => {
      setResult(r);
      setSelected(new Set());
      toast(t('Затверджено чернеток: {{n}}', { n: r.approved }));
      qc.invalidateQueries({ queryKey: ['drafts'] });
      qc.invalidateQueries({ queryKey: ['recipes'] });
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });

  const canApprove = can('recipe.approve');
  const rows = list.data?.results ?? [];
  const readyOnPage = rows.filter((r) => r.ready).map((r) => r.version);
  const toggle = (id: number) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const approveAll = () => {
    const n = summary.data?.ready ?? 0;
    if (window.confirm(t('Затвердити всі готові чернетки ({{n}})? Кожна стане чинною версією рецептури.', { n })))
      approve.mutate(null);
  };
  const s = summary.data;

  return (
    <>
      <PageHeader
        title={t('Розбір чернеток')}
        sub={t(
          'Чернетки рецептур з 1С і з файлу технолога. «Готова» — без жодного зауваження розрахунку: є всі ціни, вихід задано, сировина зіставлена з 1С.',
        )}
        actions={
          canApprove && s && s.ready > 0 ? (
            <button type="button" disabled={approve.isPending} onClick={approveAll}>
              {t('Затвердити всі готові ({{n}})', { n: s.ready })}
            </button>
          ) : undefined
        }
      />
      {s && (
        <div className="kpis three">
          <div className="kpi">
            <span className="kpi-label">{t('Чернеток')}</span>
            <b>{s.total}</b>
          </div>
          <div className="kpi">
            <span className="kpi-label">{t('Готові до затвердження')}</span>
            <b>{s.ready}</b>
          </div>
          <div className="kpi">
            <span className="kpi-label">{t('Із зауваженнями')}</span>
            <b>{s.with_issues}</b>
          </div>
        </div>
      )}
      <Tabs<Filter>
        tabs={[
          ['ready', t('Готові')],
          ['issues', t('Із зауваженнями')],
          ['all', t('Усі')],
        ]}
        value={filter}
        onChange={(v) => {
          setFilter(v);
          setPage(1);
          setSelected(new Set());
        }}
      />
      <div className="toolbar">
        <input
          type="search"
          placeholder={t('Пошук за назвою')}
          aria-label={t('Пошук за назвою')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        {filter === 'issues' && s && (
          <select
            aria-label={t('Причина')}
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
              setPage(1);
            }}
          >
            <option value="">{t('Усі причини')}</option>
            {s.reasons.map((r) => (
              <option key={r.code} value={r.code}>
                {r.text} — {r.count}
              </option>
            ))}
          </select>
        )}
        <select
          aria-label={t('Порядок')}
          value={sort}
          onChange={(e) => {
            setSort(e.target.value as Sort);
            setPage(1);
          }}
        >
          <option value="output">{t('Спершу найбільший випуск')}</option>
          <option value="name">{t('За назвою')}</option>
        </select>
        {list.data && <span className="muted">{t('знайдено: {{n}}', { n: list.data.count })}</span>}
        {canApprove && selected.size > 0 && (
          <button type="button" disabled={approve.isPending} onClick={() => approve.mutate([...selected])}>
            {t('Затвердити вибрані ({{n}})', { n: selected.size })}
          </button>
        )}
        <DownloadMenu
          path="/recipe-versions/drafts/"
          params={{
            ready: filter === 'all' ? undefined : filter === 'ready' ? 'true' : 'false',
            reason: filter === 'issues' ? reason : undefined,
            search: debounced,
            sort: sort === 'output' ? 'output' : undefined,
          }}
          name="chernetky"
          disabled={!list.data?.count}
        />
      </div>
      {result && result.skipped.length > 0 && (
        <div className="card">
          <b>{t('Пропущено: {{n}}', { n: result.skipped.length })}</b>
          <ul className="small">
            {result.skipped.slice(0, 20).map((x) => (
              <li key={x.version}>
                {x.name} — {x.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      {list.data?.count === 0 ? (
        <Empty>{filter === 'ready' ? t('Готових чернеток немає') : t('Чернеток немає')}</Empty>
      ) : (
        <div className="table-wrap">
          {rows.length > 0 && rows.every((r) => r.output_month == null) && (
            <p className="muted small">
              {t(
                'Випуск за місяць для цих рецептур з 1С ще не надходив: колонка «Випуск / міс.» заповниться після обміну, що передає випуск продукції з 1С.',
              )}
            </p>
          )}
          <table>
            <thead>
              <tr>
                {canApprove && (
                  <th>
                    <input
                      type="checkbox"
                      aria-label={t('Вибрати всі готові на сторінці')}
                      checked={readyOnPage.length > 0 && readyOnPage.every((v) => selected.has(v))}
                      onChange={(e) =>
                        setSelected(e.target.checked ? new Set([...selected, ...readyOnPage]) : new Set())
                      }
                    />
                  </th>
                )}
                <th>{t('Найменування')}</th>
                <th>{t('Вид')}</th>
                <th>{t('Версія')}</th>
                <th className="num" title={t('Середній випуск за місяць з 1С (останні 3 місяці)')}>
                  {t('Випуск / міс.')}
                </th>
                <th>{t('Стан')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.version}>
                  {canApprove && (
                    <td>
                      <input
                        type="checkbox"
                        aria-label={t('Вибрати «{{name}}»', { name: r.name })}
                        disabled={!r.ready}
                        checked={selected.has(r.version)}
                        onChange={() => toggle(r.version)}
                      />
                    </td>
                  )}
                  <td>
                    <Link to={`/recipes/${r.recipe}`}>{r.name}</Link>
                    {r.comment && <div className="muted small">{r.comment}</div>}
                  </td>
                  <td>{KIND[r.kind] ? t(KIND[r.kind]) : r.kind}</td>
                  <td>v{r.no}</td>
                  <td className="num">
                    {r.output_month == null ? '—' : `${num(r.output_month, 0)} ${unitLabel(r.output_unit)}`}
                  </td>
                  <td>
                    {r.ready ? (
                      <Badge kind="ok">{t('Готова')}</Badge>
                    ) : (
                      <>
                        <Badge kind="warn">{t('зауважень: {{n}}', { n: r.issue_count })}</Badge>
                        <ul className="small muted">
                          {r.issues.map((x) => (
                            <li key={x}>{x}</li>
                          ))}
                        </ul>
                      </>
                    )}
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
