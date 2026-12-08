import { describe, expect, it } from 'vitest';
import { allergenNamesOf, editDecimal, money, num, toDecimal, initials, signedMoney, signedPct } from './format';

describe('format', () => {
  it('formats money in uk-UA with hryvnia, null as dash', () => {
    expect(money('1234.5').replace(/\s/g, ' ')).toBe('1 234,50 ₴');
    expect(money(null)).toBe('—');
    expect(money('')).toBe('—');
  });
  it('formats numbers with given digits', () => {
    expect(num('20.2127', 2)).toBe('20,21');
    expect(num(undefined)).toBe('—');
  });
  it('signs a change of money and percent, minus is a saving', () => {
    expect(signedMoney('-750').replace(/\s/g, ' ')).toBe('−750,00 ₴');
    expect(signedMoney('12.5').replace(/\s/g, ' ')).toBe('+12,50 ₴');
    expect(signedMoney(null)).toBe('—');
    expect(signedPct('-16.0').replace(/\s/g, ' ')).toBe('−16 %');
    expect(signedPct('12.5').replace(/\s/g, ' ')).toBe('+12,5 %');
  });
  it('normalises decimal input', () => {
    expect(toDecimal(' 1 234,5 ')).toBe('1234.5');
    expect(toDecimal('')).toBeNull();
  });
});

describe('initials', () => {
  it('takes first letters of two words, or the first two letters', () => {
    expect(initials('Іван Петренко')).toBe('ІП');
    expect(initials('admin')).toBe('AD');
    expect(initials(' admin')).toBe('AD');
  });
});

describe('allergenNamesOf', () => {
  it('shows names instead of codes', () => {
    expect(allergenNamesOf(['EGGS', 'GLUTEN', 'NEW'], { EGGS: 'Яйця', GLUTEN: 'Злаки з глютеном' })).toBe(
      'Яйця, Злаки з глютеном, NEW',
    );
    expect(allergenNamesOf([], {})).toBe('');
  });
});

describe('editDecimal', () => {
  it('shows an API decimal in a field without trailing zeros, with a comma', () => {
    expect(editDecimal('0.0000')).toBe('0');
    expect(editDecimal('12.500')).toBe('12,5');
    expect(editDecimal('250')).toBe('250');
    expect(editDecimal(null)).toBe('');
  });
});
