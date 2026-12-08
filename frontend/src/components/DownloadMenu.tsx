import { ChevronDown, Download, FileSpreadsheet, FileText } from 'lucide-react';
import { useState } from 'react';
import { download, qs } from '../api/client';
import { t } from '../lib/i18n';
import { useToast } from './toast';
import { useDismiss } from './useDismiss';

export type FileFormat = 'pdf' | 'xlsx';
type Params = Record<string, string | number | undefined | null>;

/**
 * «Завантажити ▾» with PDF and Excel: the same list or report the page shows, as a file.
 *
 * Lists and reports of the API take `?format=pdf|xlsx` (apps/core/export.py): the whole filtered selection, not
 * one page. Documents with their own address (tech card, costing card…) pass `doc` and get the format through
 * `?file=`. `inline` shows «label: PDF · Excel» links instead of a popover (table rows, where a popover is clipped).
 */
export function DownloadMenu({
  path,
  params = {},
  name,
  doc,
  disabled,
  label = t('Завантажити'),
  formats = ['pdf', 'xlsx'],
  inline,
}: {
  /** API list or report, e.g. `/ingredients/` */
  path?: string;
  /** the page's filters; `page` and `page_size` are dropped (the file holds everything) */
  params?: Params;
  /** fallback file name without extension */
  name: string;
  /** a document's own address: the format goes as `file=` */
  doc?: string;
  disabled?: boolean;
  label?: string;
  formats?: FileFormat[];
  inline?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));
  const toast = useToast();

  const href = (format: FileFormat) => {
    if (doc) return `${doc}${doc.includes('?') ? '&' : '?'}file=${format}`;
    // the file holds the whole selection: paging parameters are not sent
    return `${path ?? ''}${qs({ ...params, page: undefined, page_size: undefined, format })}`;
  };

  const get = async (format: FileFormat) => {
    setOpen(false);
    setBusy(true);
    try {
      await download(href(format), `${name}.${format}`);
    } catch (e) {
      toast((e as Error).message || t('Не вдалося завантажити файл'), 'error');
    } finally {
      setBusy(false);
    }
  };

  if (inline)
    return (
      <span className="download-inline">
        {label}:{' '}
        {formats.map((f, i) => (
          <span key={f}>
            {i > 0 && ' · '}
            <button type="button" className="link" disabled={disabled || busy} onClick={() => void get(f)}>
              {f === 'pdf' ? 'PDF' : 'Excel'}
            </button>
          </span>
        ))}
      </span>
    );

  return (
    <div className="menu-wrap download-menu" ref={ref}>
      <button
        type="button"
        className="secondary"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled || busy}
        onClick={() => setOpen((v) => !v)}
      >
        <Download size={16} /> {busy ? t('Готуємо файл…') : label} <ChevronDown size={14} />
      </button>
      {open && (
        <div className="menu-pop" role="menu">
          {formats.includes('pdf') && (
            <button type="button" role="menuitem" onClick={() => void get('pdf')}>
              <FileText size={16} /> PDF
            </button>
          )}
          {formats.includes('xlsx') && (
            <button type="button" role="menuitem" onClick={() => void get('xlsx')}>
              <FileSpreadsheet size={16} /> Excel (xlsx)
            </button>
          )}
        </div>
      )}
    </div>
  );
}
