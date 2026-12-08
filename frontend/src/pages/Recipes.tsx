import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useRecipes } from '../api/hooks';
import { useAuth } from '../auth/useAuth';
import { PageHeader } from '../components/ui';
import { Pagination } from '../components/Pagination';
import { useListState } from '../components/useListState';
import { t } from '../lib/i18n';
import { DownloadMenu } from '../components/DownloadMenu';

const KIND: Record<string, string> = { PRODUCT: 'Виріб', SEMI: 'Напівфабрикат' };
const PAGE_SIZE = 50;

export default function Recipes() {
  const { can } = useAuth();
  const { search, setSearch, debounced, page, setPage } = useListState();
  const [kind, setKind] = useState('');
  const [scope, setScope] = useState('PRODUCTION');
  const { data, error } = useRecipes({ search: debounced, kind, scope, page, page_size: PAGE_SIZE });
  const onFilter = (fn: (v: string) => void) => (e: React.ChangeEvent<HTMLSelectElement>) => {
    fn(e.target.value);
    setPage(1);
  };
  return (
    <>
      <PageHeader
        title={t('Рецептури')}
        sub={t('Вироби і напівфабрикати: версії, склад, собівартість')}
        actions={
          can('view.prices') && (
            <Link className="btn secondary" to="/integration/drafts">
              {t('Розбір чернеток')}
            </Link>
          )
        }
      />
      <div className="toolbar">
        <input type="search" placeholder={t('Пошук')} value={search} onChange={(e) => setSearch(e.target.value)} />
        <select value={kind} onChange={onFilter(setKind)}>
          <option value="">{t('Вироби і напівфабрикати')}</option>
          <option value="PRODUCT">{t('Вироби')}</option>
          <option value="SEMI">{t('Напівфабрикати')}</option>
        </select>
        {can('view.lab') && (
          <select value={scope} onChange={onFilter(setScope)}>
            <option value="PRODUCTION">{t('Виробництво')}</option>
            <option value="LAB">{t('Лабораторія')}</option>
          </select>
        )}
        <span className="muted">{data ? t('знайдено: {{n}}', { n: data.count }) : ''}</span>
        <DownloadMenu
          path="/recipes/"
          params={{ search: debounced, kind, scope }}
          name="retseptury"
          disabled={!data?.count}
        />
      </div>
      {error && <div className="error">{error.message}</div>}
      <div className="table-wrap">
        <table className="stack-table">
          <thead>
            <tr>
              <th>{t('Найменування')}</th>
              <th>{t('Вид')}</th>
              <th>{t('Категорія')}</th>
              <th>{t('Версія')}</th>
            </tr>
          </thead>
          <tbody>
            {data?.results.map((r) => (
              <tr key={r.id}>
                <td>
                  <Link to={`/recipes/${r.id}`}>{r.name}</Link>
                  {r.other_names.length > 0 && (
                    <div className="muted small">{t('інші назви: {{names}}', { names: r.other_names.join('; ') })}</div>
                  )}
                </td>
                <td data-label={t('Вид')}>{KIND[r.kind] ? t(KIND[r.kind]) : r.kind}</td>
                <td data-label={t('Категорія')}>{r.category_name ?? ''}</td>
                <td data-label={t('Версія')}>{r.current_version ? `v${r.current_version.no}` : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination page={page} pageSize={PAGE_SIZE} count={data?.count ?? 0} onPage={setPage} />
    </>
  );
}
