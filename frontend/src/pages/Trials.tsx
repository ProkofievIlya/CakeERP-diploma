import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2, Undo2 } from 'lucide-react';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, ApiError, del, download, patch, post } from '../api/client';
import type { Page, Schema } from '../api/types';
import { useAuth } from '../auth/useAuth';
import { ChangeBadge } from '../components/ChangeBadge';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { IngredientPicker, type PickedItem } from '../components/IngredientPicker';
import { RecipePicker } from '../components/RecipePicker';
import { useToast } from '../components/toast';
import { Badge, Empty, PageHeader, StatusBadge } from '../components/ui';
import { money, num, perUnit, signedPct, toDecimal, unitLabel } from '../lib/format';
import { t } from '../lib/i18n';
import { SupplierSwitch } from './trials/SupplierSwitch';
import { PlannedPrice } from './trials/PlannedPrice';
import { DownloadMenu } from '../components/DownloadMenu';

type Scenario = Schema<'Scenario'>;
type ScenarioLine = Schema<'ScenarioLine'>;
type Compare = Schema<'Compare'>;
type WriteOff = Schema<'WriteOff'>;
/** A row of the editor: the line itself plus local marks until "Save" (new, to be removed). */
type Row = { key: number; line: ScenarioLine; added: boolean; removed: boolean };
const lineKey = (ln: ScenarioLine) => (ln.semi ? `s${ln.semi}` : `i${ln.ingredient}`);
const toPayload = (rows: Row[]) =>
  rows
    .filter((r) => !r.removed)
    .map(({ line: ln }) => ({
      pos: ln.pos,
      type: ln.type,
      ingredient: ln.ingredient,
      semi: ln.semi,
      qty: ln.qty,
      unit: ln.unit,
      waste_pct: ln.waste_pct,
      price: ln.price || null,
    }));
let rowSeq = 0;

type DiffRow = {
  type: string;
  name: string;
  qty_before: string | null;
  qty_after: string | null;
  unit: string;
  cost_before: string | null;
  cost_after: string | null;
  changed: boolean;
};

const TOTALS: [string, string, 'money' | number][] = [
  ['yield_g', 'Вихід, г', 1],
  ['material_cost', 'Сировина, ₴', 'money'],
  ['packaging_cost', 'Упаковка, ₴', 'money'],
  ['cost_per_kg', 'Собівартість 1 кг', 'money'],
  ['kcal', 'Ккал на 100 г', 0],
  ['fat', 'Жири на 100 г', 2],
  ['moisture_pct', 'Вологість, %', 2],
  ['fat_on_dry_pct', 'Жир на СР, %', 2],
  ['sugar_on_dry_pct', 'Цукор на СР, %', 2],
];

const fmt = (v: string | null | undefined, f: 'money' | number) => (f === 'money' ? money(v) : num(v, f));
const errText = (e: unknown) => (e instanceof ApiError ? e.message : String(e));

