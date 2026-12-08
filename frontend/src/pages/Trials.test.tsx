import { fireEvent, screen, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { AuthContext, type Auth } from '../auth/useAuth';
import { renderPage } from '../test/render';
import Trials from './Trials';

afterEach(() => vi.restoreAllMocks());

const withPerms = (ui: ReactElement, perms: string[]) =>
  renderPage(
    <AuthContext.Provider
      value={
        {
          me: null,
          loading: false,
          can: (p) => perms.includes(p),
          login: async () => {},
          loginGoogle: async () => {},
          logout: () => {},
        } as Auth
      }
    >
      {ui}
    </AuthContext.Provider>,
  );

const recipes = { count: 1, results: [{ id: 5, name: 'Печиво пісочне' }] };

const scenario = {
  id: 9,
  recipe: 5,
  recipe_name: 'Печиво пісочне',
  name: 'Печиво — проробка',
  status: 'OPEN',
  status_title: 'У роботі',
  yield_g: '1000',
  comment: '',
  updated_at: '2026-12-05T10:00:00Z',
  suppliers: [],
  lines: [
    {
      id: 1,
      pos: 1,
      type: 'RAW',
      ingredient: 1,
      semi: null,
      name: 'Борошно',
      qty: '600',
      unit: 'g',
      waste_pct: null,
      price: null,
    },
  ],
};

const compare = {
  scenario: 9,
  base: { cost_per_kg: '36.00', yield_g: '1000' },
  scenario_totals: { cost_per_kg: '43.33', yield_g: '900' },
  cost_change_pct: '20.37',
  complete: true,
  suppliers: [],
  lines: [
    {
      type: 'RAW',
      name: 'Борошно',
      qty_before: '600',
      qty_after: '600',
      unit: 'g',
      cost_before: '24',
      cost_after: '30',
      changed: true,
    },
  ],
};

describe('Trials', () => {
  it('edits a scenario, compares it and creates a write-off act', async () => {
    vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
      if (path.endsWith('/supplier-options/')) return [] as never;
      if (path === '/scenarios/') return { count: 1, results: [scenario] } as never;
      if (path === '/scenarios/9/') return scenario as never;
      if (path === '/scenarios/9/compare/') return compare as never;
      if (path === '/writeoffs/')
        return {
          count: 1,
          results: [
            { id: 3, number: '', date: '2026-12-05', recipe_name: 'Печиво пісочне', batch_g: '5000', status: 'DRAFT' },
          ],
        } as never;
      return recipes as never;
    });
    const patch = vi.spyOn(client, 'patch').mockResolvedValue(scenario as never);
    const post = vi.spyOn(client, 'post').mockResolvedValue({ id: 4, number: 'СП-2026-00001' } as never);
    withPerms(<Trials />, ['view.lab', 'trial.edit']);

    fireEvent.click(await screen.findByRole('button', { name: 'Печиво — проробка' }));
    expect(await screen.findByText('Порівняння з чинною рецептурою')).toBeInTheDocument();
    expect(screen.getByText('▲ 20,4 %')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Ціна: Борошно'), { target: { value: '50,5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Зберегти й порівняти' }));
    await vi.waitFor(() => expect(patch).toHaveBeenCalled());
    expect(patch.mock.calls[0][1]).toMatchObject({ lines: [{ ingredient: 1, qty: '600', price: '50.5' }] });

    fireEvent.change(screen.getByLabelText('Заміс, кг'), { target: { value: '2,5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Створити акт' }));
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/writeoffs/', { scenario: 9, batch_g: '2500' }));

    fireEvent.click(screen.getByRole('button', { name: 'Провести' }));
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/writeoffs/3/post/'));
  });

  it('adds raw materials and semi-finished products to a trial', async () => {
    vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
      if (path.endsWith('/supplier-options/')) return [] as never;
      if (path === '/scenarios/') return { count: 1, results: [scenario] } as never;
      if (path === '/scenarios/9/') return scenario as never;
      if (path === '/scenarios/9/compare/') return compare as never;
      if (path.startsWith('/ingredients/'))
        return {
          count: 2,
          results: [
            { id: 1, name: 'Борошно', kind: 'RAW', unit: 'kg', current_price: '30', other_names: [] },
            { id: 7, name: 'Какао-порошок', kind: 'RAW', unit: 'kg', current_price: '320.5', other_names: [] },
          ],
        } as never;
      if (path.startsWith('/recipes/') && path.includes('kind=SEMI'))
        return {
          count: 2,
          results: [
            { id: 5, name: 'Печиво пісочне' },
            { id: 8, name: 'Крем какао' },
          ],
        } as never;
      return { count: 0, results: [] } as never;
    });
    const patch = vi.spyOn(client, 'patch').mockResolvedValue(scenario as never);
    withPerms(<Trials />, ['view.lab', 'trial.edit']);
    fireEvent.click(await screen.findByRole('button', { name: 'Печиво — проробка' }));
    // the picker opens from a button, lists items without typing and adds several at once
    fireEvent.click((await screen.findAllByRole('button', { name: 'Додати складник' }))[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Додати складники' });
    expect(await within(dialog).findByRole('checkbox', { name: /Борошно/ })).toBeDisabled(); // already in the trial
    expect(within(dialog).queryByRole('checkbox', { name: /Печиво пісочне/ })).not.toBeInTheDocument(); // itself
    fireEvent.click(within(dialog).getByRole('checkbox', { name: /Какао-порошок/ }));
    fireEvent.click(within(dialog).getByRole('checkbox', { name: /Крем какао/ }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Додати (2)' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Кількість: Какао-порошок'), { target: { value: '25,5' } });
    fireEvent.change(screen.getByLabelText('Кількість: Крем какао'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: 'Зберегти й порівняти' }));
    await vi.waitFor(() => expect(patch).toHaveBeenCalled());
    expect(patch.mock.calls[0][1]).toMatchObject({
      lines: [
        { ingredient: 1, qty: '600' },
        { pos: 2, type: 'RAW', ingredient: 7, semi: null, qty: '25.5', unit: 'g' },
        { pos: 3, type: 'SEMI', ingredient: null, semi: 8, qty: '100', unit: 'g' },
      ],
    });
  });

  it('removes a line with undo and asks before deleting the trial', async () => {
    const two = {
      ...scenario,
      lines: [...scenario.lines, { ...scenario.lines[0], id: 2, pos: 2, ingredient: 3, name: 'Цукор', qty: '200' }],
    };
    vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
      if (path.endsWith('/supplier-options/')) return [] as never;
      if (path === '/scenarios/') return { count: 1, results: [two] } as never;
      if (path === '/scenarios/9/') return two as never;
      if (path === '/scenarios/9/compare/') return compare as never;
      return { count: 0, results: [] } as never;
    });
    const patch = vi.spyOn(client, 'patch').mockResolvedValue(two as never);
    const del = vi.spyOn(client, 'del').mockResolvedValue(undefined as never);
    withPerms(<Trials />, ['view.lab', 'trial.edit']);
    fireEvent.click(await screen.findByRole('button', { name: 'Печиво — проробка' }));
    const save = await screen.findByRole('button', { name: 'Зберегти й порівняти' });
    expect(save).toBeDisabled(); // nothing changed yet

    fireEvent.click(screen.getByRole('button', { name: 'Прибрати: Цукор' }));
    expect(screen.getByText('буде прибрано')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Повернути: Цукор' }));
    expect(screen.queryByText('буде прибрано')).not.toBeInTheDocument();
    expect(save).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Прибрати: Борошно' }));
    fireEvent.click(save);
    await vi.waitFor(() => expect(patch).toHaveBeenCalled());
    expect(patch.mock.calls[0][1]).toMatchObject({ lines: [{ ingredient: 3, qty: '200' }] });

    fireEvent.click(screen.getByRole('button', { name: 'Видалити проробку' }));
    const confirm = await screen.findByRole('dialog', { name: 'Видалити проробку?' });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Скасувати' }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Видалити проробку' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Видалити' }));
    await vi.waitFor(() => expect(del).toHaveBeenCalledWith('/scenarios/9/'));
  });

  it('creates a trial for another cake diameter', async () => {
    vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
      if (path.endsWith('/supplier-options/')) return [] as never;
      if (path === '/scenarios/' || path === '/writeoffs/') return { count: 0, results: [] } as never;
      if (path === '/scenarios/10/') return { ...scenario, id: 10 } as never;
      if (path === '/scenarios/10/compare/') return compare as never;
      return recipes as never;
    });
    const post = vi.spyOn(client, 'post').mockResolvedValue({ ...scenario, id: 10 } as never);
    withPerms(<Trials />, ['view.lab', 'trial.edit']);
    fireEvent.click(await screen.findByRole('button', { name: 'Нова проробка' }));
    fireEvent.change(screen.getByLabelText('Діаметр зараз, см'), { target: { value: '18' } });
    fireEvent.change(screen.getByLabelText('Новий діаметр, см'), { target: { value: '15,5' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Печиво пісочне' }));
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/scenarios/', { recipe: 5, diameter_from: '18', diameter_to: '15.5' }),
    );
  });

  it('is read-only without the trial.edit permission', async () => {
    vi.spyOn(client, 'api').mockResolvedValue({ count: 0, results: [] } as never);
    withPerms(<Trials />, ['view.lab']);
    expect(await screen.findByText('Проробок ще немає')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Нова проробка' })).not.toBeInTheDocument();
  });
});
