import { useRecipes } from '../api/hooks';
import { t } from '../lib/i18n';
import { Empty } from './ui';
import { useListState } from './useListState';

/** Left-hand list for choosing a recipe: search plus the first 20 matches. */
export function RecipePicker({
  selected,
  onSelect,
  kind,
  placeholder,
}: {
  selected: number | null;
  onSelect: (id: number, name: string) => void;
  kind?: 'PRODUCT' | 'SEMI';
  placeholder: string;
}) {
  const { search, setSearch, debounced } = useListState();
  const list = useRecipes({ search: debounced, kind, page_size: 20 });
  return (
    <div className="card">
      <input
        type="search"
        placeholder={placeholder}
        aria-label={placeholder}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      <ul className="pick-list">
        {list.data?.results.map((r) => (
          <li key={r.id}>
            <button
              type="button"
              className={r.id === selected ? 'link active' : 'link'}
              onClick={() => onSelect(r.id as number, r.name)}
            >
              {r.name}
            </button>
          </li>
        ))}
      </ul>
      {list.data?.count === 0 && <Empty>{t('Нічого не знайдено')}</Empty>}
    </div>
  );
}
