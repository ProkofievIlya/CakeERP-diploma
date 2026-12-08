import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { AuthContext, type Auth } from '../auth/useAuth';
import RecipeCard from './RecipeCard';

afterEach(() => vi.restoreAllMocks());

const auth = (perms: string[]): Auth => ({
  me: null,
  loading: false,
  can: (p) => perms.includes(p),
  login: async () => {},
  loginGoogle: async () => {},
  logout: () => {},
});

function open(path: string, perms: string[] = ['view']) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuthContext.Provider value={auth(perms)}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/recipes/:id" element={<RecipeCard />} />
            <Route path="/recipes/:id/:tab" element={<RecipeCard />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

const product = { id: 5, name: 'Печиво пісочне', kind: 'PRODUCT' };
const semi = { id: 7, name: 'Крем заварний', kind: 'SEMI' };

const label = {
  recipe: 5,
  name: 'Печиво пісочне',
  ean: '4006381333931',
  ean_valid: true,
  mass_g: '200',
  composition: [
    { ingredient: 1, name: 'борошно пшеничне', share_pct: '47.6', components: '', allergen: true },
    { ingredient: 2, name: 'цукор', share_pct: '28.6', components: '', allergen: false },
  ],
  allergens: ['Злаки з глютеном'],
  may_contain: [],
  nutrition100: {},
  nutrition_complete: true,
  text: 'Печиво пісочне\nСклад: БОРОШНО ПШЕНИЧНЕ, цукор.',
  issues: [],
};

const mockApi = (detail: object, extra: Record<string, unknown> = {}) =>
  vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
    for (const [part, data] of Object.entries(extra)) if (path.includes(part)) return data as never;
    if (/^\/recipes\/\d+\/$/.test(path)) return detail as never;
    throw new Error(`unexpected ${path}`);
  });

