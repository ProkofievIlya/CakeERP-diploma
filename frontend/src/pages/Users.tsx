import { useQuery } from '@tanstack/react-query';
import { keepPreviousData } from '@tanstack/react-query';
import { UserPlus } from 'lucide-react';
import { useState } from 'react';
import { api, qs } from '../api/client';
import { useDictionaries } from '../api/hooks';
import type { Page, User } from '../api/types';
import { Avatar } from '../components/Avatar';
import { Pagination } from '../components/Pagination';
import { Badge, Empty, PageHeader } from '../components/ui';
import { useListState } from '../components/useListState';
import { locale, t } from '../lib/i18n';
import { UserFormModal } from './UserFormModal';
import { DownloadMenu } from '../components/DownloadMenu';

const PAGE_SIZE = 50;

/** Users (administrator): who works in the system, with which role; create, edit, deactivate. */
export default function Users() {
  const { search, setSearch, debounced, page, setPage } = useListState();
  const [role, setRole] = useState('');
  const [active, setActive] = useState('true');
  const [editing, setEditing] = useState<User | null | undefined>(undefined);
  const roles = useDictionaries().data?.roles ?? {};
  const { data, error } = useQuery({
    queryKey: ['users', { search: debounced, role, active, page }],
    queryFn: () =>
      api<Page<User>>(`/users/${qs({ search: debounced, role, is_active: active, page, page_size: PAGE_SIZE })}`),
    placeholderData: keepPreviousData,
  });

  return (
    <>
      <PageHeader
        title={t('Користувачі')}
        sub={t('Працівники, їхні ролі й доступ. Нікого не видаляємо: звільненого працівника деактивують.')}
        actions={
          <button type="button" onClick={() => setEditing(null)}>
            <UserPlus size={16} /> {t('Новий користувач')}
          </button>
        }
      />
      <div className="toolbar">
        <input
          type="search"
          placeholder={t('ПІБ, логін, email, телефон…')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          aria-label={t('Роль')}
          value={role}
          onChange={(e) => {
            setRole(e.target.value);
            setPage(1);
          }}
        >
          <option value="">{t('Усі ролі')}</option>
          {Object.entries(roles).map(([k, name]) => (
            <option key={k} value={k}>
              {name}
            </option>
          ))}
        </select>
        <select
          aria-label={t('Статус')}
          value={active}
          onChange={(e) => {
            setActive(e.target.value);
            setPage(1);
          }}
        >
          <option value="true">{t('Активні')}</option>
          <option value="false">{t('Деактивовані')}</option>
          <option value="">{t('Усі')}</option>
        </select>
        <span className="muted">{data ? t('знайдено: {{n}}', { n: data.count }) : ''}</span>
        <DownloadMenu
          path="/users/"
          params={{ search: debounced, role, is_active: active }}
          name="korystuvachi"
          disabled={!data?.count}
        />
      </div>
      {error && <div className="error">{error.message}</div>}
      {data && !data.count ? (
        <Empty>{t('Нікого не знайдено')}</Empty>
      ) : (
        <div className="table-wrap">
          <table className="stack-table">
            <thead>
              <tr>
                <th>{t('Працівник')}</th>
                <th>{t('Роль')}</th>
                <th>{t('Контакти')}</th>
                <th>{t('Останній вхід')}</th>
                <th>{t('Статус')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data?.results.map((u) => (
                <tr key={u.id} className={u.is_active ? '' : 'inactive'}>
                  <td>
                    <div className="user-cell">
                      <Avatar name={u.full_name} url={u.avatar_url} size={36} />
                      <div>
                        <b>{u.full_name}</b>
                        <small>
                          {u.username}
                          {u.position ? ` · ${u.position}` : ''}
                        </small>
                      </div>
                    </div>
                  </td>
                  <td data-label={t('Роль')}>{u.role_name}</td>
                  <td data-label={t('Контакти')}>
                    {u.email || '—'}
                    {u.phone && (
                      <small className="muted" style={{ display: 'block' }}>
                        {u.phone}
                      </small>
                    )}
                  </td>
                  <td data-label={t('Останній вхід')}>
                    {u.last_login ? new Date(u.last_login).toLocaleString(locale()) : t('ще не входив')}
                  </td>
                  <td data-label={t('Статус')}>
                    {u.is_active ? <Badge kind="ok">{t('Активний')}</Badge> : <Badge>{t('Деактивований')}</Badge>}
                  </td>
                  <td className="r">
                    <button type="button" className="link" onClick={() => setEditing(u)}>
                      {t('Змінити')}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pagination page={page} pageSize={PAGE_SIZE} count={data?.count ?? 0} onPage={setPage} />
      {editing !== undefined && <UserFormModal user={editing} onClose={() => setEditing(undefined)} />}
    </>
  );
}
