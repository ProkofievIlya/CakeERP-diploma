import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api, ApiError, download, qs, upload } from '../api/client';
import type { Schema } from '../api/types';
import { Can } from '../auth/RequirePerm';
import { useToast } from '../components/toast';
import { t } from '../lib/i18n';
import { FileInput } from '../components/FileInput';

type Result = Schema<'NutritionImport'>;
type Stats = Schema<'NutritionStats'>;
type Solids = Schema<'SolidsImport'>;
const FIELD: Record<string, string> = { dry_matter_pct: 'СР', fat: 'жир', sugar_pct: 'цукор' };

/** Dry matter, fat and sugar from the calculation sheets of the technologist's workbook. */
function SolidsFromWorkbook() {
  const toast = useToast();
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<Solids | null>(null);
  const send = useMutation({
    mutationFn: (dry: boolean) => {
      const form = new FormData();
      form.append('file', file as File);
      return upload<Solids>(`/ingredients/solids-from-workbook/${qs({ dry_run: dry ? 1 : undefined })}`, form);
    },
    onSuccess: (r) => {
      setResult(r);
      if (!r.dry_run) qc.invalidateQueries({ queryKey: ['ingredients'] });
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  return (
    <>
      <h3>{t('СР, жир і цукор з файлу технолога')}</h3>
      <p className="muted small">
        {t(
          'Програма знайде в розрахункових листах файлу («Расчет сахара, жира», «Расчет влаги», техкарти) сухі речовини, жир і цукор сировини й заповнить лише порожні поля. Назви з файлу зіставляються з назвами 1С через синоніми.',
        )}
      </p>
      <div className="inline-form">
        <FileInput label={t('Файл технолога')} accept=".xlsx" onFiles={(f) => setFile(f[0] ?? null)} />
        <button
          type="button"
          className="secondary"
          disabled={!file || send.isPending}
          onClick={() => send.mutate(true)}
        >
          {t('Показати, що заповниться')}
        </button>
        <button type="button" disabled={!file || send.isPending} onClick={() => send.mutate(false)}>
          {t('Заповнити')}
        </button>
      </div>
      {result && (
        <>
          <p>
            {result.dry_run ? t('Перевірка, нічого не збережено.') + ' ' : ''}
            {t('Назв у файлі: {{names}}, знайдено в 1С: {{matched}}, карток заповнено: {{updated}}.', {
              names: result.names,
              matched: result.matched,
              updated: result.updated,
            })}
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t('У файлі')}</th>
                  <th>{t('Сировина з 1С')}</th>
                  <th>{t('СР, %')}</th>
                  <th>{t('Жир, %')}</th>
                  <th>{t('Цукор, %')}</th>
                  <th>{t('Що заповнено')}</th>
                </tr>
              </thead>
              <tbody>
                {result.rows.map((r) => (
                  <tr key={r.name}>
                    <td>{r.name}</td>
                    <td>{r.target || '—'}</td>
                    <td>{r.dry ?? ''}</td>
                    <td>{r.fat ?? ''}</td>
                    <td>{r.sugar ?? ''}</td>
                    <td className="small">
                      {r.filled.map((f) => t(FIELD[f] ?? f)).join(', ')}
                      {r.note && <div className="muted">{r.note}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}

/** Bulk filling of nutrition, dry matter, composition and allergens of raw materials through an xlsx template. */
export function NutritionBulk() {
  const toast = useToast();
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const fail = (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error');
  const send = useMutation({
    mutationFn: (dry: boolean) => {
      const form = new FormData();
      form.append('file', file as File);
      return upload<Result>(`/ingredients/nutrition-import/${qs({ dry_run: dry ? 1 : undefined })}`, form);
    },
    onSuccess: (r) => {
      setResult(r);
      if (!r.dry_run) qc.invalidateQueries({ queryKey: ['ingredients'] });
    },
    onError: fail,
  });
  const stats = useQuery({
    queryKey: ['ingredients', 'nutrition-stats'],
    queryFn: () => api<Stats>('/ingredients/nutrition-stats/'),
  });
  const template = (missing: boolean, used = false) =>
    download(
      `/ingredients/nutrition-template/${qs({
        missing: missing ? 1 : undefined,
        used: used ? 1 : undefined,
        suggest: used ? 1 : undefined,
      })}`,
      'kbzhv.xlsx',
    ).catch(fail);
  const st = stats.data;
  return (
    <div className="card">
      <h2>{t('Харчова цінність і сухі речовини через Excel')}</h2>
      <p className="muted small">
        {t(
          'Вивантажте шаблон, заповніть білки, жири, вуглеводи, клітковину, сухі речовини, цукор, склад і алергени та завантажте файл назад. Порожня клітинка значення не змінює.',
        )}
      </p>
      {st && (
        <p>
          {t(
            'У рецептурах — {{used}} позицій сировини з {{total}}. Без харчової цінності: {{kbzhv}}, без сухих речовин: {{dry}}, без насичених жирів чи солі: {{decl}}. Для {{typical}} з них є типові значення в довіднику програми. Ще {{unused}} позицій без харчової цінності не входять у жодну рецептуру (канцтовари, запчастини тощо) — їх можна не заповнювати.',
            {
              used: st.used,
              total: st.raw_total,
              kbzhv: st.used_missing_kbzhv,
              dry: st.used_missing_dry,
              decl: st.used_missing_declaration,
              typical: st.used_missing_with_typical,
              unused: st.unused_missing,
            },
          )}
        </p>
      )}
      <div className="inline-form">
        <button type="button" onClick={() => template(true, true)}>
          {t('Шаблон: сировина з рецептур + типові значення')}
        </button>
        <button type="button" className="secondary" onClick={() => template(true)}>
          {t('Шаблон: лише незаповнена сировина')}
        </button>
        <button type="button" className="secondary" onClick={() => template(false)}>
          {t('Шаблон: уся сировина')}
        </button>
      </div>
      <Can perm="ingredient.edit">
        <div className="inline-form">
          <FileInput label={t('Заповнений шаблон')} accept=".xlsx" onFiles={(f) => setFile(f[0] ?? null)} />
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
      </Can>
      <p className="muted small">
        {t(
          'Шаблон «сировина з рецептур» містить лише те, що справді є в рецептурах, спершу найуживаніше. Жовті клітинки — типові значення: звірте їх зі специфікацією постачальника перед завантаженням.',
        )}
      </p>
      {result && (
        <div>
          <p>
            {result.dry_run ? t('Перевірка, нічого не збережено.') + ' ' : ''}
            {t('Рядків: {{rows}}, змінено: {{updated}}, без змін: {{unchanged}}, з помилками: {{bad}}.', {
              rows: result.rows,
              updated: result.updated,
              unchanged: result.unchanged,
              bad: result.issues.length,
            })}
          </p>
          {result.issues.length > 0 && (
            <ul className="error small">
              {result.issues.map((x) => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      <Can perm="ingredient.edit">
        <SolidsFromWorkbook />
      </Can>
    </div>
  );
}
