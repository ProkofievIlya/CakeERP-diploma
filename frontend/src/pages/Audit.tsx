import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api, qs } from '../api/client';
import type { Page, Schema } from '../api/types';
import { PageHeader } from '../components/ui';
import { Pagination } from '../components/Pagination';
import { locale, t } from '../lib/i18n';
import { DownloadMenu } from '../components/DownloadMenu';

type Entry = Schema<'AuditLog'>;

export default function Audit() {
  const [page, setPage] = useState(1);
  const { data } = useQuery({
    queryKey: ['audit', page],
    queryFn: () => api<Page<Entry>>(`/audit/${qs({ page })}`),
  });
  return (
    <>
      <PageHeader
        title={t('Журнал дій')}
        sub={t('Хто, коли і що змінив: створення, правки, проведення і скасування документів')}
        actions={<DownloadMenu path="/audit/" name="zhurnal-dii" disabled={!data?.count} />}
      />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Коли')}</th>
              <th>{t('Хто')}</th>
              <th>{t("Об'єкт")}</th>
              <th>{t('Дія')}</th>
            </tr>
          </thead>
          <tbody>
            {data?.results.map((e) => (
              <tr key={e.id}>
                <td>{new Date(e.at).toLocaleString(locale())}</td>
                <td>{e.user ?? '—'}</td>
                <td>
                  {e.entity_label} #{e.entity_id}
                </td>
                <td>{e.action_label}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination page={page} pageSize={50} count={data?.count ?? 0} onPage={setPage} />
    </>
  );
}
