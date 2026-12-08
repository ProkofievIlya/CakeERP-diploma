import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../../api/client';
import type { Schema } from '../../api/types';
import { renderPage } from '../../test/render';
import { SupplierSwitch } from './SupplierSwitch';

afterEach(() => vi.restoreAllMocks());

const scenario = {
  id: 3,
  recipe: 5,
  recipe_name: 'Торт',
  name: 'Торт — проробка',
  status: 'OPEN',
  status_title: 'У роботі',
  yield_g: '1000.000',
  comment: '',
  lines: [],
  suppliers: [],
  planned_price: null,
  target_margin_pct: null,
  created_by: null,
  created_at: '2026-12-08T10:00:00Z',
  updated_at: '2026-12-08T10:00:00Z',
} as Schema<'Scenario'>;

const flour = {
  ingredient: 1,
  name: 'Борошно',
  unit: 'kg',
  kind: 'RAW',
  current_price: '50.0000',
  fresh_count: 1,
  best_supplier: 'Агро',
  best_price: '42.0000',
  best_diff_pct: '-16.0',
  usage_month: null,
  best_effect_month: null,
  rose: [],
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
  ],
};

describe('A trial with another supplier', () => {
  it('prices an ingredient of the trial at the chosen supplier', async () => {
    vi.spyOn(client, 'api').mockResolvedValue([flour]);
    const post = vi.spyOn(client, 'post').mockResolvedValue(scenario as never);
    renderPage(<SupplierSwitch scenario={scenario} canEdit />);
    fireEvent.change(await screen.findByLabelText('Сировина'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Постачальник'), { target: { value: 'Агро' } });
    fireEvent.click(screen.getByRole('button', { name: 'Брати в цього постачальника' }));
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/scenarios/3/supplier/', { ingredient: 1, supplier: 'Агро' }),
    );
  });
});
