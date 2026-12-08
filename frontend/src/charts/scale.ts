import { locale, t } from '../lib/i18n';
/** Pure helpers for the SVG charts (tested separately). */

/** "Nice" axis ticks covering [min(0, min), max] (1, 2, 2.5, 5 × 10^n steps); 0 is always a tick. */
export function niceTicks(max: number, count = 4, min = 0): number[] {
  const lo = Math.min(0, min);
  const hi = Math.max(0, max);
  if (!(hi - lo > 0)) return [0, 1];
  const raw = (hi - lo) / count;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= raw) ?? 10 * pow;
  const bottom = Math.floor(lo / step) * step;
  const top = Math.ceil(hi / step) * step;
  const ticks: number[] = [];
  for (let v = bottom; v <= top + step / 2; v += step) ticks.push(Number(v.toPrecision(12)) || 0);
  return ticks;
}

/** Compact axis label: 950 / 1 200 / 12 тис. / 1,2 млн. */
export function compact(v: number): string {
  const a = Math.abs(v);
  if (a >= 1e6) return `${(v / 1e6).toLocaleString(locale(), { maximumFractionDigits: 1 })} ${t('млн')}`;
  if (a >= 1e4) return `${(v / 1e3).toLocaleString(locale(), { maximumFractionDigits: 0 })} ${t('тис.')}`;
  return v.toLocaleString(locale(), { maximumFractionDigits: 1 });
}

/** Every date between from and to (ISO), so days without sales show as zero, not as a gap. */
export function daysBetween(from: string, to: string): string[] {
  const out: string[] = [];
  const d = new Date(from + 'T00:00:00');
  const end = new Date(to + 'T00:00:00');
  while (d <= end && out.length < 1200) {
    const p = (n: number) => String(n).padStart(2, '0');
    out.push(`${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`);
    d.setDate(d.getDate() + 1);
  }
  return out;
}

export const shortDate = (iso: string) => {
  const [, m, d] = iso.split('-');
  return `${d}.${m}`;
};
