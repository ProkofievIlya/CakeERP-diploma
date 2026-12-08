import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, ApiError, upload } from '../api/client';
import { useLabelsMeta } from '../api/labels';
import type { Schema } from '../api/types';
import { useToast } from '../components/toast';
import { Badge, PageHeader, Tabs } from '../components/ui';
import { t } from '../lib/i18n';
import { AuditForm, BatchForm, LayoutForm, ReferenceForm, TranslateForm } from './labels/Forms';
import { History } from './labels/History';
import { JobView } from './labels/JobView';
import { FileInput } from '../components/FileInput';

type CheckRow = Schema<'LabelCheck'>;
const STATUS = { ok: 'ok', warn: 'warn', error: 'danger' } as const;
const STATUS_TEXT = { ok: 'збігається', warn: 'перевірити', error: 'помилка' } as const;

function CheckTable({ rows, first, name }: { rows: CheckRow[]; first: string; name?: string }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>{first}</th>
            <th>{t('Штрихкод')}</th>
            {name && <th>{name}</th>}
            <th>{t('Рецептура')}</th>
            <th>{t('Результат')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.row}-${r.ean}`}>
              <td>{r.row}</td>
              <td>{r.ean ? <code>{r.ean}</code> : '—'}</td>
              {name && <td>{r.name}</td>}
              <td>{r.recipe ? <Link to={`/recipes/${r.recipe}`}>{r.recipe_name}</Link> : '—'}</td>
              <td>
                <Badge kind={STATUS[r.status]}>{t(STATUS_TEXT[r.status])}</Badge>
                {r.findings.length > 0 && (
                  <ul className="small">
                    {r.findings.map((f) => (
                      <li key={f}>{f}</li>
                    ))}
                  </ul>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Check by the data of 1C, without a file: barcode, mass and shelf life of the products in production. */
function OnecCheck() {
  const toast = useToast();
  const [onlyProblems, setOnlyProblems] = useState(true);
  const check = useMutation({
    mutationFn: () => api<CheckRow[]>('/recipes/label-check-1c/'),
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  const rows = check.data;
  const errors = rows?.filter((r) => r.status === 'error').length ?? 0;
  const warns = rows?.filter((r) => r.status === 'warn').length ?? 0;
  const shown = rows?.filter((r) => !onlyProblems || r.status !== 'ok') ?? [];
  return (
    <div className="card">
      <h2>{t('Перевірка за даними 1С')}</h2>
      <p className="muted small">
        {t(
          'Без файлу: штрихкод, вага й термін придатності виробів, які випускали останні 3 місяці, — з довідника ТМЦ 1С. Порожні поля виправляють менеджери в 1С, наступний обмін їх підтягне.',
        )}
      </p>
      <div className="inline-form">
        <button type="button" disabled={check.isPending} onClick={() => check.mutate()}>
          {t('Перевірити за даними 1С')}
        </button>
        {rows && (
          <label>
            <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} />{' '}
            {t('Лише з зауваженнями')}
          </label>
        )}
      </div>
      {rows && (
        <>
          <p>{t('Виробів: {{n}}, помилок: {{e}}, перевірити: {{w}}', { n: rows.length, e: errors, w: warns })}</p>
          <CheckTable rows={shown} first="№" />
        </>
      )}
    </div>
  );
}

function FileCheck() {
  const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const check = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append('file', file as File);
      return upload<CheckRow[]>('/recipes/label-check/', form);
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  const rows = check.data;
  const errors = rows?.filter((r) => r.status === 'error').length ?? 0;
  return (
    <div className="card">
      <h2>{t('Перевірка за файлом штрихкодів')}</h2>
      <p className="muted small">
        {t(
          'Файл xlsx або csv: штрихкод, назва, маса, склад — у будь-якому порядку колонок. Програма звірить кожен рядок з рецептурою: контрольну цифру, назву, масу, склад, порядок і алергени.',
        )}
      </p>
      <div className="inline-form">
        <FileInput label={t('Файл зі штрихкодами')} accept=".xlsx,.csv" onFiles={(f) => setFile(f[0] ?? null)} />
        <button type="button" disabled={!file || check.isPending} onClick={() => check.mutate()}>
          {t('Перевірити')}
        </button>
      </div>
      {rows && (
        <>
          <p>{t('Рядків: {{n}}, з помилками: {{e}}', { n: rows.length, e: errors })}</p>
          <CheckTable rows={rows} first={t('Рядок')} name={t('Назва у файлі')} />
        </>
      )}
    </div>
  );
}

type Tab = 'audit' | 'batch' | 'layout' | 'reference' | 'translate' | 'barcodes' | 'history';
const TABS: Tab[] = ['audit', 'batch', 'layout', 'reference', 'translate', 'barcodes', 'history'];
/** Tabs that work without the label service. */
const LOCAL: Tab[] = ['barcodes'];

export default function Labels() {
  const [params, setParams] = useSearchParams();
  const tab = (TABS as string[]).includes(params.get('tab') ?? '') ? (params.get('tab') as Tab) : 'audit';
  const jobId = Number(params.get('job')) || null;
  const meta = useLabelsMeta();
  const go = (next: Tab, job: number | null = null) => {
    const p = new URLSearchParams();
    if (next !== 'audit') p.set('tab', next);
    if (job) p.set('job', String(job));
    setParams(p);
  };
  const open = (id: number) => go(tab === 'barcodes' ? 'history' : tab, id);
  const canAudit = meta.data?.can_audit ?? false;
  const forms: Partial<Record<Tab, typeof AuditForm>> = {
    audit: AuditForm,
    batch: BatchForm,
    layout: LayoutForm,
    reference: ReferenceForm,
    translate: TranslateForm,
  };
  const Form = forms[tab];
  return (
    <>
      <PageHeader
        title={t('Етикетки')}
        sub={t(
          'Перевірка макетів: звірка з еталоном (OCR), макет у макет, перевірка еталона, переклад; перевірка штрихкодів за даними 1С або файлом. Текст етикетки виробу — у картці рецептури, вкладка «Етикетка».',
        )}
      />
      <Tabs<Tab>
        value={tab}
        onChange={(v) => go(v)}
        tabs={[
          ['audit', t('Перевірка макета')],
          ['batch', t('Пакет')],
          ['layout', t('Макет у макет')],
          ['reference', t('Перевірка еталона')],
          ['translate', t('Переклад')],
          ['barcodes', t('Штрихкоди')],
          ['history', t('Історія')],
        ]}
      />
      {tab === 'barcodes' && (
        <>
          <OnecCheck />
          <FileCheck />
        </>
      )}
      {!LOCAL.includes(tab) && meta.error && (
        <div className="box danger">
          {t('Сервіс перевірки макетів зараз недоступний: {{e}}', { e: meta.error.message })}
        </div>
      )}
      {!LOCAL.includes(tab) && meta.data && meta.data.problems.length > 0 && (
        <div className="box warn">
          <ul>
            {meta.data.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      )}
      {/* an open result takes the screen; the form comes back with «Нова перевірка» */}
      {Form &&
        !jobId &&
        (canAudit || !meta.data ? (
          <Form meta={meta.data} onStarted={(id) => go(tab, id)} />
        ) : (
          <div className="box info">
            {t('Перевіряти макети можуть технологи. Історію перевірок видно у вкладці «Історія».')}
          </div>
        ))}
      {tab === 'history' && !jobId && <History onOpen={open} />}
      {jobId && !LOCAL.includes(tab) && (
        <JobView
          id={jobId}
          canAudit={canAudit}
          onOpen={open}
          onClose={() => go(tab)}
          closeTitle={tab === 'history' ? t('До історії') : t('Нова перевірка')}
        />
      )}
    </>
  );
}
