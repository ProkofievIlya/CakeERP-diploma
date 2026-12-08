import { describe, expect, it } from 'vitest';
import { compact, daysBetween, niceTicks, shortDate } from './scale';

describe('chart scales', () => {
  it('builds nice ticks that cover the max', () => {
    expect(niceTicks(950)).toEqual([0, 250, 500, 750, 1000]);
    expect(niceTicks(7)).toEqual([0, 2, 4, 6, 8]);
    expect(niceTicks(0)).toEqual([0, 1]);
  });
  it('goes below zero when a value is negative, keeping 0 as a tick', () => {
    expect(niceTicks(900, 4, -300)).toEqual([-500, 0, 500, 1000]);
    expect(niceTicks(0, 4, -7)).toEqual([-8, -6, -4, -2, 0]);
  });
  it('formats compact numbers and dates', () => {
    expect(compact(950)).toBe('950');
    expect(compact(12500)).toBe('13 тис.');
    expect(compact(1_250_000)).toBe('1,3 млн');
    expect(shortDate('2026-12-05')).toBe('05.12');
  });
  it('lists every day of a period, across months', () => {
    expect(daysBetween('2026-11-29', '2026-12-02')).toEqual(['2026-11-29', '2026-11-30', '2026-12-01', '2026-12-02']);
  });
});
