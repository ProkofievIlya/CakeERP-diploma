import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api, ApiError, post, qs } from '../api/client';
import type { Ingredient, Page, Recipe, Schema } from '../api/types';
import { Pagination } from '../components/Pagination';
import { useToast } from '../components/toast';
import { Badge, Empty, PageHeader, Tabs } from '../components/ui';
import { t } from '../lib/i18n';
import { DownloadMenu } from '../components/DownloadMenu';

type Unmatched = Schema<'Unmatched'>;
type Entity = 'ingredient' | 'recipe';
type BulkResult = Schema<'LinkBulkResult'>;
const PAGE_SIZE = 25;
/** A suggestion this close is accepted by the bulk button (the technologist sees every pair before pressing it). */
const SURE = 0.9;
const KIND: Record<string, string> = { RAW: 'Сировина', PACK: 'Упаковка', PRODUCT: 'Виріб', SEMI: 'Напівфабрикат' };

/** Free search among 1C recipes when none of the suggestions fits. */
function SearchRecipes({ onPick }: { onPick: (id: number, name: string) => void }) {
  const [q, setQ] = useState('');
  const found = useQuery({
    queryKey: ['recipes', 'search-1c', q],
    queryFn: () => api<Page<Recipe>>(`/recipes/${qs({ scope: 'PRODUCTION', search: q, page_size: 8 })}`),
    enabled: q.trim().length >= 2,
  });
  const fromOneC = found.data?.results.filter((r) => r.external_id) ?? [];
  return (
    <div className="candidates">
      <input
        type="search"
        placeholder={t('Пошук рецептури з 1С')}
        aria-label={t('Пошук рецептури з 1С')}
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      {fromOneC.map((r) => (
        <button key={r.id} type="button" className="link" onClick={() => onPick(r.id as number, r.name)}>
          {r.name}
        </button>
      ))}
      {found.data && fromOneC.length === 0 && <span className="muted small">{t('Нічого не знайдено')}</span>}
    </div>
  );
}

/** Free search in the 1C catalogue when none of the suggestions fits. */
function SearchOneC({ kind, onPick }: { kind: string; onPick: (id: number, name: string) => void }) {
  const [q, setQ] = useState('');
  const found = useQuery({
    queryKey: ['ingredients', 'linked', kind, q],
    queryFn: () => api<Page<Ingredient>>(`/ingredients/${qs({ linked: 1, kind, search: q, page_size: 8 })}`),
    enabled: q.trim().length >= 2,
  });
  return (
    <div className="candidates">
      <input
        type="search"
        placeholder={t('Пошук у довіднику 1С: назва або код')}
        aria-label={t('Пошук у довіднику 1С')}
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      {found.data?.results.map((i) => (
        <button key={i.id} type="button" className="link" onClick={() => onPick(i.id as number, i.name)}>
          {i.name} {i.code_1c && <span className="muted small">· {i.code_1c}</span>}
        </button>
      ))}
      {found.data?.count === 0 && <span className="muted small">{t('Нічого не знайдено')}</span>}
    </div>
  );
}

