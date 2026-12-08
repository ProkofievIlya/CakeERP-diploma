import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { renderPage } from '../test/render';
import Costing from './Costing';

afterEach(() => vi.restoreAllMocks());

describe('Costing register', () => {
  it('shows cost, incomplete rows and the document downloads', async () => {
    vi.spyOn(client, 'api').mockResolvedValue({
      count: 1,
      results: [
        {
          id: 3,
          name: 'Торт «Еталон»',
          kind: 'PRODUCT',
          version: 1,
          version_status: 'APPROVED',
          complete: false,
          issues: 2,
          cost_per_kg: '137.14',
          basis: 'pcs',
          full_cost: '122.40',
          actual_price: '199.00',
          margin_pct: '38.49',
        },
      ],
    } as never);
    const dl = vi.spyOn(client, 'download').mockResolvedValue();
    renderPage(<Costing />);
    expect(await screen.findByText('Торт «Еталон»')).toBeInTheDocument();
    expect(screen.getByText('неповна: зауважень 2')).toBeInTheDocument();
    const tech = screen.getByText(/Техкарта/).closest('span') as HTMLElement;
    within(tech).getByRole('button', { name: 'Excel' }).click();
    await waitFor(() => expect(dl).toHaveBeenCalledWith('/recipes/3/tech-card/?file=xlsx', 'tekhkarta.xlsx'));
  });
});

describe('Margin view', () => {
  it('lists products that make a loss after a price rise and sends the rise to the API', async () => {
    const api = vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
      if (path.startsWith('/recipes/sale-price-types/'))
        return [{ price_type: 'Оптова', products: 2, main_for: 2 }] as never;
      return [
        {
          id: 1,
          name: 'Тістечко',
          basis: 'pcs',
          complete: true,
          price_type: 'Оптова',
          price: '52.00',
          full_cost: '50.00',
          margin_amount: '2.00',
          margin_pct: '3.85',
          extra_cost: '5.00',
          margin_after: '-3.00',
          margin_after_pct: '-5.77',
          breakeven_pct: '4.0',
          level: 'RISK',
          monthly_qty: '100.0',
          monthly_margin: '200',
          monthly_extra_cost: '500',
        },
      ] as never;
    });
    renderPage(<Costing />, { route: '/costing?view=margin' });
    expect(await screen.findByText('Тістечко')).toBeInTheDocument();
    expect(screen.getAllByText('стане збитковим').length).toBeGreaterThan(0);
    expect(api).toHaveBeenCalledWith('/recipes/margin-risk/?raise_pct=10');
  });
});
