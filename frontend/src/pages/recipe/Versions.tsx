import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../api/client';
import type { Cost, Page, Schema } from '../../api/types';
import { useAuth } from '../../auth/useAuth';
import { StatusBadge } from '../../components/ui';
import { money, num } from '../../lib/format';
import { locale, t } from '../../lib/i18n';
import { versionDiff } from '../../lib/versionDiff';
import { DownloadMenu } from '../../components/DownloadMenu';

type Version = Schema<'RecipeVersion'>;

const day = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleDateString(locale()) : '—');

const CHANGE: Record<string, string> = { added: 'додано', removed: 'прибрано', changed: 'змінено', same: '' };

/** Tab "Версії" of the recipe card: every version (from 1C, the technologist's file or edited here) with its status
 * and who approved it, and a comparison of two of them: composition, batch yield and cost of 1 kg. */
export default function VersionsTab({ id }: { id: string }) {
  const { can } = useAuth();
  const prices = can('view.prices');
  const { data, error, isLoading } = useQuery({
    queryKey: ['recipe-versions', id],
    queryFn: () => api<Page<Version>>(`/recipe-versions/?recipe=${id}&page_size=100`),
  });
  const versions = [...(data?.results ?? [])].sort((a, b) => b.no - a.no);
  const [pick, setPick] = useState<{ before?: number; after?: number }>({});
  const after = versions.find((v) => v.id === pick.after) ?? versions[0];
  const before = versions.find((v) => v.id === pick.before) ?? versions.find((v) => v.no < (after?.no ?? 0));
  const costOf = (v: Version | undefined) => ({
    queryKey: ['recipes', id, 'cost', v?.id],
    queryFn: () => api<Cost>(`/recipes/${id}/cost/?version=${v!.id}`),
    enabled: prices && !!v,
  });
  const costBefore = useQuery(costOf(before));
  const costAfter = useQuery(costOf(after));

  if (error) return <div className="error">{error.message}</div>;
  if (isLoading) return <div className="muted">{t('Завантаження…')}</div>;
  if (!versions.length) return <p className="muted">{t('У рецептури ще немає версій.')}</p>;

  const rows = before && after ? versionDiff(before.lines ?? [], after.lines ?? []) : [];
  const changed = rows.filter((r) => r.change !== 'same');
  return (
    <>
      <div className="toolbar">
        <DownloadMenu path="/recipe-versions/" params={{ recipe: id }} name="versii" />
      </div>
      <div className="table-wrap card">
        <table className="stack-table">
          <thead>
            <tr>
              <th>{t('Версія')}</th>
              <th>{t('Статус')}</th>
              <th>{t('Звідки')}</th>
              <th>{t('Створено')}</th>
              <th>{t('Затверджено')}</th>
              <th className="r">{t('Вихід, г')}</th>
              <th>{t('Порівняти')}</th>
            </tr>
          </thead>
          <tbody>
            {versions.map((v) => (
              <tr key={v.id}>
                <td data-label={t('Версія')}>v{v.no}</td>
                <td data-label={t('Статус')}>
                  <StatusBadge status={v.status} />
                </td>
                <td data-label={t('Звідки')}>{v.comment || v.created_by_name || '—'}</td>
                <td data-label={t('Створено')}>{day(v.created_at)}</td>
                <td data-label={t('Затверджено')}>
                  {v.approved_at ? `${day(v.approved_at)}${v.approved_by_name ? `, ${v.approved_by_name}` : ''}` : '—'}
                </td>
                <td className="r" data-label={t('Вихід, г')}>
                  {num(v.yield_g, 1)}
                </td>
                <td data-label={t('Порівняти')}>
                  <label className="inline">
                    <input
                      type="radio"
                      name="before"
                      checked={before?.id === v.id}
                      onChange={() => setPick({ ...pick, before: v.id })}
                    />
                    {t('було')}
                  </label>{' '}
                  <label className="inline">
                    <input
                      type="radio"
                      name="after"
                      checked={after?.id === v.id}
                      onChange={() => setPick({ ...pick, after: v.id })}
                    />
                    {t('стало')}
                  </label>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!before || !after || before.id === after.id ? (
        <p className="muted">{t('Одна версія — порівнювати ні з чим. Оберіть «було» і «стало» в різних рядках.')}</p>
      ) : (
        <div className="card">
          <h2>{t('Що змінилося: v{{a}} → v{{b}}', { a: before.no, b: after.no })}</h2>
          <p className="muted">
            {t('Вихід партії')}: {num(before.yield_g, 1)} → {num(after.yield_g, 1)} {t('г')}
            {prices && (
              <>
                {' · '}
                {t('собівартість 1 кг')}: {money(costBefore.data?.cost_per_kg)} → {money(costAfter.data?.cost_per_kg)}
              </>
            )}
          </p>
          {!changed.length && <p>{t('Склад однаковий.')}</p>}
          <div className="table-wrap">
            <table className="stack-table">
              <thead>
                <tr>
                  <th>{t('Складник')}</th>
                  <th className="r">{t('Було')}</th>
                  <th className="r">{t('Стало')}</th>
                  <th>{t('Зміна')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.key} className={r.change === 'same' ? 'muted' : undefined}>
                    <td data-label={t('Складник')}>{r.name}</td>
                    <td className="r" data-label={t('Було')}>
                      {r.before === null ? '—' : `${num(String(r.before), 3)} ${r.unit === 'pcs' ? t('шт') : t('г')}`}
                    </td>
                    <td className="r" data-label={t('Стало')}>
                      {r.after === null ? '—' : `${num(String(r.after), 3)} ${r.unit === 'pcs' ? t('шт') : t('г')}`}
                    </td>
                    <td data-label={t('Зміна')}>{CHANGE[r.change] ? t(CHANGE[r.change]) : ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
