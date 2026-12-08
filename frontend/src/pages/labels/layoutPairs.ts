/**
 * «Макет у макет»: which of the chosen files is the approved original and which is the new layout.
 *
 * The same rules as the engine (label_audit.layout_compare): first the words in the name («vector_view»,
 * «оригінал» — the original; «neue», «new», «Abbildung» — the new one), otherwise the older file is the
 * original. More than two files are paired by the article number in the name. The person sees the pairs
 * before the check and can swap any of them; the server checks exactly those pairs.
 */
import { t } from '../../lib/i18n';

export interface LayoutFile {
  /** Stable key for React and for swaps. */
  id: string;
  file: File;
  /** When the layout was made: the PDF CreationDate, otherwise the file's own date (ms). */
  created: number;
  /** The date came from inside the PDF, not from the file system. */
  pdfDate: boolean;
}

export type Why = 'name' | 'date' | 'manual';

export interface LayoutPair {
  before: LayoutFile;
  after: LayoutFile;
  /** Why this one is the original: by the words in the name, by the date or the person swapped them. */
  why: Why;
}

export interface Pairing {
  pairs: LayoutPair[];
  notes: string[];
}

export const LAYOUT_EXTENSIONS = ['pdf', 'ai', 'eps', 'svg', 'jpg', 'jpeg', 'png', 'tif', 'tiff', 'bmp', 'webp'];

const ARTICLE = /\d{3,}(?:[_ ]\d{3,})*/g;
// words of file names, not interface text (a regex, so the translation check skips them)
const ORIGINAL_HINT = /vector_view|original|оригінал|затвердж|старий|_old| old/;
const NEW_HINT = /neue|new|нов|abbildung|picture|_v2| v2|змін/;

const stem = (name: string) => name.replace(/\.[^.]+$/, '');

export const isLayout = (name: string) => LAYOUT_EXTENSIONS.includes(name.split('.').pop()?.toLowerCase() ?? '');

/** Article numbers in a file name: «9126_0190_ACME…» → {91260190, 9126, …}; groups of 3+ digits, 6+ together. */
export function articleKeys(name: string): Set<string> {
  const keys = new Set<string>();
  for (const match of stem(name).matchAll(ARTICLE)) {
    const joined = match[0].replace(/[_ ]/g, '');
    if (joined.length >= 6) keys.add(joined);
  }
  return keys;
}

/** «original» / «new» by the words in the name, otherwise "". */
export function nameHint(name: string): 'original' | 'new' | '' {
  const low = stem(name).toLowerCase();
  const isNew = NEW_HINT.test(low);
  const isOriginal = ORIGINAL_HINT.test(low);
  if (isNew && !isOriginal) return 'new';
  if (isOriginal && !isNew) return 'original';
  return '';
}

/** (original, new): the name decides first, otherwise the older one is the original. */
export function orderPair(first: LayoutFile, second: LayoutFile): LayoutPair {
  const a = nameHint(first.file.name);
  const b = nameHint(second.file.name);
  if ((a === 'new' && b !== 'new') || (a === '' && b === 'original'))
    return { before: second, after: first, why: 'name' };
  if ((a === 'original' && b !== 'original') || (a === '' && b === 'new'))
    return { before: first, after: second, why: 'name' };
  return first.created <= second.created
    ? { before: first, after: second, why: 'date' }
    : { before: second, after: first, why: 'date' };
}

/** The chosen files → pairs «original → new»: two files are always one pair, more — by article number. */
export function pairLayouts(files: LayoutFile[]): Pairing {
  const notes: string[] = [];
  const seen = new Map<string, LayoutFile>();
  const unique: LayoutFile[] = [];
  for (const item of files) {
    // the same file chosen twice (or the same copy from two folders): name, size and date match
    const key = `${item.file.name}|${item.file.size}|${item.file.lastModified}`;
    const twin = seen.get(key);
    if (twin) {
      notes.push(t('«{{name}}» вибрано двічі — узято один раз.', { name: item.file.name }));
      continue;
    }
    seen.set(key, item);
    unique.push(item);
  }
  if (unique.length < 2) return { pairs: [], notes };
  if (unique.length === 2) return { pairs: [orderPair(unique[0], unique[1])], notes };

  const groups = new Map<string, LayoutFile[]>();
  const loose: LayoutFile[] = [];
  for (const item of [...unique].sort((x, y) => x.file.name.localeCompare(y.file.name))) {
    const keys = [...articleKeys(item.file.name)].sort((x, y) => y.length - x.length);
    if (keys.length) groups.set(keys[0], [...(groups.get(keys[0]) ?? []), item]);
    else loose.push(item);
  }
  const pairs: LayoutPair[] = [];
  for (const [key, members] of [...groups.entries()].sort(([x], [y]) => x.localeCompare(y))) {
    if (members.length === 2) {
      pairs.push(orderPair(members[0], members[1]));
      continue;
    }
    if (members.length === 1) {
      notes.push(t('Немає пари для «{{name}}» (артикул {{key}}).', { name: members[0].file.name, key }));
      continue;
    }
    const originals = members.filter((m) => nameHint(m.file.name) === 'original');
    const news = members.filter((m) => nameHint(m.file.name) === 'new');
    if (originals.length === 1 && news.length === members.length - 1) {
      for (const item of news) pairs.push({ before: originals[0], after: item, why: 'name' });
    } else {
      notes.push(
        t('Артикул {{key}}: файлів {{n}} ({{names}}). Виберіть пару окремо.', {
          key,
          n: members.length,
          names: members.map((m) => m.file.name).join(', '),
        }),
      );
    }
  }
  for (const item of loose)
    notes.push(t('У «{{name}}» немає артикула — виберіть його разом із парою окремо.', { name: item.file.name }));
  return { pairs, notes };
}

const SCAN = 512 * 1024;
const PDF_DATE = /\/CreationDate\s*\(D:(\d{8,14})/;
const XMP_DATE = /<xmp:CreateDate>(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)(?::(\d\d))?/;

/** The date inside a PDF (Info CreationDate or XMP), looked up at the start and the end of the file. */
export async function pdfCreated(file: File): Promise<number | null> {
  if (!/\.(pdf|ai)$/i.test(file.name)) return null;
  const parts = [file.slice(0, SCAN), file.slice(Math.max(0, file.size - SCAN))];
  for (const part of parts) {
    const text = new TextDecoder('latin1').decode(await part.arrayBuffer());
    const info = PDF_DATE.exec(text);
    if (info) {
      const d = info[1].padEnd(14, '0');
      return new Date(
        +d.slice(0, 4),
        +d.slice(4, 6) - 1,
        +d.slice(6, 8),
        +d.slice(8, 10),
        +d.slice(10, 12),
        +d.slice(12, 14),
      ).getTime();
    }
    const xmp = XMP_DATE.exec(text);
    if (xmp) return new Date(+xmp[1], +xmp[2] - 1, +xmp[3], +xmp[4], +xmp[5], +(xmp[6] ?? 0)).getTime();
  }
  return null;
}

let counter = 0;

/** A chosen file with its date: the PDF's own date when there is one (a copied file gets a new file date). */
export async function layoutFile(file: File): Promise<LayoutFile> {
  const inside = await pdfCreated(file).catch(() => null);
  counter += 1;
  return { id: `f${counter}`, file, created: inside ?? file.lastModified, pdfDate: inside !== null };
}
