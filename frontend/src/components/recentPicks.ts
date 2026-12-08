/** Components picked in the dialog and the browser-local list of recently added ones. */

/** What the picker hands back: enough to build a recipe or trial line. */
export type PickedItem = {
  /** `i<id>` for raw materials and packaging, `s<id>` for semi-finished products */
  key: string;
  type: 'RAW' | 'PACK' | 'SEMI';
  ingredient: number | null;
  semi: number | null;
  name: string;
  unit: 'g' | 'pcs';
};

const RECENT_KEY = 'cakeerp.recentPicks';
const RECENT_MAX = 8;

/** Recently added items of this browser, newest first. */
export function readRecent(): PickedItem[] {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]');
    return Array.isArray(v) ? (v as PickedItem[]).filter((x) => x && typeof x.key === 'string') : [];
  } catch {
    return [];
  }
}

export function rememberRecent(items: PickedItem[]): void {
  const keys = new Set(items.map((x) => x.key));
  const next = [...items, ...readRecent().filter((x) => !keys.has(x.key))].slice(0, RECENT_MAX);
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(next));
  } catch {
    // private mode: recent items are only a convenience
  }
}
