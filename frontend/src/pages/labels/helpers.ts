import { useEffect, useState } from 'react';
import { type Meta, labels } from '../../api/labels';
import { t } from '../../lib/i18n';
import { type TextLayer, layerFile, rasterizePdf } from '../../lib/pdfRaster';

export const SEVERITY = {
  critical: ['danger', 'Виправити'],
  warning: ['warn', 'Подивитись'],
  info: ['info', 'Зайве'],
} as const;

export const KIND_TITLE: Record<string, string> = {
  audit: 'Перевірка макета',
  batch: 'Пакет',
  layout: 'Макет у макет',
  reference: 'Перевірка еталона',
  translate: 'Переклад',
};

export const STATUS_TITLE: Record<string, string> = {
  queued: 'у черзі',
  running: 'виконується',
  done: 'готово',
  failed: 'помилка',
};

const FILE_TITLE: Record<string, string> = {
  layout: 'Макет',
  reference: 'Еталон',
  new_reference: 'Новий еталон',
  before: 'Оригінал',
  after: 'Новий макет',
  input: 'Файл пакета',
  text_layer: 'Текстовий шар PDF',
  preview: 'Макет (перегляд)',
  protocol: 'Протокол (HTML)',
  error_sheet: 'Лист помилок (Word)',
  report: 'Протокол (PDF)',
  map: 'Карта змін',
  diff: 'Різниця',
  reference_docx: 'Еталон (Word)',
  changes: 'Зміни еталона',
  translation: 'Переклад (Word)',
};

export function fileTitle(role: string): string {
  const base = role.replace(/_\d+$/, '');
  return t(FILE_TITLE[base] ?? 'Файл');
}

export { formatSize } from '../../lib/files';

/** An image of the service (needs the JWT) as an object URL for <img>. */
export function useServiceImage(path: string | null): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!path) return undefined;
    let alive = true;
    let made: string | null = null;
    labels
      .objectUrl(path)
      .then((u) => {
        made = u;
        if (alive) setUrl(u);
        else URL.revokeObjectURL(u);
      })
      .catch(() => setUrl(null));
    return () => {
      alive = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [path]);
  return path ? url : null;
}

export interface PreparedLayout {
  file: File;
  layer: TextLayer | null;
  /** The browser turned a large PDF into an image. */
  rasterized: boolean;
}

const MB = 1024 * 1024;

/** Whether this layout has to be rasterized in the browser: a PDF over the server's upload limit. */
export const needsRaster = (file: File, meta: Meta | undefined) =>
  /\.(pdf|ai)$/i.test(file.name) && !!meta && file.size > meta.max_upload_mb * MB;

/**
 * A layout ready for upload. A PDF larger than the server accepts is rendered here (pdf.js) at the
 * engine's resolution, and its text layer goes along as JSON: the check stays the same as with the PDF.
 * `force` renders any PDF: «Макет у макет» compares two pictures made the same way, not a picture with a PDF.
 */
export async function prepareLayout(
  file: File,
  meta: Meta | undefined,
  onProgress?: (share: number) => void,
  force = false,
): Promise<PreparedLayout> {
  const pdf = /\.(pdf|ai)$/i.test(file.name);
  if (!(force && pdf) && !needsRaster(file, meta)) return { file, layer: null, rasterized: false };
  const out = await rasterizePdf(file, onProgress, meta?.raster_megapixels);
  return { file: out.image, layer: out.layer, rasterized: true };
}

/** Appends a prepared layout (and its text layer) to a form. */
export function appendLayout(form: FormData, field: string, layout: PreparedLayout, layerField = 'text_layer') {
  form.append(field, layout.file);
  if (layout.layer) form.append(layerField, layerFile(layout.layer, layout.file.name));
}
