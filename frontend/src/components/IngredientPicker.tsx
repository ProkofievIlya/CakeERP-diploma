import { Check, Clock, Search } from 'lucide-react';
import { useRef, useState, type KeyboardEvent } from 'react';
import { useIngredients, useRecipes } from '../api/hooks';
import type { Ingredient, Recipe } from '../api/types';
import { perUnit, unitLabel } from '../lib/format';
import { t } from '../lib/i18n';
import { Modal } from './Modal';
import { readRecent, rememberRecent, type PickedItem } from './recentPicks';
import { useListState } from './useListState';

export type { PickedItem } from './recentPicks';

type Kind = '' | 'RAW' | 'PACK' | 'SEMI';
type Row = PickedItem & {
  hint: string;
  unitText: string;
  price: string | null;
  priceUnit: string;
  alias: string | null;
};

const KINDS: [Kind, string][] = [
  ['', 'Усе'],
  ['RAW', 'Сировина'],
  ['PACK', 'Пакування'],
  ['SEMI', 'Напівфабрикати'],
];
const TYPE_LABEL: Record<PickedItem['type'], string> = {
  RAW: 'сировина',
  PACK: 'пакування',
  SEMI: 'напівфабрикат',
};
const STEP = 30;
/** The synonym that matched the search when the main name does not contain it ("також: Какао Barry"). */
function matchedAlias(name: string, others: string[] | undefined, search: string): string | null {
  const q = search.trim().toLowerCase();
  if (!q || name.toLowerCase().includes(q)) return null;
  return others?.find((o) => o.toLowerCase().includes(q)) ?? others?.[0] ?? null;
}

function ingredientRow(x: Ingredient, search: string): Row {
  const type = x.kind === 'PACK' ? 'PACK' : 'RAW';
  return {
    key: `i${x.id}`,
    type,
    ingredient: x.id,
    semi: null,
    name: x.name,
    unit: x.unit === 'pcs' ? 'pcs' : 'g',
    hint: x.category_name ?? '',
    unitText: unitLabel(x.unit),
    price: x.current_price,
    priceUnit: x.unit,
    alias: matchedAlias(x.name, x.other_names, search),
  };
}

function semiRow(x: Recipe, search: string): Row {
  return {
    key: `s${x.id}`,
    type: 'SEMI',
    ingredient: null,
    semi: x.id,
    name: x.name,
    unit: 'g',
    hint: [x.category_name, x.scope === 'LAB' ? t('лабораторний') : ''].filter(Boolean).join(' · '),
    unitText: unitLabel('g'),
    price: null,
    priceUnit: 'g',
    alias: matchedAlias(x.name, x.other_names, search),
  };
}

/**
 * Dialog for adding components: browse or search (by name, 1С synonyms and code) raw materials, packaging and
 * semi-finished products, tick several at once and add them in one go. Items already in the list are marked;
 * the recipe itself (`excludeSemi`) is not offered, so a recipe cannot contain itself.
 */
