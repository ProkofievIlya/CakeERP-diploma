import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { ApiError, patch } from '../../api/client';
import type { Schema } from '../../api/types';
import { useAuth } from '../../auth/useAuth';
import { useToast } from '../../components/toast';
import { money, num, toDecimal } from '../../lib/format';
import { t } from '../../lib/i18n';

type Pricing = Schema<'PlannedPricing'>;

/** Margin of a new product before 1C has its sale price (calc §30): planned price per 1 kg without VAT against
 * the full cost of the trial, the price for a target margin and the price of similar products from 1C. */
export function PlannedPrice({ id, p }: { id: number; p: Pricing }) {
  const toast = useToast();
  const qc = useQueryClient();
  const canEdit = useAuth().can('trial.edit');
  const [price, setPrice] = useState(p.planned_price ?? '');
  const [target, setTarget] = useState(p.target_margin_pct ?? '');
  const dirty = price !== (p.planned_price ?? '') || target !== (p.target_margin_pct ?? '');
  const save = useMutation({
    mutationFn: () =>
      patch(`/scenarios/${id}/`, {
        planned_price: price ? toDecimal(price) : null,
        target_margin_pct: target ? toDecimal(target) : null,
      }),
    onSuccess: () => {
      toast(t('Планову ціну збережено'));
      void qc.invalidateQueries({ queryKey: ['scenarios', id, 'compare'] });
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  const similar =
    p.similar_price_per_kg &&
    t('схожі вироби з 1С ({{by}}, {{n}} шт): {{price}} за 1 кг', {
      by: p.similar_by === 'brand' ? t('та сама марка') : t('та сама категорія'),
      n: p.similar_count,
      price: money(p.similar_price_per_kg),
    });
  return (
    <section>
      <h3>{t('Планова ціна продажу')}</h3>
      <p className="muted small">
        {t('Для нового виробу, поки в 1С немає ціни: усе за 1 кг, без ПДВ.')}{' '}
        {p.recipe_price_per_kg && t('Ціна рецептури в 1С: {{price}} за 1 кг.', { price: money(p.recipe_price_per_kg) })}
      </p>
      <div className="toolbar">
        <label>
          {t('Ціна за 1 кг')}{' '}
          <input
            inputMode="decimal"
            style={{ width: '7em' }}
            value={price}
            disabled={!canEdit}
            placeholder={p.similar_price_per_kg ?? ''}
            onChange={(e) => setPrice(e.target.value)}
          />
        </label>
        <label>
          {t('Бажана маржа, %')}{' '}
          <input
            inputMode="decimal"
            style={{ width: '5em' }}
            value={target}
            disabled={!canEdit}
            onChange={(e) => setTarget(e.target.value)}
          />
        </label>
        {canEdit && (
          <button type="button" className="secondary" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
            {t('Зберегти')}
          </button>
        )}
      </div>
      <table>
        <tbody>
          <tr>
            <td>{t('Повна собівартість 1 кг')}</td>
            <td className="r">{money(p.full_cost_per_kg)}</td>
          </tr>
          <tr>
            <td>{t('Маржа')}</td>
            <td className="r">{p.margin_amount ? `${money(p.margin_amount)} (${num(p.margin_pct, 2)} %)` : '—'}</td>
          </tr>
          {p.price_for_target && (
            <tr>
              <td>{t('Ціна під бажану маржу')}</td>
              <td className="r">
                <b>{money(p.price_for_target)}</b>
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {similar && <p className="muted small">{similar}</p>}
    </section>
  );
}
