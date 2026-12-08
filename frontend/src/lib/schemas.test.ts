import { describe, expect, it } from 'vitest';
import { ingredientSchema, loginSchema } from './schemas';

const per100 = { protein: '', fat: '', carbs: '', fiber: '', dry_matter_pct: '', sugar_pct: '', sat_fat: '', salt: '' };
const ing = {
  name: 'Цукор',
  kind: 'RAW',
  unit: 'kg',
  unit_mass_g: '',
  waste_pct: '0',
  allergens: [],
  allergens_verified: false,
  storage: '',
  composition: '',
  label_name: '',
  ...per100,
};

describe('schemas', () => {
  it('login requires both fields', () => {
    expect(loginSchema.safeParse({ username: '', password: '' }).success).toBe(false);
    expect(loginSchema.safeParse({ username: 'a', password: 'b' }).success).toBe(true);
  });
  it('ingredient: comma decimals, waste range, piece mass for pcs', () => {
    const ok = ingredientSchema.parse({ ...ing, waste_pct: '12,5' });
    expect(ok.waste_pct).toBe('12.5');
    expect(ingredientSchema.safeParse({ ...ing, waste_pct: '100' }).success).toBe(false);
    const pcs = ingredientSchema.safeParse({ ...ing, unit: 'pcs' });
    expect(pcs.success).toBe(false);
    expect(pcs.error?.issues[0].path).toEqual(['unit_mass_g']);
    expect(ingredientSchema.safeParse({ ...ing, unit: 'pcs', unit_mass_g: '60' }).success).toBe(true);
  });
  it('ingredient: values per 100 g are 0…100 and accept commas', () => {
    expect(ingredientSchema.parse({ ...ing, dry_matter_pct: '99,9' }).dry_matter_pct).toBe('99.9');
    expect(ingredientSchema.safeParse({ ...ing, sugar_pct: '101' }).success).toBe(false);
  });
});
