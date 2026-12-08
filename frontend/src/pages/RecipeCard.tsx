import { useQuery } from '@tanstack/react-query';
import { lazy, Suspense } from 'react';
import { Link, Navigate, useParams } from 'react-router-dom';
import { api } from '../api/client';
import type { Schema } from '../api/types';
import { useAuth } from '../auth/useAuth';
import { PageTabs } from '../components/PageTabs';
import { locale, t } from '../lib/i18n';
import { StatusBadge } from '../components/ui';
import CompositionTab from './recipe/Composition';
import OnecInfo from './recipe/OnecInfo';
import { DownloadMenu } from '../components/DownloadMenu';

const TechCardTab = lazy(() => import('./recipe/TechCard'));
const LineRecipeTab = lazy(() => import('./recipe/LineRecipe'));
const InstructionTab = lazy(() => import('./recipe/Instruction'));
const LabelTab = lazy(() => import('./recipe/Label'));
const VersionsTab = lazy(() => import('./recipe/Versions'));

type Recipe = Schema<'Recipe'>;
type TabKey = '' | 'tech-card' | 'line' | 'instruction' | 'label' | 'versions';

/** Card tabs; the instruction and the label exist only for a product, not for a semi-finished one. */
const TABS: Array<{ key: TabKey; title: string; productOnly?: boolean }> = [
  { key: '', title: 'Склад і собівартість' },
  { key: 'tech-card', title: 'Техкарта' },
  { key: 'line', title: 'Робоча рецептура' },
  { key: 'instruction', title: 'Інструкція (ТІ)', productOnly: true },
  { key: 'label', title: 'Етикетка', productOnly: true },
  { key: 'versions', title: 'Версії' },
];

/** Recipe card: everything about one recipe in tabs — composition and cost, tech card, line recipe,
 * technological instruction and label (earlier these were separate sections of the menu). */
export default function RecipeCard() {
  const { id = '', tab = '' } = useParams();
  const { can } = useAuth();
  const { data: r, error } = useQuery({
    queryKey: ['recipes', id, 'detail'],
    queryFn: () => api<Recipe>(`/recipes/${id}/`),
  });
  const prices = can('view.prices');
  const tabs = TABS.filter((x) => !x.productOnly || r?.kind !== 'SEMI');
  if (!TABS.some((x) => x.key === tab) || (r && !tabs.some((x) => x.key === tab))) {
    return <Navigate to={`/recipes/${id}`} replace />;
  }
  if (error) return <div className="error">{error.message}</div>;
  if (!r) return <div className="muted">{t('Завантаження…')}</div>;
  const Tab = {
    '': CompositionTab,
    'tech-card': TechCardTab,
    line: LineRecipeTab,
    instruction: InstructionTab,
    label: LabelTab,
    versions: VersionsTab,
  }[tab as TabKey];
  return (
    <>
      <Link to="/recipes">← {t('Рецептури')}</Link>
      <div className="page-title-row">
        <h1>{r.name}</h1>
        <div className="inline-form">
          <DownloadMenu doc={`/recipes/${id}/tech-card/`} label={t('Техкарта')} name="tekhkarta" />
          {prices && (
            <DownloadMenu doc={`/recipes/${id}/costing-card/`} label={t('Калькуляційна карта')} name="kalkuliatsiia" />
          )}
          {prices && (
            <DownloadMenu
              doc={`/recipes/${id}/signoff-card/`}
              label={t('Калькуляція на підпис')}
              name="kalkuliatsiia-na-pidpys"
            />
          )}
        </div>
      </div>
      <VersionLine r={r} />
      <OnecInfo r={r} />
      <PageTabs
        label={t('Розділи картки рецептури')}
        tabs={tabs.map((x) => ({
          to: x.key ? `/recipes/${id}/${x.key}` : `/recipes/${id}`,
          title: x.key === '' && !prices ? 'Склад рецептури' : x.title,
        }))}
      />
      <Suspense fallback={<div className="muted">{t('Завантаження…')}</div>}>
        <Tab key={`${id}-${tab}`} id={id} />
      </Suspense>
    </>
  );
}

/** Under the title: which version the card shows, its status and when it was approved (or where the draft came
 * from) — the history and the comparison are on the «Версії» tab. */
function VersionLine({ r }: { r: Recipe }) {
  const v = r.current_version;
  if (!v) return <p className="muted small">{t('Версії ще немає: склад не задано.')}</p>;
  const day = (iso: string) => new Date(iso).toLocaleDateString(locale());
  return (
    <p className="muted small version-line">
      {t('Версія')} v{v.no} <StatusBadge status={v.status} />{' '}
      {v.approved_at
        ? t('затверджено {{date}}', { date: day(v.approved_at) })
        : t('створено {{date}}', { date: day(v.created_at) })}
      {v.comment ? ` · ${v.comment}` : ''} · <Link to={`/recipes/${r.id}/versions`}>{t('історія версій')}</Link>
    </p>
  );
}
