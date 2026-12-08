import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, upload } from '../api/client';
import type { Schema } from '../api/types';
import { useToast } from '../components/toast';
import { Badge, Empty } from '../components/ui';
import { num } from '../lib/format';
import { t } from '../lib/i18n';
import { FileInput } from '../components/FileInput';

type Compare = Schema<'WorkbookCompare'>;
type Diff = Schema<'WorkbookDiff'>;
type DiffLine = Schema<'WorkbookDiffLine'>;

const CHANGE: Record<DiffLine['change'], [string, 'ok' | 'warn' | 'danger']> = {
  added: ['додано', 'ok'],
  removed: ['прибрано', 'danger'],
  changed: ['інша норма', 'warn'],
};

function qty(v: string | null | undefined, unit: string): string {
  if (v == null) return '—';
  return unit === 'pcs' ? `${num(v, 3)} ${t('шт')}` : `${num(v, 1)} ${t('г')}`;
}

function DiffRow({ d }: { d: Diff }) {
  const [open, setOpen] = useState(d.status === 'changed');
  return (
    <>
      <tr>
        <td>
          {d.recipe_id ? <Link to={`/recipes/${d.recipe_id}`}>{d.name}</Link> : d.name}
          <div className="muted small">
            {d.sheet}, {t('рядок')} {d.row}
            {d.from_1c && ` · ${t('рецептура з 1С')}`}
          </div>
        </td>
        <td>
          {d.status === 'new' ? <Badge kind="info">{t('нова')}</Badge> : <Badge kind="warn">{t('змінено')}</Badge>}
          {d.version && (
            <div className="muted small">
              {t('проти')} {d.version}
            </div>
          )}
        </td>
        <td className="r">
          {d.yield_before !== d.yield_after && d.yield_before != null && <s className="muted">{num(d.yield_before)}</s>}{' '}
          {num(d.yield_after)} {t('г')}
        </td>
        <td className="r">
          <button type="button" className="link" onClick={() => setOpen(!open)}>
            {open ? t('Сховати') : t('Рядки')} ({d.lines.length})
          </button>
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={4}>
            <table className="sub">
              <tbody>
                {d.lines.map((ln, i) => (
                  <tr key={i}>
                    <td>
                      <Badge kind={CHANGE[ln.change][1]}>{t(CHANGE[ln.change][0])}</Badge>
                    </td>
                    <td>{ln.name}</td>
                    <td className="r muted">{qty(ln.before, ln.unit)}</td>
                    <td className="r">{qty(ln.after, ln.unit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </td>
        </tr>
      )}
    </>
  );
}

/** «Що змінилося у файлі»: калькуляції файлу технолога проти чинних версій рецептур. Нічого не зберігає. */
export function WorkbookCompare() {
  const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const send = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append('file', file as File);
      return upload<Compare>('/integration/1c/workbook/compare/', form);
    },
    onError: (e: unknown) => toast(e instanceof ApiError ? e.message : String(e), 'error'),
  });
  const res = send.data;
  return (
    <div className="card">
      <h2>{t('Що змінилося у файлі')}</h2>
      <p className="muted small">
        {t(
          'Порівнює калькуляції файлу (xlsx, xls) з чинними версіями рецептур у програмі, зокрема з рецептурами з 1С: нові позиції, прибрані й інші норми, інший вихід. Нічого не зберігає; щоб зміни стали чернетками, завантажте файл.',
        )}
      </p>
      <div className="form">
        <div className="field">
          <span>{t('Файл для порівняння')}</span>
          <FileInput label={t('Файл для порівняння')} accept=".xlsx,.xls" onFiles={(f) => setFile(f[0] ?? null)} />
        </div>
        <div className="inline-form">
          <button type="button" className="secondary" disabled={!file || send.isPending} onClick={() => send.mutate()}>
            {t('Порівняти')}
          </button>
        </div>
      </div>
      {res && (
        <>
          <p>
            {t('Калькуляцій у файлі')}: <b>{res.blocks}</b> · {t('без змін')}: <b>{res.same}</b> · {t('змінено')}:{' '}
            <b>{res.changed}</b> · {t('нових')}: <b>{res.new}</b>
          </p>
          {res.recipes.length === 0 ? (
            <Empty>{t('Файл збігається з програмою')}</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t('Рецептура')}</th>
                    <th>{t('Що')}</th>
                    <th className="r">{t('Вихід')}</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {res.recipes.map((d, i) => (
                    <DiffRow key={i} d={d} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {res.warnings.length > 0 && (
            <details>
              <summary>
                {t('Зауваження до файлу')} ({res.warnings.length})
              </summary>
              <ul className="small">
                {res.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}
