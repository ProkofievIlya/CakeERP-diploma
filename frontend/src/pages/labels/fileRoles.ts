/**
 * Хто є хто серед двох вибраних файлів у формах етикеток: макет чи еталон, чинний чи новий еталон.
 * Спершу тип файлу (Word — це еталон, AI/EPS/TIFF — макет), далі слова в назві, а якщо й вони не
 * підказують — порядок вибору або дата файлу. Людина бачить результат і може поміняти ⇄.
 */
import type { Assigned } from '../../components/FilePair';
import { t } from '../../lib/i18n';
import { nameHint } from './layoutPairs';

// file types and words of file names, not interface text
const DOC = /\.(docx?|rtf|odt|html?|txt)$/i;
const LAYOUT_ONLY = /\.(ai|eps|tiff?|svg)$/i;
const REFERENCE_WORDS = /еталон|etalon|reference|склад|ingredient|zutaten|текст|text/i;
const LAYOUT_WORDS = /макет|layout|vector|druck|print|етикет|label|artwork/i;

const typeScore = (f: File) => (DOC.test(f.name) ? 1 : 0) - (LAYOUT_ONLY.test(f.name) ? 1 : 0);
const nameScore = (f: File) => (REFERENCE_WORDS.test(f.name) ? 1 : 0) - (LAYOUT_WORDS.test(f.name) ? 1 : 0);

/** first = макет, second = еталон. */
export function assignLayoutReference(files: File[]): Assigned {
  if (files.length === 0) return { first: null, second: null, why: '' };
  if (files.length === 1) {
    const [f] = files;
    return typeScore(f) > 0 || (typeScore(f) === 0 && nameScore(f) > 0)
      ? { first: null, second: f, why: t('визначено за типом файлу') }
      : { first: f, second: null, why: t('визначено за типом файлу') };
  }
  const [a, b] = files;
  const reference = (r: File, l: File, why: string): Assigned => ({ first: l, second: r, why });
  if (typeScore(a) !== typeScore(b))
    return typeScore(a) > typeScore(b)
      ? reference(a, b, t('визначено за типом файлу'))
      : reference(b, a, t('визначено за типом файлу'));
  if (nameScore(a) !== nameScore(b))
    return nameScore(a) > nameScore(b)
      ? reference(a, b, t('визначено за назвою файлу'))
      : reference(b, a, t('визначено за назвою файлу'));
  return reference(b, a, t('за порядком вибору: спершу макет'));
}

/** first = чинний еталон, second = новий. */
export function assignOldNew(files: File[]): Assigned {
  if (files.length === 0) return { first: null, second: null, why: '' };
  if (files.length === 1) return { first: files[0], second: null, why: '' };
  const [a, b] = files;
  const ha = nameHint(a.name);
  const hb = nameHint(b.name);
  if ((ha === 'new' && hb !== 'new') || (ha === '' && hb === 'original'))
    return { first: b, second: a, why: t('визначено за назвою файлу') };
  if ((ha === 'original' && hb !== 'original') || (ha === '' && hb === 'new'))
    return { first: a, second: b, why: t('визначено за назвою файлу') };
  return a.lastModified <= b.lastModified
    ? { first: a, second: b, why: t('старіший — чинний') }
    : { first: b, second: a, why: t('старіший — чинний') };
}
