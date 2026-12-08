import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { AuthContext, type Auth } from '../auth/useAuth';
import { matches } from '../lib/search';
import { CommandPalette } from './CommandPalette';

const auth = (perms: string[]): Auth => ({
  me: null,
  loading: false,
  can: (p) => perms.includes(p),
  login: async () => {},
  loginGoogle: async () => {},
  logout: () => {},
});

function setup(perms: string[]) {
  const onClose = vi.fn();
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <AuthContext.Provider value={auth(perms)}>
        <MemoryRouter>
          <CommandPalette onClose={onClose} />
          <Routes>
            <Route path="*" element={null} />
            <Route path="/ingredients" element={<p>відкрито сировину</p>} />
            <Route path="/recipes/:id" element={<p>відкрито рецептуру</p>} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
  return { onClose, input: screen.getByRole('combobox') };
}

describe('matches', () => {
  it('needs every word, any order, apostrophe variants are equal', () => {
    expect(matches('Робочі рецептури', 'рецепт роб')).toBe(true);
    expect(matches('Обʼєкт', "об'єкт")).toBe(true);
    expect(matches('Сировина і пакування', 'етикет')).toBe(false);
  });
});

afterEach(() => vi.restoreAllMocks());

describe('CommandPalette', () => {
  it('finds a recipe by its name and opens its card', async () => {
    const api = vi.spyOn(client, 'api').mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [{ id: 7, name: 'Торт Наполеон', kind: 'PRODUCT' }],
    });
    const { input } = setup(['view']);
    fireEvent.change(input, { target: { value: 'наполеон' } });
    const option = await screen.findByRole('option', { name: /Торт Наполеон/ });
    expect(api).toHaveBeenCalledWith('/recipes/?search=%D0%BD%D0%B0%D0%BF%D0%BE%D0%BB%D0%B5%D0%BE%D0%BD&page_size=7');
    fireEvent.click(option);
    expect(screen.getByText('відкрито рецептуру')).toBeInTheDocument();
  });

  it('offers only sections the role may open', () => {
    setup(['view', 'integration']);
    expect(screen.getByText('Рецептури')).toBeInTheDocument();
    expect(screen.getByText('Обмін з 1С')).toBeInTheDocument();
    expect(screen.queryByText('Калькуляції')).not.toBeInTheDocument(); // no view.prices
    expect(screen.queryByText('Журнал дій')).not.toBeInTheDocument(); // no audit.view
  });

  it('finds section tabs and pages outside the menu by their own names', () => {
    setup(['view', 'integration', 'view.prices', 'ingredient.edit', 'reports', 'audit.view']);
    for (const name of ['Зіставлення з 1С', 'Розбір чернеток', 'Журнал дій', 'Динаміка цін']) {
      expect(screen.getByText(name)).toBeInTheDocument();
    }
  });

  it('filters by the query and opens the chosen item with Enter', () => {
    const { onClose, input } = setup(['view']);
    fireEvent.change(input, { target: { value: 'сиров пакув' } });
    expect(screen.getAllByRole('option')).toHaveLength(1);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onClose).toHaveBeenCalled();
    expect(screen.getByText('відкрито сировину')).toBeInTheDocument();
  });

  it('says when nothing is found and closes on Escape', async () => {
    vi.spyOn(client, 'api').mockResolvedValue({ count: 0, next: null, previous: null, results: [] });
    const { onClose, input } = setup(['view']);
    fireEvent.change(input, { target: { value: 'абракадабра' } });
    expect(await screen.findByText('Нічого не знайдено')).toBeInTheDocument();
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });
});
