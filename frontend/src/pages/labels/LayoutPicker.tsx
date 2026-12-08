import { useEffect, useMemo, useState } from 'react';
import { DropArea, FileCard } from '../../components/FileDrop';
import type { Meta } from '../../api/labels';
import { t } from '../../lib/i18n';
import { formatSize, needsRaster } from './helpers';
import { type LayoutFile, type LayoutPair, isLayout, layoutFile, pairLayouts } from './layoutPairs';

/** Pairs to check and what is wrong with the rest of the chosen files. */
export interface PickedPairs {
  pairs: LayoutPair[];
  notes: string[];
}

const pairKey = (p: LayoutPair) => [p.before.id, p.after.id].sort().join('|');

/**
 * One place for the layouts of «Макет у макет»: drop files or a whole folder, or choose them. The program
 * itself tells the original from the new layout (words in the name, otherwise the older one) and shows the
 * pair as two cards with the first page; ⇄ swaps them. The drop zone and the cards are the shared ones
 * (components/FileDrop). More than two files are paired by article number.
 */
export function LayoutPicker({ meta, onChange }: { meta: Meta | undefined; onChange: (picked: PickedPairs) => void }) {
  const [items, setItems] = useState<LayoutFile[]>([]);
  const [skipped, setSkipped] = useState(0);
  const [swapped, setSwapped] = useState<Set<string>>(new Set());

  const picked = useMemo<PickedPairs>(() => {
    const { pairs, notes } = pairLayouts(items);
    const shown = pairs.map((p) =>
      swapped.has(pairKey(p)) ? { before: p.after, after: p.before, why: 'manual' as const } : p,
    );
    const extra = skipped ? [t('Пропущено файлів, що не є макетами: {{n}}.', { n: skipped })] : [];
    return { pairs: shown, notes: [...notes, ...extra] };
  }, [items, swapped, skipped]);

  useEffect(() => onChange(picked), [picked, onChange]);

  const add = async (files: File[]) => {
    const layouts = files.filter((f) => isLayout(f.name));
    setSkipped((n) => n + files.length - layouts.length);
    const ready = await Promise.all(layouts.map(layoutFile));
    setItems((old) => [...old, ...ready]);
  };
  const clear = () => {
    setItems([]);
    setSkipped(0);
    setSwapped(new Set());
  };
  const swap = (p: LayoutPair) =>
    setSwapped((old) => {
      const next = new Set(old);
      const key = pairKey(p);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  return (
    <div className="layout-picker">
      <DropArea
        label={t('Вибрати макети')}
        title={t('Перетягніть сюди обидва макети або папку з ними')}
        hint={t(
          'Програма сама визначить, де оригінал, а де новий, — за назвою або датою. Перевірте й за потреби поміняйте ⇄.',
        )}
        onFiles={(files) => void add(files)}
      >
        {items.length > 0 && (
          <button type="button" className="ghost" onClick={clear}>
            {t('Очистити')}
          </button>
        )}
      </DropArea>

      {items.length === 1 && <p className="muted small">{t('Додайте другий макет.')}</p>}

      {picked.pairs.length === 1 && (
        <div className="layout-pair">
          <LayoutCard role={t('Оригінал (затверджений)')} item={picked.pairs[0].before} meta={meta} />
          <div className="layout-pair-swap">
            <button
              type="button"
              className="secondary"
              title={t('Поміняти місцями оригінал і новий')}
              aria-label={t('Поміняти місцями оригінал і новий')}
              onClick={() => swap(picked.pairs[0])}
            >
              ⇄
            </button>
            <span className="muted small">{whyText(picked.pairs[0])}</span>
          </div>
          <LayoutCard role={t('Новий макет')} item={picked.pairs[0].after} meta={meta} />
        </div>
      )}

      {picked.pairs.some((p) => needsRaster(p.before.file, meta) || needsRaster(p.after.file, meta)) && (
        <p className="muted small">
          {t(
            'Великий PDF браузер перетворить на зображення. Тоді й другий файл пари він перетворить так само, щоб порівнювати однакові зображення, а не зображення з PDF.',
          )}
        </p>
      )}

      {picked.pairs.length > 1 && (
        <div className="layout-pairs">
          <div className="layout-pairs-head muted small">
            <span>{t('Оригінал')}</span>
            <span />
            <span>{t('Новий')}</span>
          </div>
          {picked.pairs.map((p) => (
            <div key={pairKey(p)} className="layout-pairs-row">
              <span title={p.before.file.name}>{p.before.file.name}</span>
              <button
                type="button"
                className="secondary small"
                title={t('Поміняти місцями оригінал і новий')}
                aria-label={t('Поміняти місцями: {{name}}', { name: p.before.file.name })}
                onClick={() => swap(p)}
              >
                ⇄
              </button>
              <span title={p.after.file.name}>{p.after.file.name}</span>
            </div>
          ))}
        </div>
      )}

      {picked.notes.length > 0 && (
        <ul className="muted small layout-notes">
          {picked.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function whyText(pair: LayoutPair) {
  if (pair.why === 'manual') return t('поміняно вручну');
  if (pair.why === 'name') return t('визначено за назвою файлу');
  return t('старіший — оригінал');
}

/** A file of the pair: the first page, the name, the size and the date the order was decided by. */
function LayoutCard({ role, item, meta }: { role: string; item: LayoutFile; meta: Meta | undefined }) {
  const date = new Date(item.created).toLocaleString();
  return (
    <FileCard role={role} file={item.file}>
      <div className="muted small">
        {formatSize(item.file.size)} ·{' '}
        {item.pdfDate ? t('створено {{date}}', { date }) : t('файл від {{date}}', { date })}
      </div>
      {needsRaster(item.file, meta) && (
        <div className="muted small">{t('Великий PDF: браузер перетворить його на зображення перед надсиланням.')}</div>
      )}
    </FileCard>
  );
}
