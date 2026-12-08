import { useQuery } from '@tanstack/react-query';
import { api, ApiError, qs } from '../../api/client';
import type { Schema } from '../../api/types';
import { Modal } from '../../components/Modal';
import { Sparkline } from '../../components/Sparkline';
import { Empty } from '../../components/ui';
import { num, perUnit, signedPct } from '../../lib/format';
import { locale, t } from '../../lib/i18n';
import { LevelBadge } from './LevelBadge';
import { DownloadMenu } from '../../components/DownloadMenu';

type Row = Schema<'SupplierHistory'>;

/** A supplier's purchases for a year: the prices of every ingredient over time and how stable they are. */
export function SupplierHistoryModal({ supplier, onClose }: { supplier: string; onClose: () => void }) {
  const { data, error } = useQuery({
    queryKey: ['analytics', 'supplier-history', supplier],
    queryFn: () => api<Row[]>(`/analytics/supplier-history/${qs({ supplier })}`),
    retry: false,
  });
  return (
    <Modal title={t('Історія закупівель: {{name}}', { name: supplier })} onClose={onClose} className="modal-wide">
      <div className="toolbar">
        <span className="muted small">
          {t('За рік, з аналітичної бази. Сировина з найбільшою кількістю закупівель — першою.')}
        </span>
        <DownloadMenu
          path="/analytics/supplier-history/"
          params={{ supplier }}
          name="zakupivli-postachalnyka"
          disabled={!data?.length}
        />
      </div>
      {error && <div className="box warn">{error instanceof ApiError ? error.message : String(error)}</div>}
      {data && data.length === 0 && <Empty>{t('Закупівель за рік немає')}</Empty>}
      {data && data.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t('Сировина')}</th>
                <th>{t('Динаміка')}</th>
                <th className="r">{t('Перша → остання ціна')}</th>
                <th className="r">{t('Зміна')}</th>
                <th className="r">{t('Найбільше підвищення')}</th>
                <th>{t('Ціни')}</th>
                <th className="r">{t('Закупівель')}</th>
              </tr>
            </thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.ingredient_id}>
                  <td>
                    {r.ingredient}
                    <div className="muted small">
                      {t('остання: {{date}}', {
                        date: new Date(r.last_date + 'T00:00:00').toLocaleDateString(locale()),
                      })}
                    </div>
                  </td>
                  <td>
                    <Sparkline values={r.history.map((h) => Number(h.price))} label={r.ingredient} />
                  </td>
                  <td className="r">
                    {perUnit(r.first_price, r.unit)} → {perUnit(r.last_price, r.unit)}
                  </td>
                  <td className={`r ${Number(r.change_pct) > 0 ? 'warn' : ''}`}>{signedPct(r.change_pct)}</td>
                  <td className="r">{r.max_rise_pct == null ? '—' : `${num(r.max_rise_pct, 1)} %`}</td>
                  <td>
                    <LevelBadge level={r.level} />
                    {r.cv_pct != null && <div className="muted small">{`${num(r.cv_pct, 1)} %`}</div>}
                  </td>
                  <td className="r">{r.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Modal>
  );
}
