/** Days until a date (negative = past). */
export function daysUntil(isoDate: string, today = new Date()): number {
  const d = new Date(isoDate + 'T00:00:00');
  const t = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((d.getTime() - t.getTime()) / 86_400_000);
}

/** Local (not UTC) date as YYYY-MM-DD: after midnight in Kyiv toISOString() would still give yesterday. */
export function todayIso(now = new Date()): string {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

/** First day of the current month (ISO, local time). */
export const monthStart = (now = new Date()) => todayIso(new Date(now.getFullYear(), now.getMonth(), 1));
