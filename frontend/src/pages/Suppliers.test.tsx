import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { renderPage } from '../test/render';
import Suppliers from './Suppliers';

afterEach(() => vi.restoreAllMocks());

const flour = {
  ingredient: 1,
  name: 'Борошно',
  unit: 'kg',
  kind: 'RAW',
  current_price: '50.0000',
  fresh_count: 2,
  best_supplier: 'Агро',
  best_price: '42.0000',
  best_diff_pct: '-16.0',
  usage_month: '150.000',
  best_effect_month: '-1200.00',
  rose: ['Млин'],
  suppliers: [
    {
      supplier: 'Агро',
      count: 1,
      last_price: '42.0000',
      last_date: '2026-12-03',
      prev_price: null,
      rise_pct: null,
      rose: false,
      fresh: true,
      diff_pct: '-16.0',
    },
    {
      supplier: 'Млин',
      count: 2,
      last_price: '45.0000',
      last_date: '2026-11-28',
      prev_price: '40.0000',
      rise_pct: '12.5',
      rose: true,
      fresh: true,
      diff_pct: '-10.0',
    },
  ],
};

const impact = {
  current_price: '50.0000',
  usage_month: '150.000',
  totals: [
    { supplier: 'Агро', price: '42.0000', diff_pct: '-16.0', month: '-1200.00' },
    { supplier: 'Млин', price: '45.0000', diff_pct: '-10.0', month: '-750.00' },
  ],
  products: [
    {
      id: 5,
      name: 'Торт',
      qty: '0.5000',
      cost_per_kg: '40.00',
      kg_month: '300.0',
      effects: [
        { supplier: 'Агро', per_kg: '-4.00', pct: '-10.0', month: '-1200.00' },
        { supplier: 'Млин', per_kg: '-2.50', pct: '-6.3', month: '-750.00' },
      ],
    },
  ],
};

const flat = (s: string | null) => (s ?? '').replace(/\s/g, ' ');

describe('Suppliers', () => {
  it('compares suppliers and shows the money a cheaper one saves per month', async () => {
    vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
      if (path.startsWith('/ingredients/supplier-comparison/')) return { count: 1, results: [flour] };
      if (path === '/ingredients/1/suppliers/') return [];
      if (path === '/ingredients/1/supplier-impact/') return impact;
      return [];
    });
    renderPage(<Suppliers />);
    const name = await screen.findByRole('button', { name: 'Борошно' });
    expect(flat(screen.getByText(/1 200,00/).textContent)).toBe('−1 200,00 ₴');
    expect(flat(screen.getByText(/^підняв/).textContent)).toBe('підняв +12,5 %');
    fireEvent.click(name);
    expect(await screen.findByText('Постачальники: Борошно')).toBeInTheDocument();
  });

  it('rates the stability of suppliers from the analytics database', async () => {
    vi.spyOn(client, 'api').mockResolvedValue([
      {
        supplier: 'Млин',
        ingredients: 1,
        purchases: 2,
        last_date: '2026-11-28',
        cv_pct: '5.9',
        level: 'MODERATE',
        rises: 1,
        falls: 0,
        avg_change_pct: '12.5',
      },
    ]);
    renderPage(<Suppliers />);
    fireEvent.click(screen.getByRole('tab', { name: 'Стабільність цін' }));
    expect(await screen.findByRole('button', { name: 'Млин' })).toBeInTheDocument();
    expect(screen.getByText('помірні')).toBeInTheDocument();
  });
});