function CompareView({ id }: { id: number }) {
  const { data } = useQuery({
    queryKey: ['scenarios', id, 'compare'],
    queryFn: () => api<Compare>(`/scenarios/${id}/compare/`),
  });
  if (!data) return null;
  const rows = data.lines as unknown as DiffRow[];
  return (
    <>
      <header className="row-between">
        <h3>
          {t('Порівняння з чинною рецептурою')} <ChangeBadge pct={data.cost_change_pct} />
        </h3>
        <DownloadMenu path={`/scenarios/${id}/compare/`} name="proroboka-porivniannia" />
      </header>
      {!data.complete && (
        <div className="box warn">{t('Собівартість сценарію неповна: не для всієї сировини є ціна.')}</div>
      )}
      {(data.scenario_totals.kcal == null || data.scenario_totals.moisture_pct == null) && (
        <div className="box info">
          {t(
            'Харчову цінність або сухі речовини не пораховано: не в усієї сировини заповнено харчову цінність, «Сухі речовини, %» і «Цукор, %». Заповніть їх у картці сировини або масово через xlsx-шаблон (Сировина і пакування).',
          )}
        </div>
      )}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Показник')}</th>
              <th className="r">{t('Було')}</th>
              <th className="r">{t('Стало')}</th>
            </tr>
          </thead>
          <tbody>
            {TOTALS.map(([key, label, f]) => (
              <tr key={key}>
                <td>{t(label)}</td>
                <td className="r">{fmt(data.base[key], f)}</td>
                <td className="r">{fmt(data.scenario_totals[key], f)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.pricing && (
        <PlannedPrice
          key={`${data.pricing.planned_price}-${data.pricing.target_margin_pct}`}
          id={id}
          p={data.pricing}
        />
      )}
      {data.suppliers.length > 0 && (
        <p className="muted small">
          {data.suppliers
            .map((x) =>
              t('{{name}}: «{{supplier}}» {{before}} → {{after}} ({{pct}})', {
                name: x.name,
                supplier: x.supplier,
                before: perUnit(x.price_before, x.unit),
                after: perUnit(x.price_after, x.unit),
                pct: signedPct(x.change_pct),
              }),
            )
            .join('; ')}
        </p>
      )}
      <h3>{t('Рядки «було / стало»')}</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t('Складник')}</th>
              <th className="r">{t('Кількість було')}</th>
              <th className="r">{t('Кількість стало')}</th>
              <th className="r">{t('Вартість було')}</th>
              <th className="r">{t('Вартість стало')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.type}-${r.name}`} className={r.changed ? 'changed' : undefined}>
                <td>
                  {r.name}{' '}
                  {r.qty_before === null ? (
                    <Badge kind="ok">{t('додано')}</Badge>
                  ) : r.qty_after === null ? (
                    <Badge kind="warn">{t('прибрано')}</Badge>
                  ) : (
                    r.changed && <Badge kind="info">{t('змінено')}</Badge>
                  )}
                </td>
                <td className="r">{num(r.qty_before, 3)}</td>
                <td className="r">{num(r.qty_after, 3)}</td>
                <td className="r">{money(r.cost_before)}</td>
                <td className="r">{money(r.cost_after)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function ScenarioEditor({ id, onDeleted }: { id: number; onDeleted: () => void }) {
  const { data } = useQuery({ queryKey: ['scenarios', id], queryFn: () => api<Scenario>(`/scenarios/${id}/`) });
  if (!data) return <div className="muted">{t('Завантаження…')}</div>;
  // a fresh form for every saved state of the scenario
  return <ScenarioForm key={data.updated_at} data={data} onDeleted={onDeleted} />;
}

function ScenarioForm({ data, onDeleted }: { data: Scenario; onDeleted: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const canEdit = useAuth().can('trial.edit');
  const id = data.id;
  const [rows, setRows] = useState<Row[]>(() =>
    data.lines.map((line) => ({ key: ++rowSeq, line, added: false, removed: false })),
  );
  const [initial] = useState(() => JSON.stringify({ y: data.yield_g, l: toPayload(rows) }));
  const [yieldG, setYieldG] = useState(data.yield_g);
  const [batchKg, setBatchKg] = useState('');
  const [adding, setAdding] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [focusKey, setFocusKey] = useState<number | null>(null);
  const dirty = JSON.stringify({ y: yieldG, l: toPayload(rows) }) !== initial;
  const removedCount = rows.filter((r) => r.removed).length;
  const refresh = () => qc.invalidateQueries({ queryKey: ['scenarios'] });
  const save = useMutation({
    mutationFn: () => patch<Scenario>(`/scenarios/${id}/`, { yield_g: yieldG, lines: toPayload(rows) }),
    onSuccess: () => {
      toast(t('Проробку збережено'));
      refresh();
    },
    onError: (e: unknown) => toast(errText(e), 'error'),
  });
  const writeOff = useMutation({
    mutationFn: () => post<WriteOff>('/writeoffs/', { scenario: id, batch_g: String(Number(batchKg) * 1000) }),
    onSuccess: () => {
      toast(t('Створено чернетку акта списання'));
      setBatchKg('');
      qc.invalidateQueries({ queryKey: ['writeoffs'] });
    },
    onError: (e: unknown) => toast(errText(e), 'error'),
  });
  const remove = useMutation({
    mutationFn: () => del(`/scenarios/${id}/`),
    onSuccess: () => {
      toast(t('Проробку видалено'));
      onDeleted();
      qc.removeQueries({ queryKey: ['scenarios', id] });
      void qc.invalidateQueries({ queryKey: ['scenarios', 'list'] });
    },
    onError: (e: unknown) => toast(errText(e), 'error'),
  });
  const set = (key: number, patchLine: Partial<ScenarioLine>) =>
    setRows(rows.map((r) => (r.key === key ? { ...r, line: { ...r.line, ...patchLine } } : r)));
  /** A new line disappears at once; a saved one is struck through until "Save" and can be brought back. */
  const toggleRemoved = (row: Row) =>
    setRows(
      row.added
        ? rows.filter((r) => r.key !== row.key)
        : rows.map((r) => (r === row ? { ...r, removed: !r.removed } : r)),
    );
  const existing = new Set(rows.filter((r) => !r.removed).map((r) => lineKey(r.line)));
  const addItems = (items: PickedItem[]) => {
    let pos = Math.max(0, ...rows.map((r) => r.line.pos));
    const fresh: Row[] = items.map((x) => ({
      key: ++rowSeq,
      added: true,
      removed: false,
      line: {
        id: 0,
        pos: ++pos,
        type: x.type,
        ingredient: x.ingredient,
        semi: x.semi,
        name: x.name,
        qty: '',
        unit: x.unit,
        waste_pct: null,
        price: null,
      } as ScenarioLine,
    }));
    setRows([...rows, ...fresh]);
    setFocusKey(fresh[0]?.key ?? null);
    setAdding(false);
    toast(t('Додано складників: {{n}}. Вкажіть кількість.', { n: items.length }));
  };
  return (
    <div className="card">
      <div className="page-title-row">
        <h2>{data.name}</h2>
        <Badge kind={data.status === 'ACCEPTED' ? 'ok' : undefined}>{data.status_title}</Badge>
      </div>
      <p className="muted small">
        {t('На основі рецептури')} <Link to={`/recipes/${data.recipe}`}>{data.recipe_name}</Link>.{' '}
        {t('Затверджена версія не змінюється.')}
      </p>
      {data.comment && <p className="muted small">{data.comment}</p>}
      <label className="field">
        <span>{t('Вихід партії, г')}</span>
        <input inputMode="decimal" value={yieldG} disabled={!canEdit} onChange={(e) => setYieldG(e.target.value)} />
      </label>
      <div className="lines-head">
        <h3>
          {t('Складники')} <span className="muted small">{rows.length - removedCount}</span>
        </h3>
        {canEdit && (
          <button type="button" className="secondary" onClick={() => setAdding(true)}>
            <Plus size={16} aria-hidden /> {t('Додати складник')}
          </button>
        )}
      </div>
      <div className="table-wrap">
        <table className="lines-table">
          <thead>
            <tr>
              <th>{t('Складник')}</th>
              <th className="r">{t('Кількість')}</th>
              <th>{t('Од.')}</th>
              <th className="r">{t('Ціна для сценарію')}</th>
              {canEdit && <th className="r" />}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const ln = row.line;
              const name = ln.name ?? '';
              return (
                <tr key={row.key} className={row.removed ? 'removed' : row.added ? 'added' : undefined}>
                  <td data-label={t('Складник')}>
                    {ln.type === 'SEMI' ? <i>{name}</i> : name} {row.added && <Badge kind="ok">{t('новий')}</Badge>}
                    {row.removed && <Badge kind="warn">{t('буде прибрано')}</Badge>}
                  </td>
                  <td className="r" data-label={t('Кількість')}>
                    <input
                      className="num"
                      inputMode="decimal"
                      aria-label={t('Кількість: {{name}}', { name })}
                      value={ln.qty}
                      placeholder="0"
                      autoFocus={row.key === focusKey}
                      disabled={!canEdit || row.removed}
                      onChange={(e) => set(row.key, { qty: e.target.value.replace(',', '.') })}
                    />
                  </td>
                  <td data-label={t('Од.')}>{unitLabel(ln.unit)}</td>
                  <td className="r" data-label={t('Ціна для сценарію')}>
                    {ln.type !== 'SEMI' && (
                      <input
                        className="num"
                        inputMode="decimal"
                        placeholder={t('з 1С')}
                        aria-label={t('Ціна: {{name}}', { name })}
                        value={ln.price ?? ''}
                        disabled={!canEdit || row.removed}
                        onChange={(e) => set(row.key, { price: e.target.value.replace(',', '.') || null })}
                      />
                    )}
                  </td>
                  {canEdit && (
                    <td className="r row-actions">
                      {row.removed ? (
                        <button
                          type="button"
                          className="row-btn"
                          aria-label={t('Повернути: {{name}}', { name })}
                          onClick={() => toggleRemoved(row)}
                        >
                          <Undo2 size={16} aria-hidden /> <span>{t('Повернути')}</span>
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="row-btn danger-text"
                          aria-label={t('Прибрати: {{name}}', { name })}
                          title={t('Прибрати складник')}
                          onClick={() => toggleRemoved(row)}
                        >
                          <Trash2 size={16} aria-hidden /> <span>{t('Прибрати')}</span>
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              );
            })}
            {rows.length === 0 && (
              <tr>
                <td colSpan={canEdit ? 5 : 4} className="muted">
                  {t('Складників немає. Натисніть «Додати складник».')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {canEdit && (
        <button type="button" className="ghost add-line-btn" onClick={() => setAdding(true)}>
          <Plus size={16} aria-hidden /> {t('Додати складник')}
        </button>
      )}
      {canEdit && (
        <div className="inline-form save-row">
          <button type="button" disabled={save.isPending || !dirty} onClick={() => save.mutate()}>
            {t('Зберегти й порівняти')}
          </button>
          {dirty && (
            <span className="muted small unsaved">
              {removedCount
                ? t('Є незбережені зміни; прибрати рядків: {{n}}', { n: removedCount })
                : t('Є незбережені зміни')}
            </span>
          )}
          <span className="spacer" />
          <button type="button" className="secondary danger-text" onClick={() => setConfirmDelete(true)}>
            <Trash2 size={16} aria-hidden /> {t('Видалити проробку')}
          </button>
        </div>
      )}
      {adding && (
        <IngredientPicker
          existing={existing}
          excludeSemi={data.recipe}
          onAdd={addItems}
          onClose={() => setAdding(false)}
        />
      )}
      {confirmDelete && (
        <ConfirmDialog
          title={t('Видалити проробку?')}
          text={t('Проробку «{{name}}» буде прибрано зі списку. Затверджена рецептура не зміниться.', {
            name: data.name,
          })}
          confirmLabel={t('Видалити')}
          busy={remove.isPending}
          onConfirm={() => remove.mutate()}
          onCancel={() => setConfirmDelete(false)}
        />
      )}
      <SupplierSwitch scenario={data} canEdit={canEdit} />
      <CompareView id={id} />
      {canEdit && (
        <>
          <h3>{t('Списати сировину на проробку')}</h3>
          <div className="inline-form">
            <input
              inputMode="decimal"
              aria-label={t('Заміс, кг')}
              placeholder={t('Заміс, кг')}
              value={batchKg}
              onChange={(e) => setBatchKg(e.target.value.replace(',', '.'))}
            />
            <button
              type="button"
              disabled={!(Number(batchKg) > 0) || writeOff.isPending}
              onClick={() => writeOff.mutate()}
            >
              {t('Створити акт')}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function WriteOffs() {
  const toast = useToast();
  const qc = useQueryClient();
  const canEdit = useAuth().can('trial.edit');
  const { data } = useQuery({ queryKey: ['writeoffs'], queryFn: () => api<Page<WriteOff>>('/writeoffs/') });
  const postDoc = useMutation({
    mutationFn: (id: number) => post<WriteOff>(`/writeoffs/${id}/post/`),
    onSuccess: (d) => {
      toast(t('Акт {{n}} проведено', { n: d.number }));
      qc.invalidateQueries({ queryKey: ['writeoffs'] });
    },
    onError: (e: unknown) => toast(errText(e), 'error'),
  });
  return (
    <div className="card">
      <header className="row-between">
        <h2>{t('Акти списання на проробку')}</h2>
        <DownloadMenu path="/writeoffs/" name="akty-spysannia" disabled={!data?.count} />
      </header>
      {data?.count === 0 ? (
        <Empty>{t('Актів ще немає')}</Empty>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t('Номер')}</th>
                <th>{t('Дата')}</th>
                <th>{t('Рецептура')}</th>
                <th className="r">{t('Заміс, кг')}</th>
                <th>{t('Статус')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data?.results.map((d) => (
                <tr key={d.id}>
                  <td>{d.number || t('чернетка')}</td>
                  <td>{d.date}</td>
                  <td>{d.recipe_name}</td>
                  <td className="r">{num(String(Number(d.batch_g) / 1000), 3)}</td>
                  <td>
                    <StatusBadge status={d.status} />
                  </td>
                  <td className="actions">
                    {canEdit && d.status === 'DRAFT' && (
                      <button type="button" className="link" onClick={() => postDoc.mutate(d.id)}>
                        {t('Провести')}
                      </button>
                    )}
                    <DownloadMenu inline doc={`/writeoffs/${d.id}/act/`} label={t('Акт')} name="akt" />
                    {d.status === 'POSTED' && (
                      <button
                        type="button"
                        className="link"
                        onClick={() => download(`/writeoffs/${d.id}/export-1c/`, 'writeoff.json')}
                      >
                        {t('Файл для 1С')}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

type Size = { diameter_from: string; diameter_to: string; height_from: string; height_to: string };
const NO_SIZE: Size = { diameter_from: '', diameter_to: '', height_from: '', height_to: '' };
const SIZE_FIELDS: [keyof Size, string][] = [
  ['diameter_from', 'Діаметр зараз, см'],
  ['diameter_to', 'Новий діаметр, см'],
  ['height_from', 'Висота зараз, см'],
  ['height_to', 'Нова висота, см'],
];

/** Only the filled sizes go to the API ("1,5" → "1.5"); the server checks that they come in pairs. */
function sizeBody(size: Size): Partial<Size> {
  return Object.fromEntries(
    Object.entries(size)
      .map(([k, v]) => [k, toDecimal(v)])
      .filter(([, v]) => v !== null),
  );
}

export default function Trials() {
  const toast = useToast();
  const qc = useQueryClient();
  const canEdit = useAuth().can('trial.edit');
  // ?scenario=ID — opened from another page (a trial with another supplier from the supplier dialog)
  const [params] = useSearchParams();
  const [selected, setSelected] = useState<number | null>(() => Number(params.get('scenario')) || null);
  const [picking, setPicking] = useState(false);
  const { data } = useQuery({ queryKey: ['scenarios', 'list'], queryFn: () => api<Page<Scenario>>('/scenarios/') });
  const [size, setSize] = useState<Size>(NO_SIZE);
  const create = useMutation({
    mutationFn: (recipe: number) => post<Scenario>('/scenarios/', { recipe, ...sizeBody(size) }),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ['scenarios'] });
      setSelected(s.id);
      setPicking(false);
      setSize(NO_SIZE);
    },
    onError: (e: unknown) => toast(errText(e), 'error'),
  });
  return (
    <>
      <PageHeader
        title={t('Проробки')}
        sub={t(
          'Сценарії «що-якщо» без бухгалтерії: змініть норми й ціни — програма покаже собівартість, харчову цінність і СР поруч із чинною рецептурою.',
        )}
        actions={
          <>
            <DownloadMenu path="/scenarios/" name="proroboky" disabled={!data?.count} />
            {canEdit && (
              <button type="button" onClick={() => setPicking(!picking)}>
                {t('Нова проробка')}
              </button>
            )}
          </>
        }
      />
      {picking && (
        <div className="card">
          <p className="muted small">
            {t(
              'Перерахунок торта під інший діаметр (необовʼязково): сировина, напівфабрикати й вихід зміняться в (Ø нов. / Ø був.)² разів, а якщо задати висоти — ще й у (H нов. / H був.); пакування лишиться як було.',
            )}
          </p>
          <div className="inline-form">
            {SIZE_FIELDS.map(([key, label]) => (
              <input
                key={key}
                inputMode="decimal"
                aria-label={t(label)}
                placeholder={t(label)}
                value={size[key]}
                onChange={(e) => setSize({ ...size, [key]: e.target.value })}
              />
            ))}
          </div>
          <RecipePicker
            selected={null}
            onSelect={(id) => create.mutate(id)}
            placeholder={t('Рецептура для проробки')}
          />
        </div>
      )}
      <div className="grid2 labels-layout">
        <div className="card">
          <ul className="pick-list">
            {data?.results.map((s) => (
              <li key={s.id}>
                <button
                  type="button"
                  className={s.id === selected ? 'link active' : 'link'}
                  onClick={() => setSelected(s.id)}
                >
                  {s.name}
                </button>
              </li>
            ))}
          </ul>
          {data?.count === 0 && <Empty>{t('Проробок ще немає')}</Empty>}
        </div>
        {selected ? (
          <ScenarioEditor key={selected} id={selected} onDeleted={() => setSelected(null)} />
        ) : (
          <Empty>{t('Оберіть проробку ліворуч')}</Empty>
        )}
      </div>
      <WriteOffs />
    </>
  );
}
