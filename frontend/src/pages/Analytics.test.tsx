import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import Analytics from './Analytics';

afterEach(() => vi.restoreAllMocks());

const changes = {
  date_from: '2026-11-06',
  date_to: '2026-12-05',
  prices: [
    {
      ingredient_id: 1,
      ingredient: 'Борошно',
      first_price: '30.0000',
      last_price: '33.0000',
      first_date: '2026-11-10',
      last_date: '2026-12-01',
      changes: 2,
      change_pct: '10.0',
    },
  ],
  costs: [
    {
      recipe_id: 2,
      recipe: 'Бісквіт',
      kind: 'SEMI',
      first_cost: '40.0000',
      last_cost: '38.0000',
      complete: 0,
      change_pct: '-5.0',
    },
  ],
};

const explain = {
  recipe: 2,
  name: 'Бісквіт',
  date_from: '2026-11-06',
  date_to: '2026-12-05',
  cost_from: '40.00',
  cost_to: '38.00',
  delta: '-2.00',
  change_pct: '-5.00',
  complete: true,
  factors: [
    {
      ingredient: 7,
      name: 'Цукор',
      qty: '0.400',
      unit: 'kg',
      price_from: '35.00',
      price_to: '30.00',
      effect: '-2.00',
      share_pct: '100.0',
    },
  ],
  other: '0.00',
  versions: [],
};

function renderPage() {
  const api = vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
    if (path.startsWith('/analytics/changes/')) return changes as never;
    if (path.startsWith('/analytics/cost-explain/')) return explain as never;
    return [{ date: '2026-12-01', price: '33.0000' }] as never;
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <Analytics />
    </QueryClientProvider>,
  );
  return api;
}

describe('Analytics', () => {
  it('shows price growth as bad and a cost drop as good, with incomplete cost marked', async () => {
    renderPage();
    expect(await screen.findByText('▲ 10 %')).toHaveClass('badge');
    expect(screen.getByText('▼ 5 %')).toBeInTheDocument();
    expect(screen.getByText('неповна собівартість')).toBeInTheDocument();
  });

  it('opens the price history of a clicked ingredient', async () => {
    const api = renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Борошно' }));
    expect(await screen.findByText('Закупівельна ціна за днями')).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith(expect.stringMatching(/^\/analytics\/price-history\/\?ingredient=1&days=30/));
  });

  it('explains the cost change of a clicked recipe', async () => {
    const api = renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Бісквіт' }));
    expect(await screen.findByText('Чому змінилася собівартість')).toBeInTheDocument();
    expect(screen.getByText('Цукор')).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith(expect.stringMatching(/^\/analytics\/cost-explain\/\?recipe=2&date_from=/));
  });
});
