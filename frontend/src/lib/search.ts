/** Case-insensitive match of every word of the query, in any order ("звіт вироб" finds "Виробничий звіт"). */
/** Ukrainian apostrophe variants (’ ʼ `) are treated as one character. */
const APOS = /[’ʼ`]/g;

export function matches(text: string, query: string): boolean {
  const t = text.toLowerCase().replace(APOS, "'");
  return query
    .toLowerCase()
    .replace(APOS, "'")
    .split(/\s+/)
    .filter(Boolean)
    .every((w) => t.includes(w));
}
