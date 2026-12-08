import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useDictionaries, useRecipeCost, useRequirements } from '../../api/hooks';
import { useAuth } from '../../auth/useAuth';
import { allergenNamesOf, money, num, perUnit, unitLabel } from '../../lib/format';
import { locale, t } from '../../lib/i18n';
import type { SalePriceRow } from '../../api/types';

const shortDate = (d: string | null | undefined) => (d ? new Date(d + 'T00:00:00').toLocaleDateString(locale()) : '');

/** Sale prices of every 1C price type (wholesale, retail, chains) with the margin of each, without VAT. */
function SalePrices({ rows, basis }: { rows: SalePriceRow[]; basis: string | null | undefined }) {
  return (
    <>
      <h3>{t('Ціни продажу з 1С')}</h3>
      <table>
        <thead>
          <tr>
            <th>{t('Тип ціни')}</th>
            <th className="r">{basis === 'pcs' ? t('За 1 шт без ПДВ') : t('За 1 кг без ПДВ')}</th>
            <th className="r">{t('Маржа')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.price_type} className={r.margin_amount && Number(r.margin_amount) < 0 ? 'warn' : ''}>
              <td>
                {r.main ? <b>{r.price_type}</b> : r.price_type}
                <div className="muted small">
                  {money(r.price)} {r.unit ? `/${unitLabel(r.unit)}` : ''} {r.vat_included ? t('з ПДВ') : ''} ·{' '}
                  {shortDate(r.date)}
                </div>
              </td>
              <td className="r">{r.basis_price ? money(r.basis_price) : '—'}</td>
              <td className="r">
                {money(r.margin_amount)} {r.margin_pct ? `(${num(r.margin_pct, 2)} %)` : ''}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** First tab of the recipe card: composition, planned cost and price (for roles that see prices), nutrition,
 * dry matter, allergens and the raw materials needed for N batches. */
export default function CompositionTab({ id }: { id: string }) {
  const { can } = useAuth();
  const [batches, setBatches] = useState('1');
  const { data: c, error, isLoading } = useRecipeCost(id);
  const need = useRequirements(id, batches);
  const allergenNames = useDictionaries().data?.allergens ?? {};
  const allergenList = (codes: string[]) => allergenNamesOf(codes, allergenNames);
  if (error) return <div className="error">{error.message}</div>;
  if (isLoading || !c) return <div>{t('Завантаження…')}</div>;
  const p = c.pricing;
  const prices = can('view.prices');
  return (
    <>
      {!c.complete && (
        <div className="warn box">
          {t('Собівартість неповна:')} {c.issues.map((i) => i.text).join('; ')}
        </div>
      )}
      <div className="tiles">
        <div className="tile">
          <b>
            {num(c.yield_g)} {t('г')}
          </b>
          {t('вихід партії')}
        </div>
        <div className="tile">
          <b>{num(c.cooking_loss_pct, 2)} %</b>
          {t('втрати')}
        </div>
        {prices && (
          <>
            <div className="tile">
              <b>{money(c.material_cost)}</b>
              {t('сировина на партію')}
            </div>
            <div className="tile">
              <b>{money(c.cost_per_kg)}</b>
              {t('за 1 кг')}
              {c.approximate ? ' (≈)' : ''}
            </div>
          </>
        )}
      </div>
      <h2>{t('Склад', { context: 'recipe' })}</h2>
      <table>
        <thead>
          <tr>
            <th>#</th>
            <th>{t('Компонент')}</th>
            <th className="r">{t('Брутто, г')}</th>
            <th className="r">{t('Відходи, %')}</th>
            <th className="r">{t('Нетто, г')}</th>
            {prices && <th className="r">{t('Ціна закупівлі')}</th>}
            {prices && <th className="r">{t('Вартість')}</th>}
            {prices && <th className="r">{t('Частка, %')}</th>}
          </tr>
        </thead>
        <tbody>
          {c.lines.map((l) => (
            <tr key={l.index} className={l.issues.length ? 'warn' : ''} title={l.issues.join('; ')}>
              <td>{l.index + 1}</td>
              <td>
                {l.type === 'SEMI' && l.ref_id ? <Link to={`/recipes/${l.ref_id}`}>{l.name}</Link> : l.name}
                {l.type === 'PACK' && <small> ({t('пакування, {{n}} шт', { n: num(l.qty, 3) })})</small>}
              </td>
              <td className="r">{num(l.gross_g)}</td>
              <td className="r">{num(l.waste_pct, 2)}</td>
              <td className="r">{num(l.net_g)}</td>
              {prices && <td className="r muted">{l.price ? perUnit(l.price, l.price_unit) : ''}</td>}
              {prices && <td className="r">{money(l.cost)}</td>}
              {prices && <td className="r">{num(l.share, 2)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="cols">
        {prices && (
          <section>
            <h2>{p.basis === 'pcs' ? t('Ціна (за 1 шт)') : t('Ціна (за 1 кг)')}</h2>
            <table>
              <tbody>
                <tr>
                  <td>{t('Сировина')}</td>
                  <td className="r">{money(p.material)}</td>
                </tr>
                <tr>
                  <td>{t('Накладні витрати')}</td>
                  <td className="r">{money(p.overhead)}</td>
                </tr>
                <tr>
                  <td>{t('Пакування')}</td>
                  <td className="r">{money(p.packaging)}</td>
                </tr>
                <tr>
                  {/* a missing price is not 0: an incomplete sum must not read as the full cost */}
                  <th>{c.complete ? t('Повна собівартість') : t('Собівартість без рядків без ціни')}</th>
                  <th className="r">{money(p.full_cost)}</th>
                </tr>
                <tr>
                  <td>{c.complete ? t('Рекомендована ціна') : t('Рекомендована ціна (неповна)')}</td>
                  <td className="r">{money(p.recommended_price)}</td>
                </tr>
                <tr>
                  <td>
                    {t('Ціна продажу без ПДВ')}
                    {p.price_type && (
                      <div className="muted small">
                        {t('1С: {{type}}, {{date}}', { type: p.price_type, date: shortDate(p.price_date) })}
                      </div>
                    )}
                  </td>
                  <td className="r">{money(p.actual_price)}</td>
                </tr>
                <tr>
                  <td>{t('Маржа')}</td>
                  <td className="r">
                    {money(p.margin_amount)} {p.margin_pct ? `(${num(p.margin_pct, 2)} %)` : ''}
                  </td>
                </tr>
              </tbody>
            </table>
            {c.sale_prices.length > 1 && <SalePrices rows={c.sale_prices} basis={p.basis} />}
          </section>
        )}
        <section>
          <h2>
            {t('Харчова цінність на 100 г')}
            {c.nutrition_complete ? '' : ` ${t('(неповна)')}`}
          </h2>
          {c.nutrition_complete || Object.values(c.nutrition100).some((v) => Number(v) > 0) ? (
            <p>
              {t('Б')} {num(c.nutrition100.protein, 2)} · {t('Ж')} {num(c.nutrition100.fat, 2)} · {t('В')}{' '}
              {num(c.nutrition100.carbs, 2)} · {num(c.nutrition100.kcal, 0)} {t('ккал')}
            </p>
          ) : (
            // nothing is known yet: zeros would read as a product without calories (an unknown value is not 0)
            <p className="muted">{t('У сировини ще не заповнено харчову цінність.')}</p>
          )}
          <h2>{t('Сухі речовини')}</h2>
          {c.solids ? (
            <p>
              {t('СР')} {num(c.solids.dry_pct, 2)} % · {t('вологість')} {num(c.solids.moisture_pct, 2)} % ·{' '}
              {t('жир на СР')} {num(c.solids.fat_on_dry_pct, 2)} % · {t('цукор на СР')}{' '}
              {num(c.solids.sugar_on_dry_pct, 2)} %
            </p>
          ) : (
            <p className="muted">{t('Не в усієї сировини заповнено сухі речовини.')}</p>
          )}
          <h2>{t('Алергени')}</h2>
          <p>
            {allergenList(c.allergens) || (c.allergens_unverified.length ? '' : t('немає'))}
            {c.may_contain.length ? `; ${t('може містити:')} ${allergenList(c.may_contain)}` : ''}
          </p>
          {c.allergens_unverified.length > 0 && (
            // «немає» only when every raw material was checked: otherwise the list may be incomplete
            <p className="box warn small">
              {t('Алергени не підтверджено технологом для сировини: {{names}}', {
                names:
                  c.allergens_unverified.slice(0, 10).join(', ') +
                  (c.allergens_unverified.length > 10
                    ? ` ${t('і ще {{n}}', { n: c.allergens_unverified.length - 10 })}`
                    : ''),
              })}
            </p>
          )}
        </section>
      </div>
      <h2>
        {t('Потреба в сировині на')}{' '}
        <input
          className="small"
          aria-label={t('Кількість партій')}
          value={batches}
          onChange={(e) => setBatches(e.target.value)}
        />{' '}
        {t('партій')}
      </h2>
      <table>
        <thead>
          <tr>
            <th>{t('Сировина')}</th>
            <th className="r">{t('Брутто, кг')}</th>
            <th className="r">{t('Зі складу')}</th>
          </tr>
        </thead>
        <tbody>
          {need.data?.map((n) => (
            <tr key={n.ingredient}>
              <td>{n.name}</td>
              <td className="r">{num(n.gross_kg, 3)}</td>
              <td className="r">{n.qty === null ? '—' : `${num(n.qty, 3)} ${unitLabel(n.unit ?? '')}`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
