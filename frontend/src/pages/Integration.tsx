import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type ReactNode, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, ApiError, post, qs, upload } from '../api/client';
import type { Page } from '../api/types';
import { useAuth } from '../auth/useAuth';
import { useToast } from '../components/toast';
import { Badge, Empty, PageHeader } from '../components/ui';
import { locale, t } from '../lib/i18n';
import type { ExchangeEvent } from '../lib/live';
import { useLiveConnected, useLiveEvent } from '../lib/useLive';
import { PriceUnitReview } from './PriceUnitReview';
import { WorkbookCompare } from './WorkbookCompare';
import { FileInput } from '../components/FileInput';
import { DownloadMenu } from '../components/DownloadMenu';

interface Status {
  http_configured: boolean;
  push_configured: boolean;
  last_push: ExchangeLog | null;
  unmatched: number;
  format: string;
}

export interface ExchangeLog {
  id: number;
  started_at: string;
  direction: 'IMPORT';
  direction_title: string;
  source_title: string;
  status: 'OK' | 'PARTIAL' | 'DRY_RUN' | 'ERROR';
  status_title: string;
  user_name: string | null;
  filename: string;
  stats: Record<string, Record<string, number> | number>;
  errors: string[];
}

const SECTIONS: Record<string, string> = {
  items: 'Сировина і пакування',
  products: 'Вироби',
  prices: 'Ціни закупівлі',
  receipts: 'Прибуткові накладні',
  norms: 'Нормативи 1С',
  recipes: 'Рецептури',
  ingredients: 'Складові',
  semis: 'Напівфабрикати з 1С',
  output: 'Випуск за місяць',
};
const COUNTS: Record<string, string> = {
  created: 'створено',
  updated: 'оновлено',
  linked: 'зіставлено',
  unchanged: 'без змін',
  no_recipe: 'немає рецептури в програмі',
  skipped: 'пропущено (інший тип ціни)',
  recipes_created: 'створено рецептур',
  drafts: 'нових чернеток',
  stubs: 'НФ без рецептури у файлі',
  blocks: 'блоків у файлі',
  found: 'уже були',
  errors: 'помилок',
  unit_check: 'цін на перевірку одиниці',
  renamed: 'перейменовано',
  semis: 'напівфабрикатів',
  lines: 'рядків складу',
  items_hidden: 'приховано зі списку сировини',
  shelf_life: 'з терміном придатності',
  discontinued: 'знято з виробництва',
};
const STATUS_KIND = { OK: 'ok', PARTIAL: 'warn', DRY_RUN: 'info', ERROR: 'danger' } as const;