function MatchRow({ row, entity, onLinked }: { row: Unmatched; entity: Entity; onLinked: () => void }) {
  const toast = useToast();
  const [target, setTarget] = useState<{ id: number; name: string } | null>(
    row.candidates[0] ? { id: row.candidates[0].id, name: row.candidates[0].name } : null,
  );
  const [searching, setSearching] = useState(row.candidates.length === 0);
  const link = useMutation({
    mutationFn: () =>
      entity === 'recipe'
        ? post('/integration/1c/link-recipe/', { recipe: row.id, target: target?.id })
        : post('/integration/1c/link/', { ingredient: row.id, target: target?.id }),
    onSuccess: () => {
      toast(t('«{{a}}» тепер «{{b}}» в усіх рецептурах', { a: row.name, b: target?.name ?? '' }));
      onLinked();
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  return (
    <tr className="match-row">
      <td>
        <b>{row.name}</b>
        <div className="muted small">
          {KIND[row.kind] ? t(KIND[row.kind]) : row.kind} · {t('у рецептурах: {{n}}', { n: row.used_in })}
        </div>
      </td>
      <td className="wide" data-label={t('Запис з 1С')}>
        <div className="candidates" role="radiogroup" aria-label={t('Запис з 1С для «{{name}}»', { name: row.name })}>
          {row.candidates.map((c) => (
            <label key={c.id}>
              <input
                type="radio"
                name={`match-${row.id}`}
                checked={target?.id === c.id}
                onChange={() => setTarget({ id: c.id, name: c.name })}
              />
              <span>
                {c.name}
                {(c.group_1c || c.code_1c) && (
                  <span className="muted small"> · {[c.group_1c, c.code_1c].filter(Boolean).join(' · ')}</span>
                )}
              </span>
              <Badge kind={c.score >= 0.8 ? 'ok' : 'info'}>{Math.round(c.score * 100)}%</Badge>
            </label>
          ))}
          {searching && entity === 'recipe' && (
            <SearchRecipes
              onPick={(id, name) => {
                setTarget({ id, name });
                setSearching(false);
              }}
            />
          )}
          {searching && entity === 'ingredient' && (
            <SearchOneC
              kind={row.kind}
              onPick={(id, name) => {
                setTarget({ id, name });
                setSearching(false);
              }}
            />
          )}
          {!searching && (
            <button type="button" className="link" onClick={() => setSearching(true)}>
              {t('Іншого немає в підказках — знайти в 1С')}
            </button>
          )}
          {target && !row.candidates.some((c) => c.id === target.id) && (
            <span className="small">
              {t('Обрано:')} <b>{target.name}</b>
            </span>
          )}
        </div>
      </td>
      <td className="actions">
        <button type="button" disabled={!target || link.isPending} onClick={() => link.mutate()}>
          {t('Прив’язати')}
        </button>
      </td>
    </tr>
  );
}

export default function Matching() {
  const qc = useQueryClient();
  const toast = useToast();
  const [entity, setEntity] = useState<Entity>('ingredient');
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const list = useQuery({
    queryKey: ['1c', 'unmatched', entity, page, search],
    queryFn: () =>
      api<Page<Unmatched>>(
        `/integration/1c/unmatched/${qs({ type: entity === 'recipe' ? 'recipe' : undefined, page, search: search || undefined })}`,
      ),
    placeholderData: keepPreviousData,
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['1c'] });
    qc.invalidateQueries({ queryKey: ['ingredients'] });
    qc.invalidateQueries({ queryKey: ['recipes'] });
    qc.invalidateQueries({ queryKey: ['notifications', 'counters'] });
  };
  const sure = (list.data?.results ?? []).filter((r) => r.candidates[0] && r.candidates[0].score >= SURE);
  const bulk = useMutation({
    mutationFn: () =>
      post<BulkResult>('/integration/1c/link-bulk/', {
        entity,
        pairs: sure.map((r) => ({ record: r.id, target: r.candidates[0].id })),
      }),
    onSuccess: (r) => {
      toast(t('Прив’язано: {{n}}', { n: r.linked }));
      r.remarks.forEach((x) => toast(x, 'error'));
      refresh();
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  return (
    <>
      <PageHeader
        title={t('Зіставлення з 1С')}
        sub={t(
          'Назви з файлу технолога застарілі, актуальні — у 1С. Оберіть запис з 1С: рецептури, ціни й синоніми перейдуть на нього, а наступні файли з цією назвою зіставляться самі.',
        )}
      />
      <Tabs<Entity>
        tabs={[
          ['ingredient', t('Сировина й упаковка')],
          ['recipe', t('Рецептури з файлу технолога')],
        ]}
        value={entity}
        onChange={(v) => {
          setEntity(v);
          setPage(1);
        }}
      />
      <div className="toolbar">
        <input
          type="search"
          placeholder={t('Пошук за назвою')}
          aria-label={t('Пошук за назвою')}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
        />
        {list.data && <span className="muted">{t('без зіставлення: {{n}}', { n: list.data.count })}</span>}
        {sure.length > 0 && (
          <button
            type="button"
            disabled={bulk.isPending}
            title={t('Перша підказка ≥ 90 % у кожному рядку сторінки — перегляньте пари перед натисканням')}
            onClick={() => bulk.mutate()}
          >
            {t('Прийняти впевнені підказки на сторінці ({{n}})', { n: sure.length })}
          </button>
        )}
        <DownloadMenu
          path="/integration/1c/unmatched/"
          params={{ type: entity === 'recipe' ? 'recipe' : undefined, search }}
          name="zistavlennia-1c"
          disabled={!list.data?.count}
        />
      </div>
      {list.data?.count === 0 ? (
        <Empty>
          {entity === 'recipe' ? t('Усі рецептури з файлу зіставлено з 1С') : t('Усі складові зіставлено з 1С')}
        </Empty>
      ) : (
        <div className="table-wrap">
          <table className="stack-table">
            <thead>
              <tr>
                <th>{t('Назва у програмі')}</th>
                <th>{t('Запис з 1С')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {list.data?.results.map((row) => (
                <MatchRow key={`${entity}-${row.id}`} row={row} entity={entity} onLinked={refresh} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pagination page={page} pageSize={PAGE_SIZE} count={list.data?.count ?? 0} onPage={setPage} />
    </>
  );
}
