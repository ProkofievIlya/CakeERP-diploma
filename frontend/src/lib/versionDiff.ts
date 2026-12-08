/** Comparison of two recipe versions: what was added, removed and changed in the composition. */

export interface DiffLine {
  type: string;
  ingredient?: number | null;
  semi?: number | null;
  name?: string | null;
  qty: string;
  unit: string;
}

export interface DiffRow {
  key: string;
  name: string;
  unit: string;
  before: number | null;
  after: number | null;
  /** added | removed | changed | same */
  change: 'added' | 'removed' | 'changed' | 'same';
}

const keyOf = (l: DiffLine) => `${l.type}:${l.semi ?? l.ingredient ?? l.name ?? ''}:${l.unit}`;

function sum(lines: DiffLine[]): Map<string, { name: string; unit: string; qty: number }> {
  const out = new Map<string, { name: string; unit: string; qty: number }>();
  for (const l of lines) {
    const k = keyOf(l);
    const prev = out.get(k);
    out.set(k, { name: l.name ?? '', unit: l.unit, qty: (prev?.qty ?? 0) + Number(l.qty) });
  }
  return out;
}

/** Rows of both versions, the same raw material or semi summed (it may stand in several lines); changes first,
 * then by the larger quantity. Quantities are compared to 0.001 (the precision of a norm). */
export function versionDiff(before: DiffLine[], after: DiffLine[]): DiffRow[] {
  const a = sum(before);
  const b = sum(after);
  const rows: DiffRow[] = [];
  for (const k of new Set([...a.keys(), ...b.keys()])) {
    const x = a.get(k);
    const y = b.get(k);
    const change = !x ? 'added' : !y ? 'removed' : Math.abs(x.qty - y.qty) >= 0.0005 ? 'changed' : 'same';
    rows.push({
      key: k,
      name: (y ?? x)!.name,
      unit: (y ?? x)!.unit,
      before: x ? x.qty : null,
      after: y ? y.qty : null,
      change,
    });
  }
  const rank = { added: 0, removed: 0, changed: 0, same: 1 };
  return rows.sort(
    (p, q) =>
      rank[p.change] - rank[q.change] || Math.max(q.before ?? 0, q.after ?? 0) - Math.max(p.before ?? 0, p.after ?? 0),
  );
}
