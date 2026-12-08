import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api, ApiError, post } from '../api/client';
import { useAuth } from '../auth/useAuth';
import { useToast } from '../components/toast';
import type { Schema } from '../api/types';
import { Empty } from '../components/ui';
import { Modal } from '../components/Modal';
import { Sparkline } from '../components/Sparkline';
import { money, num, perUnit, signedMoney, signedPct, unitLabel } from '../lib/format';
import { locale, t } from '../lib/i18n';

type Row = Schema<'SupplierPrices'>;
type Impact = Schema<'SupplierImpact'>;
/** The ingredient the dialog is about: a row of the catalogue or of the supplier comparison. */
export interface SupplierItem {
  id: number;
  name: string;
  unit: string;
}

const day = (d: string) => new Date(d + 'T00:00:00').toLocaleDateString(locale());
const tone = (v: string | null | undefined) => (v == null ? '' : Number(v) < 0 ? 'ok' : Number(v) > 0 ? 'warn' : '');

/** What a supplier change does to the cost of the products with this ingredient: ₴ per kg and per month. */
function ImpactBlock({ item }: { item: SupplierItem }) {
  const { data, error } = useQuery({
    queryKey: ['ingredients', item.id, 'supplier-impact'],
    queryFn: () => api<Impact>(`/ingredients/${item.id}/supplier-impact/`),
  });
  const [picked, setPicked] = useState<string | null>(null);
  const { can } = useAuth();
  const canTrial = can('trial.edit') && can('view.lab');
  const navigate = useNavigate();
  const toast = useToast();
  const trial = useMutation({
    mutationFn: (body: { recipe: number; supplier: string }) =>
      post<{ id: number }>('/scenarios/', { ...body, supplier_ingredient: item.id }),
    onSuccess: (s) => navigate(`/trials?scenario=${s.id}`),
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  if (error) return <div className="error">{error.message}</div>;
  if (!data) return <p className="muted">{t('Завантаження…')}</p>;
  if (data.totals.length === 0) return null;
  const supplier = picked ?? [...data.totals].sort((a, b) => Number(a.price) - Number(b.price))[0].supplier;
  return (
    <section className="impact">
      <h3>{t('Вплив на собівартість')}</h3>
      <p className="muted small">
        {t('Якщо купувати лише в одного постачальника за його останньою ціною замість {{price}}.', {
          price: perUnit(data.current_price, item.unit),
        })}{' '}
        {Number(data.usage_month) > 0 &&
          t('Потреба за місяць за випуском з 1С: {{qty}}.', {
            qty: `${num(data.usage_month, 1)} ${unitLabel(item.unit)}`,
          })}
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Постачальник')}</th>
              <th className="r">{t('Ціна')}</th>
              <th className="r">{t('Різниця')}</th>
              <th className="r">{t('За місяць по всіх виробах')}</th>
            </tr>
          </thead>
          <tbody>
            {data.totals.map((x) => (
              <tr
                key={x.supplier}
                className={x.supplier === supplier ? 'pick selected' : 'pick'}
                onClick={() => setPicked(x.supplier)}
              >
                <td>
                  <button type="button" className="link" onClick={() => setPicked(x.supplier)}>
                    {x.supplier}
                  </button>
                </td>
                <td className="r">{perUnit(x.price, item.unit)}</td>
                <td className={`r ${tone(x.diff_pct)}`}>{signedPct(x.diff_pct)}</td>
                <td className={`r ${tone(x.month)}`}>{signedMoney(x.month)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.products.length === 0 ? (
        <Empty>{t('Сировини немає в чинних виробах')}</Empty>
      ) : (
        <>
          <h4>{t('Вироби, якщо купувати в «{{name}}»', { name: supplier })}</h4>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t('Виріб')}</th>
                  <th className="r">{t('На 1 кг виробу')}</th>
                  <th className="r">{t('Собівартість 1 кг')}</th>
                  <th className="r">{t('Зміна на 1 кг')}</th>
                  <th className="r">{t('Випуск за місяць')}</th>
                  <th className="r">{t('За місяць')}</th>
                  {canTrial && <th />}
                </tr>
              </thead>
              <tbody>
                {data.products.map((p) => {
                  const e = p.effects.find((x) => x.supplier === supplier);
                  return (
                    <tr key={p.id}>
                      <td>
                        <Link to={`/recipes/${p.id}`}>{p.name}</Link>
                      </td>
                      <td className="r">
                        {num(p.qty, 3)} {unitLabel(item.unit)}
                      </td>
                      <td className="r">{money(p.cost_per_kg)}</td>
                      <td className={`r ${tone(e?.per_kg)}`}>
                        {signedMoney(e?.per_kg)}
                        {e?.pct != null && <div className="small">{signedPct(e.pct)}</div>}
                      </td>
                      <td className="r">{p.kg_month == null ? '—' : `${num(p.kg_month, 1)} ${t('кг')}`}</td>
                      <td className={`r ${tone(e?.month)}`}>{signedMoney(e?.month)}</td>
                      {canTrial && (
                        <td className="actions">
                          <button
                            type="button"
                            className="link"
                            disabled={trial.isPending}
                            onClick={() => trial.mutate({ recipe: p.id, supplier })}
                          >
                            {t('проробка')}
                          </button>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

/** Suppliers of an ingredient: purchase prices for a year (receipts from 1C) and their effect on the cost. */
export function SupplierPricesModal({ item, onClose }: { item: SupplierItem; onClose: () => void }) {
  const { data, error } = useQuery({
    queryKey: ['ingredients', item.id, 'suppliers'],
    queryFn: () => api<Row[]>(`/ingredients/${item.id}/suppliers/`),
  });
  return (
    <Modal title={t('Постачальники: {{name}}', { name: item.name })} onClose={onClose} className="modal-wide">
      <p className="muted small">
        {t('За рік з прибуткових накладних 1С (ціна = сума без ПДВ / кількість). Собівартість бере найсвіжішу ціну.')}
      </p>
      {error && <div className="error">{error.message}</div>}
      {data && data.length === 0 && <Empty>{t('Закупівель з постачальником за рік немає')}</Empty>}
      {data && data.length > 0 && (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t('Постачальник')}</th>
                  <th className="r">{t('Остання ціна')}</th>
                  <th>{t('Динаміка')}</th>
                  <th className="r">{t('Мін. – макс.')}</th>
                  <th className="r">{t('Зміна за рік')}</th>
                  <th className="r">{t('Закупівель')}</th>
                </tr>
              </thead>
              <tbody>
                {data.map((r) => {
                  const change = r.change_pct == null ? null : Number(r.change_pct);
                  return (
                    <tr key={r.supplier}>
                      <td>{r.supplier}</td>
                      <td className="r">
                        {perUnit(r.last_price, item.unit)}
                        {r.last_date && <div className="muted small">{day(r.last_date)}</div>}
                      </td>
                      <td>
                        <Sparkline values={r.history.map((h) => Number(h.price))} label={r.supplier} />
                      </td>
                      <td className="r">
                        {perUnit(r.min_price, item.unit)} – {perUnit(r.max_price, item.unit)}
                      </td>
                      <td className={change != null && change > 0 ? 'r warn' : 'r'}>
                        {change == null ? '—' : `${change > 0 ? '+' : ''}${num(r.change_pct, 1)} %`}
                      </td>
                      <td className="r">{r.count}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <ImpactBlock item={item} />
        </>
      )}
    </Modal>
  );
}
