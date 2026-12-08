import { useQuery } from '@tanstack/react-query';
import { Bell, CakeSlice, type LucideIcon, ShieldAlert, Stamp, TrendingDown, Wheat } from 'lucide-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api, qs } from '../api/client';
import { useCounters, useHealth, useRecipes } from '../api/hooks';
import type { PriceChange, Schema } from '../api/types';
import { useAuth } from '../auth/useAuth';
import { ChangeBadge } from '../components/ChangeBadge';
import { Badge, Empty } from '../components/ui';
import { todayIso } from '../lib/dates';
import { perUnit } from '../lib/format';
import { locale, t } from '../lib/i18n';
import { navItem } from '../modules';

const LABELS: Record<string, string> = {
  postgres: 'PostgreSQL — облік',
  analytics: 'SQLite — аналітика',
  redis: 'Redis — черга задач',
};

/** The technologist's working day, in order: each step is a section of the menu. */
const FLOW: Array<[string, string]> = [
  ['/integration', 'Отримати з 1С сировину, ціни й нормативи; завантажити свій xlsx'],
  ['/integration/matching', 'Зіставити назви з файлу з номенклатурою 1С'],
  ['/ingredients', 'Заповнити картку сировини: харчова цінність, склад, алергени'],
  ['/recipes', 'Скласти рецептуру й затвердити версію; у картці — техкарта, робоча рецептура, ТІ й етикетка'],
  ['/costing', 'Калькуляційна карта й калькуляція на підпис'],
  ['/trials', 'Проробки «що-якщо» й списання на них'],
  ['/labels', 'Перевірка макетів етикеток і файлу штрихкодів'],
];

const daysAgo = (n: number) => {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return todayIso(d);
};

function greeting(h = new Date().getHours()): string {
  if (h < 5) return t('Доброї ночі');
  if (h < 12) return t('Доброго ранку');
  if (h < 18) return t('Добрий день');
  return t('Добрий вечір');
}

function Stat({
  to,
  icon: Icon,
  label,
  value,
  note,
  tone,
  hint,
}: {
  to: string;
  icon: LucideIcon;
  label: string;
  value: ReactNode;
  note?: ReactNode;
  tone?: 'warn' | 'danger' | 'ok';
  hint?: string;
}) {
  return (
    <Link to={to} title={hint} className={`tile stat${tone ? ` ${tone}` : ''}`}>
      <span className="stat-top">
        {label}
        <span className="stat-icon">
          <Icon size={18} />
        </span>
      </span>
      <b>{value}</b>
      {note && <small>{note}</small>}
    </Link>
  );
}

