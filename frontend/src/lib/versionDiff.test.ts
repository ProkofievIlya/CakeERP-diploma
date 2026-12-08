import { describe, expect, it } from 'vitest';
import { versionDiff } from './versionDiff';

const raw = (ingredient: number, name: string, qty: string) => ({ type: 'RAW', ingredient, name, qty, unit: 'g' });

describe('versionDiff', () => {
  it('finds added, removed and changed lines; the same raw material in two lines is summed', () => {
    const before = [raw(1, 'Борошно', '500'), raw(2, 'Цукор', '200'), raw(3, 'Ваніль', '1')];
    const after = [raw(1, 'Борошно', '300'), raw(1, 'Борошно', '200'), raw(2, 'Цукор', '250'), raw(4, 'Сіль', '2')];
    const rows = versionDiff(before, after);
    expect(rows.map((r) => [r.name, r.change, r.before, r.after])).toEqual([
      ['Цукор', 'changed', 200, 250],
      ['Сіль', 'added', null, 2],
      ['Ваніль', 'removed', 1, null],
      ['Борошно', 'same', 500, 500],
    ]);
  });
});