describe('RecipeCard', () => {
  it('opens the label of a product as a tab of its card', async () => {
    mockApi(product, { '/label/': label });
    open('/recipes/5/label');
    expect(await screen.findByRole('heading', { level: 1, name: 'Печиво пісочне' })).toBeInTheDocument();
    expect(await screen.findByText('контрольна цифра вірна')).toBeInTheDocument();
    expect(screen.getByText(/Склад: БОРОШНО ПШЕНИЧНЕ/)).toBeInTheDocument();
    const tabs = screen.getAllByRole('link').map((a) => a.textContent);
    expect(tabs).toEqual([
      '← Рецептури',
      'Склад рецептури',
      'Техкарта',
      'Робоча рецептура',
      'Інструкція (ТІ)',
      'Етикетка',
      'Версії',
    ]);
    expect(screen.getByRole('link', { name: 'Етикетка' })).toHaveAttribute('aria-current', 'page');
  });

  it('a semi-finished product has no instruction and label tabs; their address goes to the card', async () => {
    mockApi(semi, { '/cost/': new Promise(() => {}) });
    open('/recipes/7/label', ['view', 'view.prices']);
    expect(await screen.findByRole('link', { name: 'Склад і собівартість' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('link', { name: 'Етикетка' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Інструкція (ТІ)' })).not.toBeInTheDocument();
  });

  it('line recipe tab scales the batch and offers PDF and Excel', async () => {
    const api = mockApi(product, {
      '/line-recipe/': {
        target_kg: '25.000',
        sections: [
          {
            recipe: 5,
            name: 'Печиво пісочне',
            need_kg: '25.000',
            k: '25',
            lines: [{ type: 'RAW', ref: 1, name: 'Борошно', qty: '15.000', unit: 'kg' }],
          },
        ],
      },
    });
    const dl = vi.spyOn(client, 'download').mockResolvedValue();
    open('/recipes/5/line');
    fireEvent.change(await screen.findByLabelText('Обсяг заміса'), { target: { value: '25' } });
    expect(await screen.findByText('Борошно')).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith('/recipes/5/line-recipe/?target_kg=25');
    fireEvent.click(screen.getByRole('button', { name: /Для лінії/ }));
    fireEvent.click(screen.getByRole('menuitem', { name: /Excel/ }));
    await waitFor(() =>
      expect(dl).toHaveBeenCalledWith('/recipes/5/line-recipe-pdf/?target_kg=25&file=xlsx', 'robocha.xlsx'),
    );
  });

  it('instruction tab shows auto-filled sections and saves only the edited text', async () => {
    const data = {
      recipe: 5,
      number: '',
      sections: [
        { key: 'scope', title: 'Сфера застосування', text: 'Інструкція поширюється на виріб', auto: true },
        { key: 'safety', title: 'Вимоги безпеки', text: '', auto: true },
      ],
    };
    const api = mockApi(product, { '/instruction/': data });
    open('/recipes/5/instruction', ['view', 'recipe.edit']);
    expect(await screen.findByPlaceholderText('Інструкція поширюється на виріб')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Вимоги безпеки/), { target: { value: 'У рукавичках.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
    await vi.waitFor(() =>
      expect(api).toHaveBeenCalledWith('/recipes/5/instruction/', {
        method: 'PUT',
        body: JSON.stringify({ number: '', sections: { scope: '', safety: 'У рукавичках.' } }),
      }),
    );
  });

  it('unconfirmed allergens are not shown as «none»', async () => {
    const cost = {
      recipe: 5,
      name: 'Печиво пісочне',
      complete: true,
      approximate: false,
      sum_net_g: '1000',
      yield_g: '1000',
      cooking_loss_pct: '0',
      material_cost: null,
      packaging_cost: null,
      cost_per_kg: null,
      pricing: {},
      nutrition100: {},
      nutrition_complete: false,
      solids: null,
      allergens: [],
      may_contain: [],
      allergens_unverified: ['Цукор білий мішок 50 кг'],
      issues: [],
      lines: [],
    };
    mockApi(product, { '/cost/': cost, '/requirements/': [], '/dictionaries/': { allergens: {} } });
    open('/recipes/5');
    expect(await screen.findByText(/не підтверджено технологом для сировини: Цукор білий мішок 50 кг/)).toBeTruthy();
    expect(screen.queryByText('немає')).toBeNull();
  });

  it('versions tab lists versions and compares the composition of the last two', async () => {
    const line = (ingredient: number, name: string, qty: string) => ({ type: 'RAW', ingredient, name, qty, unit: 'g' });
    const versions = {
      count: 2,
      results: [
        {
          id: 11,
          no: 1,
          status: 'SUPERSEDED',
          comment: '',
          created_at: '2026-11-01T10:00:00Z',
          approved_at: '2026-11-02T10:00:00Z',
          approved_by_name: 'Олена',
          created_by_name: '',
          yield_g: '1000.000',
          lines: [line(1, 'Борошно', '500'), line(2, 'Цукор', '200')],
        },
        {
          id: 12,
          no: 2,
          status: 'DRAFT',
          comment: 'Нормативи 1С від 01.12.2026',
          created_at: '2026-12-01T10:00:00Z',
          approved_at: null,
          approved_by_name: '',
          created_by_name: '',
          yield_g: '1000.000',
          lines: [line(1, 'Борошно', '550')],
        },
      ],
    };
    mockApi(
      {
        ...product,
        current_version: {
          id: 12,
          no: 2,
          status: 'DRAFT',
          yield_g: '1000',
          created_at: '2026-12-01T10:00:00Z',
          approved_at: null,
          comment: 'Нормативи 1С від 01.12.2026',
        },
      },
      { '/recipe-versions/': versions },
    );
    open('/recipes/5/versions');
    expect(await screen.findByText('Що змінилося: v1 → v2')).toBeTruthy();
    expect(screen.getByText('прибрано')).toBeTruthy(); // sugar
    expect(screen.getByText('змінено')).toBeTruthy(); // flour 500 → 550
    expect(screen.getAllByText(/Нормативи 1С від 01.12.2026/).length).toBeGreaterThan(0);
  });
});