export function IngredientPicker({
  existing,
  excludeSemi,
  onAdd,
  onClose,
}: {
  existing: Set<string>;
  excludeSemi?: number;
  onAdd: (items: PickedItem[]) => void;
  onClose: () => void;
}) {
  const { search, setSearch, debounced } = useListState(250);
  const [kind, setKind] = useState<Kind>('');
  const [limit, setLimit] = useState(STEP);
  const [picked, setPicked] = useState<Map<string, PickedItem>>(new Map());
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);
  const [recent] = useState(readRecent);

  const q = debounced.trim();
  const wantIngs = kind !== 'SEMI';
  const wantSemis = kind === '' || kind === 'SEMI';
  const ings = useIngredients(
    wantIngs ? { search: q || undefined, kind: kind || undefined, page_size: limit } : { page_size: 1 },
  );
  const semis = useRecipes(wantSemis ? { search: q || undefined, kind: 'SEMI', page_size: limit } : { page_size: 1 });

  const rows: Row[] = [
    ...(wantIngs ? (ings.data?.results ?? []).map((x) => ingredientRow(x, q)) : []),
    ...(wantSemis ? (semis.data?.results ?? []).filter((x) => x.id !== excludeSemi).map((x) => semiRow(x, q)) : []),
  ];
  const total = (wantIngs ? (ings.data?.count ?? 0) : 0) + (wantSemis ? (semis.data?.count ?? 0) : 0);
  const loading = (wantIngs && ings.isLoading) || (wantSemis && semis.isLoading);
  const more = (wantIngs && (ings.data?.count ?? 0) > limit) || (wantSemis && (semis.data?.count ?? 0) > limit);
  const showRecent = !search && kind === '' && recent.length > 0;

  const toggle = (item: PickedItem) => {
    if (existing.has(item.key)) return;
    const next = new Map(picked);
    if (next.has(item.key)) next.delete(item.key);
    else next.set(item.key, item);
    setPicked(next);
  };
  const strip = (r: Row): PickedItem => ({
    key: r.key,
    type: r.type,
    ingredient: r.ingredient,
    semi: r.semi,
    name: r.name,
    unit: r.unit,
  });
  const submit = () => {
    if (!picked.size) return;
    const items = [...picked.values()];
    rememberRecent(items);
    onAdd(items);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const n = Math.max(0, Math.min(rows.length - 1, active + (e.key === 'ArrowDown' ? 1 : -1)));
      setActive(n);
      listRef.current?.children[n]?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (e.ctrlKey || e.metaKey) submit();
      else if (rows[active]) toggle(strip(rows[active]));
    }
  };
  const changeKind = (k: Kind) => {
    setKind(k);
    setLimit(STEP);
    setActive(0);
  };

  return (
    <Modal
      title={t('Додати складники')}
      onClose={onClose}
      className="picker-modal"
      footer={
        <>
          <span className="muted small picker-count">
            {picked.size ? t('Обрано: {{n}}', { n: picked.size }) : t('Позначте одну або кілька позицій')}
          </span>
          <button type="button" className="secondary" onClick={onClose}>
            {t('Скасувати')}
          </button>
          <button type="button" disabled={!picked.size} onClick={submit}>
            {picked.size ? t('Додати ({{n}})', { n: picked.size }) : t('Додати')}
          </button>
        </>
      }
    >
      <div className="picker-search">
        <Search size={16} aria-hidden />
        <input
          type="search"
          autoFocus
          placeholder={t('Назва, синонім з 1С або код')}
          aria-label={t('Пошук складника')}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setActive(0);
            setLimit(STEP);
          }}
          onKeyDown={onKeyDown}
        />
      </div>
      <div className="segmented picker-kinds" role="group" aria-label={t('Вид складника')}>
        {KINDS.map(([k, label]) => (
          <button key={k || 'all'} type="button" aria-pressed={kind === k} onClick={() => changeKind(k)}>
            {t(label)}
          </button>
        ))}
      </div>
      {picked.size > 0 && (
        <div className="picker-picked" aria-label={t('Обрані позиції')}>
          {[...picked.values()].map((p) => (
            <button
              key={p.key}
              type="button"
              className="chip active"
              title={t('Прибрати з вибору')}
              onClick={() => toggle(p)}
            >
              {p.name} ✕
            </button>
          ))}
        </div>
      )}
      {showRecent && (
        <div className="picker-recent">
          <span className="muted small">
            <Clock size={14} aria-hidden /> {t('Нещодавні')}
          </span>
          {recent.map((r) => (
            <button
              key={r.key}
              type="button"
              className={picked.has(r.key) ? 'chip active' : 'chip'}
              disabled={existing.has(r.key) || r.semi === excludeSemi}
              aria-pressed={picked.has(r.key)}
              onClick={() => toggle(r)}
            >
              {r.name}
            </button>
          ))}
        </div>
      )}
      <p className="muted small picker-total">
        {loading
          ? t('Завантаження…')
          : q
            ? t('Знайдено: {{n}}', { n: total })
            : t('Усього позицій: {{n}}. Почніть вводити назву, щоб звузити список.', { n: total })}
      </p>
      <ul className="picker-list" ref={listRef}>
        {rows.map((r, i) => {
          const already = existing.has(r.key);
          const on = picked.has(r.key);
          return (
            <li
              key={r.key}
              className={[i === active ? 'active' : '', on ? 'on' : '', already ? 'already' : ''].join(' ').trim()}
              onMouseEnter={() => setActive(i)}
            >
              <label>
                <input type="checkbox" checked={on || already} disabled={already} onChange={() => toggle(strip(r))} />
                <span className="picker-main">
                  <span className={r.type === 'SEMI' ? 'picker-name semi' : 'picker-name'}>{r.name}</span>
                  <span className="picker-meta">
                    <span className={`kind-tag ${r.type.toLowerCase()}`}>{t(TYPE_LABEL[r.type])}</span>
                    {r.hint && <span>{r.hint}</span>}
                    {r.alias && <span>{t('також: {{name}}', { name: r.alias })}</span>}
                  </span>
                </span>
                <span className="picker-side">
                  {already ? (
                    <span className="badge">
                      <Check size={12} aria-hidden /> {t('уже є')}
                    </span>
                  ) : r.type === 'SEMI' ? (
                    <span className="muted small">{r.unitText}</span>
                  ) : (
                    <span className="muted small">{r.price ? perUnit(r.price, r.priceUnit) : r.unitText}</span>
                  )}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
      {!loading && rows.length === 0 && (
        <div className="empty">
          {t('Нічого не знайдено. Спробуйте коротше слово або інший вид — шукаємо і за синонімами з 1С.')}
        </div>
      )}
      {more && (
        <button type="button" className="ghost picker-more" onClick={() => setLimit(limit + STEP)}>
          {t('Показати ще')}
        </button>
      )}
    </Modal>
  );
}
