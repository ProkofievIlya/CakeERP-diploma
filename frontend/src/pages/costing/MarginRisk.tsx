import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, qs } from '../../api/client';
import type { Schema } from '../../api/types';
import { DownloadMenu } from '../../components/DownloadMenu';
import { Badge, Empty } from '../../components/ui';
import { money, num } from '../../lib/format';
import { t } from '../../lib/i18n';

type Row = Schema<'MarginRiskRow'>;
type PriceType = Schema<'SalePriceType'>;

const LEVEL: Record<Row['level'], [string, 'danger' | 'warn' | 'ok' | undefined]> = {
  LOSS: ['збиток уже зараз', 'danger'],
  RISK: ['стане збитковим', 'warn'],
  OK: ['прибутковий', 'ok'],
  UNKNOWN: ['невідомо', undefined],
};

/** «Маржа» view of the costing register: sale prices from 1C against the planned cost, and what a rise of raw
 * material prices by N % does to every product (calc §29). */
export default function MarginRisk({ search }: { search: string }) {
  const [raise, setRaise] = useState('10');
  const [pack, setPack] = useState(false);
  const [priceType, setPriceType] = useState('');
  const [onlyBad, setOnlyBad] = useState(false);
  const [raisePct, setRaisePct] = useState(raise);
  useEffect(() => {
    const timer = setTimeout(() => setRaisePct(Number(raise) > 0 ? raise : ''), 400);
    return () => clearTimeout(timer);
  }, [raise]);
  const types = useQuery({
    queryKey: ['recipes', 'sale-price-types'],
    queryFn: () => api<PriceType[]>('/recipes/sale-price-types/'),
  });
  const params = { raise_pct: raisePct || undefined, pack: pack ? '1' : undefined, price_type: priceType || undefined };
  const list = useQuery({
    queryKey: ['recipes', 'margin-risk', params],
    queryFn: () => api<Row[]>(`/recipes/margin-risk/${qs(params)}`),
    placeholderData: keepPreviousData,
  });
  const needle = search.trim().toLowerCase();
  const all = (list.data ?? []).filter((r) => r.name.toLowerCase().includes(needle));
  const rows = onlyBad ? all.filter((r) => r.level === 'LOSS' || r.level === 'RISK') : all;
  const count = (l: Row['level']) => all.filter((r) => r.level === l).length;
  const lost = all.reduce((s, r) => s + Number(r.monthly_extra_cost ?? 0), 0);
  return (
    <>
      <div className="toolbar">
        <label>
          {t('Сировина подорожчає на')}{' '}
          <input
            type="number"
            min="0.1"
            step="1"
            style={{ width: '5em' }}
            value={raise}
            aria-label={t('Подорожчання, %')}
            onChange={(e) => setRaise(e.target.value)}
          />{' '}
          %
        </label>
        <label>
          <input type="checkbox" checked={pack} onChange={(e) => setPack(e.target.checked)} /> {t('і пакування')}
        </label>
        <select value={priceType} aria-label={t('Тип ціни')} onChange={(e) => setPriceType(e.target.value)}>
          <option value="">{t('Основна ціна продажу')}</option>
          {types.data?.map((x) => (
            <option key={x.price_type} value={x.price_type}>
              {x.price_type} ({x.products})
            </option>
          ))}
        </select>
        <label>
          <input type="checkbox" checked={onlyBad} onChange={(e) => setOnlyBad(e.target.checked)} />{' '}
          {t('лише збиткові')}
        </label>
        <DownloadMenu
          path="/recipes/margin-risk/"
          params={{ ...params, search: needle || undefined, level: undefined }}
          name="marzha-podorozhchannia"
          disabled={!rows.length}
        />
      </div>
      {list.error && <div className="error">{list.error.message}</div>}
      {list.data && (
        <div className="tiles">
          <div className={`tile${count('LOSS') ? ' danger' : ''}`}>
            <b>{count('LOSS')}</b>
            {t('збиткові вже зараз')}
          </div>
          <div className={`tile${count('RISK') ? ' warn' : ''}`}>
            <b>{count('RISK')}</b>
            {t('стануть збитковими при +{{pct}} %', { pct: num(raisePct || '0', 1) })}
          </div>
          <div className="tile">
            <b>{money(String(lost))}</b>
            {t('подорожчання за місяць (випуск з 1С)')}
          </div>
        </div>
      )}
      {list.data && !list.data.length ? (
        <Empty>{t('Цін продажу ще немає: вони приходять з 1С з обміном (або задайте ціну в картці рецептури).')}</Empty>
      ) : (
        <div className="table-wrap">
          <table className="stack-table">
            <thead>
              <tr>
                <th>{t('Виріб')}</th>
                <th className="r">{t('Ціна без ПДВ')}</th>
                <th className="r">{t('Повна собівартість')}</th>
                <th className="r">{t('Маржа, %')}</th>
                <th className="r">{t('Маржа після, %')}</th>
                <th className="r" title={t('на скільки % може подорожчати сировина, поки маржа не стане нульовою')}>
                  {t('Запас до збитку, %')}
                </th>
                <th className="r">{t('Маржа за місяць')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const [label, kind] = LEVEL[r.level];
                return (
                  <tr key={r.id}>
                    <td>
                      <Link to={`/recipes/${r.id}`}>{r.name}</Link>
                      <div>
                        <Badge kind={kind}>{t(label)}</Badge>{' '}
                        <span className="muted small">
                          {r.price_type || t('ціна вручну')} · {r.basis === 'pcs' ? t('за 1 шт') : t('за 1 кг')}
                        </span>
                      </div>
                    </td>
                    <td data-label={t('Ціна без ПДВ')} className="r">
                      {money(r.price)}
                    </td>
                    <td data-label={t('Повна собівартість')} className="r">
                      {money(r.full_cost)}
                      {!r.complete && <span title={t('собівартість неповна')}> ⚠</span>}
                    </td>
                    <td data-label={t('Маржа, %')} className="r">
                      {num(r.margin_pct, 2)}
                    </td>
                    <td data-label={t('Маржа після, %')} className="r">
                      {num(r.margin_after_pct, 2)}
                    </td>
                    <td data-label={t('Запас до збитку, %')} className="r">
                      {num(r.breakeven_pct, 1)}
                    </td>
                    <td data-label={t('Маржа за місяць')} className="r">
                      {r.monthly_margin != null ? money(r.monthly_margin) : <span className="muted">—</span>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
