import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api, ApiError, post } from '../../api/client';
import type { Schema } from '../../api/types';
import { useToast } from '../../components/toast';
import { perUnit, signedPct } from '../../lib/format';
import { locale, t } from '../../lib/i18n';

type Scenario = Schema<'Scenario'>;
type Option = Schema<'SupplierComparison'>;

const day = (d: string) => new Date(d + 'T00:00:00').toLocaleDateString(locale());

/** A trial with another supplier: an ingredient of the whole tree (also inside semi-finished products) is priced
 * at a supplier's last price instead of the cost price (docs/calc-rules.md §25). */
export function SupplierSwitch({ scenario, canEdit }: { scenario: Scenario; canEdit: boolean }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [ingredient, setIngredient] = useState('');
  const [supplier, setSupplier] = useState('');
  const { data: options } = useQuery({
    queryKey: ['scenarios', scenario.id, 'supplier-options'],
    queryFn: () => api<Option[]>(`/scenarios/${scenario.id}/supplier-options/`),
    enabled: canEdit,
  });
  const set = useMutation({
    mutationFn: (body: { ingredient: number; supplier: string | null }) =>
      post<Scenario>(`/scenarios/${scenario.id}/supplier/`, body),
    onSuccess: () => {
      setIngredient('');
      setSupplier('');
      void qc.invalidateQueries({ queryKey: ['scenarios'] });
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  const picked = options?.find((o) => String(o.ingredient) === ingredient);
  if (!canEdit && scenario.suppliers.length === 0) return null;
  return (
    <section className="supplier-switch">
      <h3>{t('Інший постачальник')}</h3>
      <p className="muted small">
        {t(
          'Сировина береться за останньою ціною обраного постачальника в усьому складі, зокрема в напівфабрикатах. Ціна, задана в рядку, важливіша.',
        )}
      </p>
      {scenario.suppliers.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t('Сировина')}</th>
                <th>{t('Постачальник')}</th>
                <th className="r">{t('Ціна')}</th>
                {canEdit && <th />}
              </tr>
            </thead>
            <tbody>
              {scenario.suppliers.map((x) => (
                <tr key={x.ingredient}>
                  <td>{x.name}</td>
                  <td>{x.supplier}</td>
                  <td className="r">
                    {perUnit(x.price, x.unit)}
                    <div className="muted small">{day(x.price_date)}</div>
                  </td>
                  {canEdit && (
                    <td className="actions">
                      <button
                        type="button"
                        className="link"
                        disabled={set.isPending}
                        onClick={() => set.mutate({ ingredient: x.ingredient, supplier: null })}
                      >
                        {t('як у собівартості')}
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {canEdit && options && options.length === 0 && (
        <p className="muted small">{t('Для сировини проробки немає цін постачальників за рік.')}</p>
      )}
      {canEdit && options && options.length > 0 && (
        <div className="inline-form">
          <select
            aria-label={t('Сировина')}
            value={ingredient}
            onChange={(e) => {
              setIngredient(e.target.value);
              setSupplier('');
            }}
          >
            <option value="">{t('Сировина…')}</option>
            {options.map((o) => (
              <option key={o.ingredient} value={o.ingredient}>
                {o.name}
              </option>
            ))}
          </select>
          <select
            aria-label={t('Постачальник')}
            value={supplier}
            disabled={!picked}
            onChange={(e) => setSupplier(e.target.value)}
          >
            <option value="">{t('Постачальник…')}</option>
            {picked?.suppliers.map((s) => (
              <option key={s.supplier} value={s.supplier}>
                {`${s.supplier}: ${perUnit(s.last_price, picked.unit)} (${signedPct(s.diff_pct)})${s.fresh ? '' : ` · ${day(s.last_date)}`}`}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!picked || !supplier || set.isPending}
            onClick={() => picked && set.mutate({ ingredient: picked.ingredient, supplier })}
          >
            {t('Брати в цього постачальника')}
          </button>
        </div>
      )}
    </section>
  );
}
