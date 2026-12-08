import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useDelete, useDictionaries, useIngredients } from '../api/hooks';
import type { Ingredient } from '../api/types';
import { Can } from '../auth/RequirePerm';
import { useAuth } from '../auth/useAuth';
import { Badge, PageHeader } from '../components/ui';
import { Pagination } from '../components/Pagination';
import { useListState } from '../components/useListState';
import { num, perUnit, unitLabel } from '../lib/format';
import { IngredientFormModal } from './IngredientFormModal';
import { NutritionBulk } from './NutritionBulk';
import { SupplierPricesModal } from './SupplierPricesModal';
import { t } from '../lib/i18n';
import { DownloadMenu } from '../components/DownloadMenu';

const PAGE_SIZE = 50;

export default function Ingredients() {
  const { can } = useAuth();
  const { search, setSearch, debounced, page, setPage } = useListState();
  const [kind, setKind] = useState('');
  // the desk tiles «Сировина без ціни / без харчової цінності» open the list with ?missing=price|nutrition
  const [params, setParams] = useSearchParams();
  const missing = params.get('missing') ?? '';
  const setMissing = (v: string) => {
    setParams(v ? { missing: v } : {}, { replace: true });
    setPage(1);
  };
  const [editing, setEditing] = useState<Ingredient | null | undefined>(undefined);
  const [bulk, setBulk] = useState(false);
  const [suppliers, setSuppliers] = useState<Ingredient | null>(null);
  const { data, error, isFetching } = useIngredients({
    search: debounced,
    kind,
    missing,
    page,
    page_size: PAGE_SIZE,
  });
  const remove = useDelete('ingredients');
  const showPrices = can('view.prices');
  const allergens = useDictionaries().data?.allergens ?? {};

  return (
    <>
      <PageHeader
        title={t('Сировина і пакування')}
        sub={t('Довідник сировини і пакування: одиниці, ціни постачальників, алергени')}
      />
      <div className="toolbar">
        <input
          type="search"
          placeholder={t('Пошук за назвою або синонімом')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setPage(1);
          }}
        >
          <option value="">{t('Усі')}</option>
          <option value="RAW">{t('Сировина')}</option>
          <option value="PACK">{t('Пакування')}</option>
        </select>
        <select aria-label={t('Чого бракує')} value={missing} onChange={(e) => setMissing(e.target.value)}>
          <option value="">{t('Заповнені й ні')}</option>
          {showPrices && <option value="price">{t('Без ціни')}</option>}
          <option value="nutrition">{t('Без харчової цінності')}</option>
          <option value="label_name">{t('Без назви для етикетки')}</option>
          <option value="allergens">{t('Неперевірені алергени')}</option>
        </select>
        <span className="muted">{data ? t('знайдено: {{n}}', { n: data.count }) : ''}</span>
        {isFetching && <span className="muted">…</span>}
        <DownloadMenu
          path="/ingredients/"
          params={{ search: debounced, kind, missing }}
          name="syrovyna"
          disabled={!data?.count}
        />
        <button
          type="button"
          className="secondary"
          title={t('ккал, білки, жири, вуглеводи на 100 г')}
          onClick={() => setBulk(!bulk)}
        >
          {t('Харчова цінність через Excel')}
        </button>
        <Can perm="ingredient.edit">
          <button type="button" onClick={() => setEditing(null)}>
            {t('+ Додати')}
          </button>
        </Can>
      </div>
      {bulk && <NutritionBulk />}
      {error && <div className="error">{error.message}</div>}
      {remove.error && <div className="error">{t('Не вдалося видалити: {{msg}}', { msg: remove.error.message })}</div>}
      <div className="table-wrap">
        <table className="stack-table">
          <thead>
            <tr>
              <th>{t('Найменування')}</th>
              <th>{t('Категорія')}</th>
              <th>{t('Од.')}</th>
              {showPrices && <th className="r">{t('Ціна')}</th>}
              <th>{t('Алергени')}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {data?.results.map((i) => (
              <tr key={i.id}>
                <td>
                  {i.name}
                  {i.other_names.length > 0 && (
                    <div className="muted small">{t('інші назви: {{names}}', { names: i.other_names.join('; ') })}</div>
                  )}
                </td>
                <td data-label={t('Категорія')}>{i.category_name ?? ''}</td>
                <td data-label={t('Од.')}>
                  {unitLabel(i.unit)}
                  {i.stock_qty != null && (
                    <div className="muted small" title={t('залишок на складах 1С')}>
                      {t('залишок {{n}}', { n: num(i.stock_qty, 1) })}
                    </div>
                  )}
                </td>
                {showPrices && (
                  <td data-label={t('Ціна')} className={i.current_price ? 'r' : 'r warn'}>
                    {i.current_price ? perUnit(i.current_price, i.unit) : t('немає ціни')}
                    <div>
                      <button type="button" className="link small" onClick={() => setSuppliers(i)}>
                        {t('постачальники')}
                      </button>
                    </div>
                  </td>
                )}
                <td data-label={t('Алергени')}>
                  {i.allergens.map((a) => (
                    <Badge key={a} kind="warn">
                      {allergens[a] ?? a}
                    </Badge>
                  ))}
                </td>
                <td className="actions">
                  <Can perm="ingredient.edit">
                    <button type="button" className="link" onClick={() => setEditing(i)}>
                      {t('змінити')}
                    </button>
                    <button
                      type="button"
                      className="link danger"
                      onClick={() => window.confirm(t('Видалити «{{name}}»?', { name: i.name })) && remove.mutate(i.id)}
                    >
                      {t('видалити')}
                    </button>
                  </Can>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination page={page} pageSize={PAGE_SIZE} count={data?.count ?? 0} onPage={setPage} />
      {suppliers && <SupplierPricesModal item={suppliers} onClose={() => setSuppliers(null)} />}
      {editing !== undefined && <IngredientFormModal item={editing} onClose={() => setEditing(undefined)} />}
    </>
  );
}