export function ExchangeResult({ entry }: { entry: ExchangeLog }) {
  const sections = Object.entries(entry.stats).filter(
    (e): e is [string, Record<string, number>] => typeof e[1] === 'object',
  );
  return (
    <div className="card" aria-live="polite">
      <h2>
        {entry.direction_title}: <Badge kind={STATUS_KIND[entry.status]}>{entry.status_title}</Badge>
      </h2>
      {entry.status === 'DRY_RUN' && (
        <p className="muted">
          {t('Перевірка: нічого не збережено. Так зміняться дані під час справжнього завантаження.')}
        </p>
      )}
      <div className="stats">
        {sections.map(([k, counts]) => (
          <dl key={k}>
            <dt>{SECTIONS[k] ? t(SECTIONS[k]) : k}</dt>
            {Object.entries(counts).map(([c, n]) => (
              <dd key={c}>
                <span>{COUNTS[c] ? t(COUNTS[c]) : c}</span>
                <b>{n}</b>
              </dd>
            ))}
          </dl>
        ))}
      </div>
      {entry.errors.length > 0 && (
        <div className="box warn">
          <b>{t('Зауваження ({{n}}):', { n: entry.errors.length })}</b>
          <ul>
            {entry.errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/** A running exchange, live from the WebSocket: the stage and how many rows of it are done. */
export function ExchangeProgress({ event }: { event: ExchangeEvent }) {
  const finished = event.stage === 'done';
  const pct = finished ? 100 : event.total ? Math.round(((event.done ?? 0) / event.total) * 100) : 0;
  const stage = SECTIONS[event.stage] ? t(SECTIONS[event.stage]) : event.stage;
  return (
    <div className="card live-progress" aria-live="polite">
      <h2>
        {finished ? t('Обмін завершено') : event.dry_run ? t('Триває перевірка обміну з 1С') : t('Триває обмін з 1С')}
      </h2>
      <div
        className="progress"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-label={t('Хід обміну')}
      >
        <span style={{ width: `${pct}%` }} />
      </div>
      <p className="muted small">
        {finished
          ? t('Журнал оновлено.')
          : t('{{stage}}: {{done}} з {{total}}', { stage, done: event.done ?? 0, total: event.total ?? 0 })}
      </p>
    </div>
  );
}

/** Live exchange events: progress for any exchange (also one that 1C started itself), then a fresh log. */
function useLiveExchange(): ExchangeEvent | null {
  const qc = useQueryClient();
  const toast = useToast();
  const [current, setCurrent] = useState<ExchangeEvent | null>(null);
  useLiveEvent((e) => {
    if (e.type !== 'exchange') return;
    setCurrent(e);
    if (e.stage !== 'done') return;
    void qc.invalidateQueries({ queryKey: ['1c'] });
    if (e.source === 'PUSH' && !e.dry_run) toast(t('Надійшов пакет з 1С'), 'info');
    setTimeout(() => setCurrent((c) => (c?.run === e.run ? null : c)), 4000);
  });
  return current;
}

/** File upload with «check» (dry run) and «import» buttons. */
function UploadCard({
  title,
  hint,
  accept,
  url,
  label,
  onDone,
  children,
}: {
  title: string;
  hint: ReactNode;
  accept: string;
  url: string;
  label: string;
  onDone: (e: ExchangeLog) => void;
  children?: ReactNode;
}) {
  const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const send = useMutation({
    mutationFn: (dry: boolean) => {
      const form = new FormData();
      form.append('file', file as File);
      return upload<ExchangeLog>(`${url}${qs({ dry_run: dry ? 1 : undefined })}`, form);
    },
    onSuccess: onDone,
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  return (
    <div className="card">
      <h2>{title}</h2>
      <p className="muted small">{hint}</p>
      <div className="form">
        <div className="field">
          <span>{label}</span>
          <FileInput label={label} accept={accept} onFiles={(f) => setFile(f[0] ?? null)} />
        </div>
        <div className="inline-form">
          <button
            type="button"
            className="secondary"
            disabled={!file || send.isPending}
            onClick={() => send.mutate(true)}
          >
            {t('Перевірити')}
          </button>
          <button type="button" disabled={!file || send.isPending} onClick={() => send.mutate(false)}>
            {t('Завантажити')}
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export default function Integration() {
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useAuth();
  const [result, setResult] = useState<ExchangeLog | null>(null);
  const progress = useLiveExchange();
  const connected = useLiveConnected();
  const status = useQuery({ queryKey: ['1c', 'status'], queryFn: () => api<Status>('/integration/1c/status/') });
  const log = useQuery({
    queryKey: ['1c', 'log'],
    queryFn: () => api<Page<ExchangeLog>>('/integration/1c/log/'),
  });
  const done = (entry: ExchangeLog) => {
    setResult(entry);
    qc.invalidateQueries({ queryKey: ['1c'] });
    toast(entry.status === 'DRY_RUN' ? t('Перевірку завершено') : t('Завантаження завершено'));
  };
  const pull = useMutation({
    mutationFn: (dry: boolean) => post<ExchangeLog>(`/integration/1c/pull/${qs({ dry_run: dry ? 1 : undefined })}`),
    onSuccess: done,
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  const st = status.data;
  return (
    <>
      <PageHeader
        title={t('Обмін з 1С')}
        sub={t(
          'Програма працює поверх 1С: з 1С приходять сировина, пакування, вироби, ціни й нормативи. У 1С нічого не пишеться.',
        )}
        actions={
          connected ? (
            <span title={t('Хід обміну й нові пакети з 1С з’являються без оновлення сторінки')}>
              <Badge kind="ok">{t('наживо')}</Badge>
            </span>
          ) : undefined
        }
      />
      {progress && <ExchangeProgress event={progress} />}
      <div className="grid2">
        <div className="card">
          <h2>{t('Надсилання з 1С')}</h2>
          <p className="muted small">
            {t(
              'Обробка 1С сама надсилає пакет у програму (HTTPS, токен). Якщо зв’язку немає, пакет чекає в черзі 1С і надсилається пізніше; файл з черги можна завантажити тут вручну.',
            )}
          </p>
          <dl className="kv">
            <dt>{t('Прийом пакетів')}</dt>
            <dd>
              {st?.push_configured ? (
                <Badge kind="ok">{t('увімкнено')}</Badge>
              ) : (
                <Badge kind="warn">{t('вимкнено: не задано ONEC_PUSH_TOKEN')}</Badge>
              )}
            </dd>
            <dt>{t('Останній пакет')}</dt>
            <dd>
              {st?.last_push ? (
                <>
                  {new Date(st.last_push.started_at).toLocaleString(locale())}{' '}
                  <Badge kind={STATUS_KIND[st.last_push.status]}>{st.last_push.status_title}</Badge>
                </>
              ) : (
                <span className="muted">{t('ще не надходили')}</span>
              )}
            </dd>
            <dt>{t('Без зіставлення з 1С')}</dt>
            <dd>
              {st && st.unmatched > 0 ? (
                <Link to="/integration/matching">{t('складових: {{n}} — зіставити', { n: st.unmatched })}</Link>
              ) : (
                <span className="muted">{t('усе зіставлено')}</span>
              )}
            </dd>
          </dl>
        </div>
        <UploadCard
          title={t('Файл з 1С')}
          label={t('Файл вивантаження')}
          accept=".json,application/json"
          url="/integration/1c/import/"
          onDone={done}
          hint={
            <>
              {t('Файл JSON формату')} <code>{st?.format ?? 'cakeerp-1c/1'}</code> (docs/1C.md).{' '}
              {t('Спершу перевірте: перевірка нічого не зберігає.')}
            </>
          }
        >
          {st?.http_configured && (
            <div className="inline-form">
              <span className="muted">{t('HTTP-сервіс 1С підключено:')}</span>
              <button type="button" className="secondary" disabled={pull.isPending} onClick={() => pull.mutate(true)}>
                {t('Перевірити з 1С')}
              </button>
              <button type="button" disabled={pull.isPending} onClick={() => pull.mutate(false)}>
                {t('Завантажити з 1С')}
              </button>
            </div>
          )}
        </UploadCard>
        {can('import') && (
          <UploadCard
            title={t('Файл технолога (xlsx, xls)')}
            label={t('Файл xlsx або xls')}
            accept=".xlsx,.xls"
            url="/integration/1c/workbook/"
            onDone={done}
            hint={t(
              'Робочий файл або калькуляції «на підпис»: калькуляції стають рецептурами-чернетками, назви складових — сировиною для зіставлення з 1С. Ціни з файлу не беруться (їх дає 1С), але розбіжності цін у файлі видно в зауваженнях. Повторне завантаження нічого не дублює.',
            )}
          />
        )}
      </div>
      {result && <ExchangeResult entry={result} />}
      {can('import') && <WorkbookCompare />}
      {can('price.edit') && <PriceUnitReview />}
      <header className="row-between">
        <h2>{t('Журнал обміну')}</h2>
        <DownloadMenu path="/integration/1c/log/" name="zhurnal-obminu" disabled={!log.data?.count} />
      </header>
      {log.data?.count === 0 ? (
        <Empty>{t('Обмінів ще не було')}</Empty>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t('Коли')}</th>
                <th>{t('Що')}</th>
                <th>{t('Джерело')}</th>
                <th>{t('Хто')}</th>
                <th>{t('Результат')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {log.data?.results.map((e) => (
                <tr key={e.id}>
                  <td>{new Date(e.started_at).toLocaleString(locale())}</td>
                  <td>{e.direction_title}</td>
                  <td>
                    {e.source_title}
                    {e.filename && <div className="muted small">{e.filename}</div>}
                  </td>
                  <td>{e.user_name ?? <span className="muted">{t('розклад')}</span>}</td>
                  <td>
                    <Badge kind={STATUS_KIND[e.status]}>{e.status_title}</Badge>
                    {e.errors.length > 0 && (
                      <span className="muted"> · {t('зауважень: {{n}}', { n: e.errors.length })}</span>
                    )}
                  </td>
                  <td className="actions">
                    <button type="button" className="link" onClick={() => setResult(e)}>
                      {t('докладно')}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
