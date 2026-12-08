import { t } from './i18n';

/** Pictures the server accepts for an avatar (it re-encodes them into a 256×256 WebP). */
export const ACCEPT = 'image/jpeg,image/png,image/webp,image/gif';
export const MAX_FILE = 5 * 1024 * 1024;

/** Checks a chosen file before the cropper opens; returns an error text or null. */
export function fileProblem(f: File): string | null {
  if (!ACCEPT.split(',').includes(f.type)) return t('Підходять лише JPEG, PNG, WebP або GIF.');
  if (f.size > MAX_FILE) return t('Файл завеликий: до 5 МБ.');
  return null;
}
