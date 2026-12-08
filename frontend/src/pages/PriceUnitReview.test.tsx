import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { outlierText, perUnit } from '../lib/format';
import { renderPage } from '../test/render';
import { PriceUnitReview } from './PriceUnitReview';

afterEach(() => vi.restoreAllMocks());

const napkin = {
  id: 7,
  ingredient: 3,
  ingredient_name: 'Серветка',
  ingredient_unit: 'pcs',
  date: '2026-12-04',
  supplier: '',
  supplier_name: '',
  doc: '1С ціна: Закупівельна',
  price: '207.1500',
  source_price: '207.1500',
  unit: 'шт',
  pack_qty: null,
  unit_check: 'OUTLIER',
  typical_price: '10.8600',
  unit_confirmed: false,
};

describe('Prices to check the unit', () => {
  it('shows the unit next to a price', () => {
    expect(perUnit('10.82', 'pcs')).toMatch(/^10,82\s₴\/шт$/);
    expect(perUnit(null, 'pcs')).toBe('—');
  });

  it('recalculates a price per pack by the quantity in the pack', async () => {
    vi.spyOn(client, 'api').mockResolvedValue({ count: 1, next: null, previous: null, results: [napkin] });
    const post = vi.spyOn(client, 'post').mockResolvedValue({ ...napkin, price: '10.3575', unit_check: '' } as never);
    renderPage(<PriceUnitReview />);
    expect(await screen.findByText('Серветка')).toBeInTheDocument();
    expect(screen.getByText('дорожча за звичайну ×19,1')).toBeInTheDocument();
    const recalc = screen.getByRole('button', { name: 'Перерахувати' });
    expect(recalc).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Кількість в упаковці'), { target: { value: '20' } });
    fireEvent.click(recalc);
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/prices/7/resolve-unit/', { pack_qty: '20' }));
  });
});

describe('outlierText', () => {
  it('says how many times the price differs from the usual one', () => {
    expect(outlierText('1602.17', '95.75')).toBe('дорожча за звичайну ×16,7');
    expect(outlierText('1.00', '20.00')).toBe('дешевша за звичайну ×20');
    expect(outlierText('10', null)).toBeNull();
  });
});
