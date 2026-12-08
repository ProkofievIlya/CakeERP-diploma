import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api, ApiError, post } from '../api/client';
import type { Page, Price } from '../api/types';
import { useToast } from '../components/toast';
import { Badge } from '../components/ui';
import { money, outlierText, perUnit, unitLabel } from '../lib/format';
import { locale, t } from '../lib/i18n';
import { DownloadMenu } from '../components/DownloadMenu';

const REASON: Record<string, string> = {
  UNIT: 'у 1С ціна в іншій одиниці',
  OUTLIER: 'у рази відрізняється від звичайної',
};

/** One price to check: «a pack of N units» recalculates it, «the price is right» keeps it (docs/calc-rules.md §19). */
function Row({ p }: { p: Price }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [pack, setPack] = useState('');
  const resolve = useMutation({
    mutationFn: (pack_qty: string | null) => post<Price>(`/prices/${p.id}/resolve-unit/`, { pack_qty }),
    onSuccess: (r) => {
      toast(t('Ціну перевірено: {{price}}', { price: perUnit(r.price, p.ingredient_unit) }));
      qc.invalidateQueries({ queryKey: ['prices', 'to-review'] });
      qc.invalidateQueries({ queryKey: ['ingredients'] });
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  const source = p.source_price ?? p.price;
  const qty = Number(pack.replace(',', '.'));
  return (
    <tr>
      <td>
        {p.ingredient_name}
        <div className="muted small">
          {new Date(p.date + 'T00:00:00').toLocaleDateString(locale())}
          {p.doc ? ` · ${p.doc}` : ''}
          {p.supplier ? ` · ${p.supplier}` : ''}
        </div>
      </td>
      <td className="r">
        <b>{money(source)}</b>
        <div className="muted small">
          {p.unit
            ? t('у 1С за «{{unit}}»', { unit: p.unit })
            : /^1С ціна/.test(p.doc) // a price of the 1C register; a receipt price is sum / base quantity
              ? t('одиниця в 1С не вказана')
              : t('з накладної: сума / кількість')}
        </div>
      </td>
      <td className="r">{p.typical_price ? perUnit(p.typical_price, p.ingredient_unit) : '—'}</td>
      <td>
        <Badge kind="warn">
          {(p.unit_check === 'OUTLIER' && outlierText(source, p.typical_price)) ||
            t(REASON[p.unit_check] ?? p.unit_check)}
        </Badge>
      </td>
      <td className="actions">
        <div className="inline-form">
          <label className="muted small">
            {t('скільки {{unit}} в упаковці', { unit: unitLabel(p.ingredient_unit) })}{' '}
            <input
              inputMode="decimal"
              size={5}
              value={pack}
              aria-label={t('Кількість в упаковці')}
              onChange={(e) => setPack(e.target.value)}
            />
          </label>
          <button
            type="button"
            className="secondary"
            disabled={!(qty > 0) || resolve.isPending}
            title={qty > 0 ? perUnit(String(Number(source) / qty), p.ingredient_unit) : undefined}
            onClick={() => resolve.mutate(pack.replace(',', '.'))}
          >
            {t('Перерахувати')}
          </button>
          <button type="button" className="link" disabled={resolve.isPending} onClick={() => resolve.mutate(null)}>
            {t('Ціна правильна')}
          </button>
        </div>
      </td>
    </tr>
  );
}

/** Prices that look like a price for another unit (a pack instead of a piece): kept out of the cost until checked. */
export function PriceUnitReview() {
  const prices = useQuery({
    queryKey: ['prices', 'to-review'],
    queryFn: () => api<Page<Price>>('/prices/?to_review=1&page_size=100'),
  });
  if (!prices.data?.count) return null;
  return (
    <section className="card">
      <header className="row-between">
        <h2>
          {t('Ціни: перевірити одиницю')} <Badge kind="warn">{prices.data.count}</Badge>
        </h2>
        <DownloadMenu path="/prices/" params={{ to_review: 1 }} name="tsiny-perevirka" />
      </header>
      <p className="muted small">
        {t(
          'Ці ціни схожі на ціну за упаковку замість штуки (або навпаки) і не входять у собівартість, доки ви їх не перевірите. Вкажіть, скільки одиниць в упаковці, — ціну буде перераховано, або підтвердьте, що ціна правильна. Наступні обміни з 1С перерахунок не зітруть.',
        )}
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Сировина')}</th>
              <th className="r">{t('Ціна в 1С')}</th>
              <th className="r">{t('Звичайна ціна')}</th>
              <th>{t('Чому')}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {prices.data.results.map((p) => (
              <Row key={p.id} p={p} />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
