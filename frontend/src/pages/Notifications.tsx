import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api, post } from '../api/client';
import type { Notification, Page } from '../api/types';
import { Badge, Empty, PageHeader } from '../components/ui';
import { locale, t } from '../lib/i18n';

const LEVEL = { INFO: 'info', WARNING: 'warn', DANGER: 'danger' } as const;

export default function Notifications() {
  const qc = useQueryClient();
  const { data } = useQuery({
    queryKey: ['notifications', 'all'],
    queryFn: () => api<Page<Notification>>('/notifications/'),
  });
  const readAll = useMutation({
    mutationFn: () => post('/notifications/read-all/'),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  });
  const read = useMutation({
    mutationFn: (id: number) => post(`/notifications/${id}/read/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  });
  return (
    <>
      <PageHeader
        title={t('Сповіщення')}
        actions={
          <button type="button" className="secondary" onClick={() => readAll.mutate()}>
            {t('Позначити всі прочитаними')}
          </button>
        }
      />
      <div className="card">
        {data?.results.map((n) => (
          <div key={n.id} className={`notif ${n.is_read ? '' : 'unread'}`}>
            <Badge kind={LEVEL[n.level]}>{new Date(n.created_at).toLocaleDateString(locale())}</Badge>
            <div style={{ flex: 1 }}>
              <div className="title">{n.title}</div>
              <div className="muted pre-line">{n.body}</div>
            </div>
            {n.link && (
              <Link to={n.link} onClick={() => !n.is_read && read.mutate(n.id)}>
                {t('Відкрити')}
              </Link>
            )}
            {!n.is_read && (
              <button type="button" className="link" onClick={() => read.mutate(n.id)}>
                {t('прочитано')}
              </button>
            )}
          </div>
        ))}
        {data?.count === 0 && <Empty>{t('Сповіщень немає')}</Empty>}
      </div>
    </>
  );
}
