import { useState } from 'react';
import { useLabelJobs } from '../../api/labels';
import { Pagination } from '../../components/Pagination';
import { Empty } from '../../components/ui';
import { t } from '../../lib/i18n';
import { VerdictBadge } from './shared';
import { KIND_TITLE, STATUS_TITLE } from './helpers';

const PAGE_SIZE = 20;

/** All checks of the user (a head technologist sees everyone's), newest first. */
export function History({ onOpen }: { onOpen: (id: number) => void }) {
  const [kind, setKind] = useState('');
  const [page, setPage] = useState(1);
  const { data, error } = useLabelJobs({ kind: kind || undefined, page, pageSize: PAGE_SIZE });
  if (error) return <div className="error">{error.message}</div>;
  return (
    <div className="card">
      <div className="toolbar">
        <select
          aria-label={t('Вид перевірки')}
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setPage(1);
          }}
        >
          <option value="">{t('Усі перевірки')}</option>
          {Object.entries(KIND_TITLE).map(([k, title]) => (
            <option key={k} value={k}>
              {t(title)}
            </option>
          ))}
        </select>
      </div>
      {data?.count === 0 && <Empty>{t('Перевірок ще немає')}</Empty>}
      {data && data.count > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t('Коли')}</th>
                <th>{t('Що')}</th>
                <th>{t('Файли')}</th>
                <th>{t('Хто')}</th>
                <th>{t('Результат')}</th>
              </tr>
            </thead>
            <tbody>
              {data.results.map((j) => (
                <tr key={j.id} className="clickable" onClick={() => onOpen(j.id)}>
                  <td className="small">{new Date(j.created_at).toLocaleString()}</td>
                  <td>{t(KIND_TITLE[j.kind] ?? 'Перевірка')}</td>
                  <td>
                    <button type="button" className="link">
                      {j.title}
                    </button>
                  </td>
                  <td className="small">{j.created_by_name}</td>
                  <td>
                    {j.status === 'done' ? (
                      <VerdictBadge verdict={j.verdict} kind={j.kind} />
                    ) : (
                      <span className="muted small">
                        {t(STATUS_TITLE[j.status])}
                        {j.status === 'running' && ` · ${Math.round(j.progress * 100)}%`}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && <Pagination page={page} pageSize={PAGE_SIZE} count={data.count} onPage={setPage} />}
    </div>
  );
}
