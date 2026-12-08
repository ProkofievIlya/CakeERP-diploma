import { useQuery } from '@tanstack/react-query';
import { CakeSlice, CornerDownLeft, Languages, Moon, Search, Sun, type LucideIcon } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api/client';
import type { Page, Recipe } from '../api/types';
import { useAuth } from '../auth/useAuth';
import { chooseLang, chooseTheme } from '../auth/prefs';
import { matches } from '../lib/search';
import { allowedTabs, EXTRA_PAGES, isVisible, menuPath, menuTitle, MODULES } from '../modules';
import { LANGS, t, useLang, type Lang } from '../lib/i18n';

interface Command {
  id: string;
  group: string;
  title: string;
  hint?: string;
  icon: LucideIcon;
  run: () => void;
}

const KIND: Record<string, string> = { PRODUCT: 'Виріб', SEMI: 'Напівфабрикат' };

/** The typed text after a pause: the recipe search does not hit the server on every key. */
function useDebounced(value: string, delay = 250): string {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), delay);
    return () => clearTimeout(id);
  }, [value, delay]);
  return v;
}

/**
 * Ctrl+K: jump to a section or straight to a recipe by its name, switch the theme or the language;
 * only sections the user's role allows.
 */
export function CommandPalette({ onClose }: { onClose: () => void }) {
  const { can } = useAuth();
  const navigate = useNavigate();
  const [q, setQ] = useState('');
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);

  const lang = useLang(); // titles below are translated: rebuild them when the language changes
  const all = useMemo<Command[]>(() => {
    const go = (to: string) => () => navigate(to);
    return [
      ...MODULES.filter((m) => isVisible(m, can)).flatMap((m) => [
        {
          id: `nav:${m.path}`,
          group: t('Розділи'),
          title: t(menuTitle(m, can)),
          hint: m.group ? t(m.group) : undefined,
          icon: m.icon,
          run: go(menuPath(m, can)),
        },
        // the other tabs of the section are found by their own names ("Журнал дій", "Розбір чернеток")
        ...allowedTabs(m, can)
          .filter((x) => x.path !== menuPath(m, can))
          .map((x) => ({
            id: `nav:${x.path}`,
            group: t('Розділи'),
            title: t(x.title),
            hint: t(m.title),
            icon: x.icon,
            run: go(x.path),
          })),
      ]),
      ...EXTRA_PAGES.filter((x) => can(x.perm)).map((x) => ({
        id: `nav:${x.path}`,
        group: t('Розділи'),
        title: t(x.title),
        hint: t('Робочий стіл'),
        icon: x.icon,
        run: go(x.path),
      })),
      {
        id: 'theme:light',
        group: t('Оформлення'),
        title: t('Світла тема'),
        icon: Sun,
        run: () => chooseTheme('light'),
      },
      { id: 'theme:dark', group: t('Оформлення'), title: t('Темна тема'), icon: Moon, run: () => chooseTheme('dark') },
      ...(Object.keys(LANGS) as Lang[]).map((l) => ({
        id: `lang:${l}`,
        group: t('Мова інтерфейсу'),
        title: LANGS[l],
        icon: Languages,
        run: () => chooseLang(l),
      })),
    ];
  }, [can, navigate, lang]);

  // recipes by name (the same search as the «Рецептури» list), from two letters on
  const term = useDebounced(q.trim());
  const found = useQuery({
    queryKey: ['recipes', 'palette', term],
    queryFn: () => api<Page<Recipe>>(`/recipes/?search=${encodeURIComponent(term)}&page_size=7`),
    enabled: term.length >= 2 && can('view'),
    staleTime: 30_000,
  });
  const items = useMemo(() => {
    const own = all.filter((c) => !q.trim() || matches(`${c.title} ${c.hint ?? ''} ${c.group}`, q));
    const recipes: Command[] =
      term.length >= 2
        ? (found.data?.results ?? []).map((r) => ({
            id: `recipe:${r.id}`,
            group: t('Рецептури'),
            title: r.name,
            hint: KIND[r.kind] ? t(KIND[r.kind]) : undefined,
            icon: CakeSlice,
            run: () => navigate(`/recipes/${r.id}`),
          }))
        : [];
    return [...own, ...recipes];
  }, [all, q, term, found.data, navigate]);

  useEffect(() => {
    listRef.current?.querySelector('li.active')?.scrollIntoView?.({ block: 'nearest' });
  }, [active]);

  const run = (c: Command | undefined) => {
    if (!c) return;
    onClose();
    c.run();
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const n = items.length || 1;
      setActive((a) => (a + (e.key === 'ArrowDown' ? 1 : n - 1)) % n);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      run(items[active]);
    } else if (e.key === 'Escape') {
      onClose();
    }
  };

  let last = '';
  return (
    <div className="cmdk-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="cmdk" role="dialog" aria-modal="true" aria-label={t('Пошук за розділами та діями')}>
        <div className="cmdk-input">
          <Search size={18} />
          <input
            autoFocus
            value={q}
            placeholder={t('Розділ, рецептура або дія…')}
            onChange={(e) => {
              setQ(e.target.value);
              setActive(0);
            }}
            onKeyDown={onKey}
            role="combobox"
            aria-expanded="true"
            aria-controls="cmdk-list"
            aria-activedescendant={items[active] ? `cmdk-${items[active].id}` : undefined}
          />
          <kbd>Esc</kbd>
        </div>
        <ul id="cmdk-list" role="listbox" ref={listRef}>
          {items.length === 0 && (
            <li className="cmdk-group">{found.isFetching ? t('Шукаю…') : t('Нічого не знайдено')}</li>
          )}
          {items.map((c, i) => {
            const head = c.group !== last;
            last = c.group;
            return (
              <li key={c.id} role="presentation" style={{ display: 'contents' }}>
                {head && <div className="cmdk-group">{c.group}</div>}
                <div
                  id={`cmdk-${c.id}`}
                  role="option"
                  aria-selected={i === active}
                  className={i === active ? 'cmdk-item active' : 'cmdk-item'}
                  onMouseMove={() => setActive(i)}
                  onClick={() => run(c)}
                >
                  <c.icon size={18} />
                  {c.title}
                  {c.hint && <small>{c.hint}</small>}
                </div>
              </li>
            );
          })}
        </ul>
        <footer>
          <span>
            <kbd>↑</kbd> <kbd>↓</kbd> {t('вибір')}
          </span>
          <span>
            <kbd>
              <CornerDownLeft size={10} />
            </kbd>{' '}
            {t('відкрити')}
          </span>
        </footer>
      </div>
    </div>
  );
}
