import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';
import type { Ingredient, Schema } from '../api/types';
import { num, unitLabel } from '../lib/format';
import { locale, t } from '../lib/i18n';

type Analog = Schema<'Analog'>;

/** What 1C knows about a raw material that the technologist used to look up there: the stock on all warehouses
 * and the substitutes («Аналоги номенклатуры») with their proportion. Read-only: the nightly exchange owns it. */
export function IngredientOnec({ item }: { item: Ingredient }) {
  const { data: analogs } = useQuery({
    queryKey: ['ingredients', item.id, 'analogs'],
    queryFn: () => api<Analog[]>(`/ingredients/${item.id}/analogs/`),
    enabled: !!item.external_id,
  });
  if (!item.external_id) return null;
  const at = item.stock_at ? new Date(item.stock_at).toLocaleDateString(locale()) : null;
  return (
    <fieldset>
      <legend>{t('З 1С')}</legend>
      <p>
        {t('Залишок на складах')}:{' '}
        {item.stock_qty != null ? (
          <b>
            {num(item.stock_qty, 3)} {unitLabel(item.unit)}
          </b>
        ) : (
          <span className="muted">{t('ще не надходив')}</span>
        )}
        {at && <span className="muted small"> · {t('на {{date}}', { date: at })}</span>}
      </p>
      {analogs && analogs.length > 0 && (
        <>
          <div className="muted small">{t('Замінники в 1С')}</div>
          <ul className="mini-list">
            {analogs.map((a) => (
              <li key={`${a.analog}-${a.product_name}`}>
                <span>
                  {a.name}
                  {a.qty && a.analog_qty
                    ? ` — ${t('{{qty}} → {{analog}}', { qty: num(a.qty, 3), analog: num(a.analog_qty, 3) })}`
                    : ''}
                  {a.product_name && <span className="muted small"> ({a.product_name})</span>}
                </span>
                <span className="muted small">
                  {a.stock_qty != null ? t('залишок {{n}}', { n: `${num(a.stock_qty, 3)} ${unitLabel(a.unit)}` }) : ''}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </fieldset>
  );
}