export default function Overview() {
  const { me, can } = useAuth();
  const health = useHealth();
  const recipes = useRecipes({ page_size: 1 });
  const counters = useCounters();
  const canReports = can('reports');
  const changes = useQuery({
    queryKey: ['analytics', 'changes', 'overview'],
    queryFn: () =>
      api<{ prices: PriceChange[] }>(`/analytics/changes/${qs({ date_from: daysAgo(29), date_to: todayIso() })}`),
    enabled: canReports,
    retry: false,
  });

  const margin = useQuery({
    queryKey: ['recipes', 'margin-risk', 'overview'],
    queryFn: () => api<Array<Schema<'MarginRiskRow'>>>('/recipes/margin-risk/?raise_pct=10'),
    enabled: can('view.prices'),
    retry: false,
  });
  const losses = margin.data?.filter((r) => r.level === 'LOSS').length ?? 0;
  const risks = margin.data?.filter((r) => r.level === 'RISK').length ?? 0;

  const c = counters.data;
  const name = me?.first_name || me?.username || '';
  const today = new Date().toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long' });
  const flow = FLOW.map(([path, text]) => ({ m: navItem(path)!, text })).filter(({ m }) => m && can(m.perm));

  return (
    <>
      <div className="hello">
        <div>
          <h1>
            {greeting()}, {name}
          </h1>
          <div className="sub">
            {today[0].toUpperCase() + today.slice(1)} · {me?.role_name}
          </div>
        </div>
      </div>

      <div className="tiles">
        <Stat
          to="/recipes"
          icon={CakeSlice}
          label={t('Рецептури')}
          value={recipes.data?.count ?? '…'}
          note={t('вироби й напівфабрикати')}
        />
        {c?.pending_versions != null && (
          <Stat
            to="/recipes"
            icon={Stamp}
            label={t('На погодженні')}
            value={c.pending_versions}
            note={c.pending_versions ? t('версії чекають на рішення') : t('черга порожня')}
            tone={c.pending_versions ? 'warn' : 'ok'}
          />
        )}
        {can('view.prices') && (
          <Stat
            to="/ingredients?missing=price"
            icon={ShieldAlert}
            label={t('Сировина без ціни')}
            value={c ? c.no_price : '…'}
            note={c?.no_price ? t('собівартість буде неповною') : t('усі ціни є')}
            tone={c ? (c.no_price ? 'danger' : 'ok') : undefined}
          />
        )}
        {can('view.prices') && margin.data && margin.data.length > 0 && (
          <Stat
            to="/costing?view=margin"
            icon={TrendingDown}
            label={t('Збиткові вироби')}
            hint={t('ціна продажу з 1С нижча за повну собівартість')}
            value={losses}
            note={t('ще {{n}} — при подорожчанні сировини на 10 %', { n: risks })}
            tone={losses ? 'danger' : risks ? 'warn' : 'ok'}
          />
        )}
        <Stat
          to="/ingredients?missing=nutrition"
          icon={Wheat}
          label={t('Сировина без харчової цінності')}
          hint={t('ккал, білки, жири, вуглеводи на 100 г')}
          value={c ? c.no_nutrition : '…'}
          note={c?.no_nutrition ? t('етикетку не порахувати') : t('усе заповнено')}
          tone={c ? (c.no_nutrition ? 'warn' : 'ok') : undefined}
        />
      </div>

      <div className="dash">
        <div className="dash-col">
          {canReports && (
            <section className="card">
              <div className="card-head">
                <h2>{t('Зміни цін сировини · 30 днів')}</h2>
                <Link to="/analytics">{t('Динаміка →')}</Link>
              </div>
              {changes.data?.prices.length ? (
                <ul className="mini-list">
                  {changes.data.prices.slice(0, 7).map((r) => (
                    <li key={r.ingredient_id}>
                      <span>
                        {r.ingredient}
                        <br />
                        <small className="muted">
                          {perUnit(r.first_price, r.unit)} → {perUnit(r.last_price, r.unit)}
                        </small>
                      </span>
                      <ChangeBadge pct={r.change_pct} />
                    </li>
                  ))}
                </ul>
              ) : (
                <Empty>
                  {changes.isError ? (
                    <span className="error">
                      {t('Не вдалося завантажити зміни цін: {{msg}}', { msg: changes.error.message })}
                    </span>
                  ) : changes.data ? (
                    t('Ціни за 30 днів не змінювались')
                  ) : (
                    t('Завантаження…')
                  )}
                </Empty>
              )}
            </section>
          )}
          <section className="card">
            <div className="card-head">
              <h2>{t('Робочий процес технолога')}</h2>
            </div>
            <ol className="flow">
              {flow.map(({ m, text }) => (
                <li key={m.path}>
                  <Link to={m.path}>
                    <m.icon size={18} />
                    <span>
                      <b>{t(m.title)}</b>
                      <br />
                      <small>{t(text)}</small>
                    </span>
                  </Link>
                </li>
              ))}
            </ol>
          </section>
        </div>

        <div className="dash-col">
          <section className="card">
            <div className="card-head">
              <h2>{t('Сповіщення')}</h2>
              <Link to="/notifications">{t('Усі →')}</Link>
            </div>
            <ul className="mini-list">
              <li>
                <Link to="/notifications">
                  <Bell size={15} style={{ verticalAlign: -2 }} /> {t('Непрочитані сповіщення')}
                </Link>
                <b className={c?.unread ? 'error' : undefined}>{c?.unread ?? '…'}</b>
              </li>
            </ul>
          </section>
          <section className="card">
            <div className="card-head">
              <h2>{t('Стан системи')}</h2>
            </div>
            <ul className="status-list">
              {Object.entries(health.data ?? {}).map(([k, v]) => (
                <li key={k} title={v === 'ok' ? undefined : v}>
                  <span className={v === 'ok' ? 'dot ok' : 'dot bad'} aria-hidden />
                  <span>{LABELS[k] ? t(LABELS[k]) : k}</span>
                  <Badge kind={v === 'ok' ? 'ok' : 'danger'}>{v === 'ok' ? t('працює') : t('недоступний')}</Badge>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>
    </>
  );
}
