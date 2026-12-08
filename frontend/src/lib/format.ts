import { locale, t } from './i18n';

const NBSP = ' ';

/** "1234.5" → "1 234,50 ₴"; null → "—" (missing price is not zero). */
export function money(v: string | null | undefined): string {
  if (v == null || v === '') return '—';
  return Number(v).toLocaleString(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + `${NBSP}₴`;
}

export function num(v: string | null | undefined, digits = 1): string {
  if (v == null || v === '') return '—';
  return Number(v).toLocaleString(locale(), { maximumFractionDigits: digits });
}

/** A decimal from the API into an input field: "0.0000" → "0", "12.500" → "12,5" (uk); null → "". */
export function editDecimal(v: string | null | undefined): string {
  if (v == null || v === '') return '';
  let s = String(v);
  if (s.includes('.')) s = s.replace(/0+$/, '').replace(/\.$/, '');
  return locale() === 'uk-UA' ? s.replace('.', ',') : s;
}

/** User input "1,5" → "1.5" for the API; empty → null. */
export function toDecimal(v: string | null | undefined): string | null {
  const s = (v ?? '').trim().replace(/\s/g, '').replace(',', '.');
  return s === '' ? null : s;
}

const UNITS: Record<string, string> = { g: 'г', kg: 'кг', pcs: 'шт', l: 'л', ml: 'мл' };

/** Short Ukrainian label of a unit code ("kg" → "кг"). */
export function unitLabel(u: string | null | undefined): string {
  return u ? (UNITS[u] ? t(UNITS[u]) : u) : '';
}

/** A purchase price with its unit, "10,82 ₴/шт": a price is always per purchase unit of the ingredient. */
export function perUnit(v: string | null | undefined, u: string | null | undefined): string {
  const m = money(v);
  return v == null || v === '' || !u ? m : `${m}/${unitLabel(u)}`;
}

/** Two letters for an avatar: "Іван Петренко" → "ІП", "admin" → "AD". */
export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : (parts[0] ?? '').slice(0, 2)).toUpperCase();
}

/** Allergen codes from the API ("EGGS") as names from /dictionaries/ ("Яйця"); an unknown code stays as is. */
export function allergenNamesOf(codes: string[], names: Record<string, string>): string {
  return codes.map((c) => names[c] ?? c).join(', ');
}

/** A change of money with its sign, "+1 234,00 ₴" / "−750,00 ₴"; minus is a saving. Unknown → "—". */
export function signedMoney(v: string | null | undefined): string {
  if (v == null || v === '') return '—';
  const n = Number(v);
  const abs = money(String(Math.abs(n)));
  return n > 0 ? `+${abs}` : n < 0 ? `−${abs}` : abs;
}

/** A percentage with its sign, "+12,5 %"; unknown → "—". */
export function signedPct(v: string | null | undefined): string {
  if (v == null || v === '') return '—';
  const n = Number(v);
  const abs = num(String(Math.abs(n)), 1);
  return `${n > 0 ? '+' : n < 0 ? '−' : ''}${abs}${NBSP}%`;
}

/** How many times a price differs from the usual one: «дорожча за звичайну ×16,7»; null without a usual price. */
export function outlierText(price: string, typical: string | null | undefined): string | null {
  const a = Number(price);
  const b = Number(typical);
  if (!(a > 0) || !(b > 0)) return null;
  return a >= b
    ? t('дорожча за звичайну ×{{n}}', { n: num(String(a / b), 1) })
    : t('дешевша за звичайну ×{{n}}', { n: num(String(b / a), 1) });
}
