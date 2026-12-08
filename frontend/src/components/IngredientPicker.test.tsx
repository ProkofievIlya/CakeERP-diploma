import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { renderPage } from '../test/render';
import { IngredientPicker } from './IngredientPicker';
import { readRecent } from './recentPicks';

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

const ingredients = {
  count: 2,
  results: [
    {
      id: 1,
      name: 'Какао-порошок алкалізований',
      kind: 'RAW',
      unit: 'kg',
      current_price: '320',
      other_names: ['Какао Barry'],
      category_name: 'Какао',
    },
    {
      id: 2,
      name: 'Коробка 20×20',
      kind: 'PACK',
      unit: 'pcs',
      current_price: null,
      other_names: [],
      category_name: null,
    },
  ],
};
const semis = { count: 1, results: [{ id: 8, name: 'Крем заварний', kind: 'SEMI', scope: 'LAB', other_names: [] }] };

describe('IngredientPicker', () => {
  it('filters by type, searches by synonym, picks several items with the keyboard and remembers them', async () => {
    const api = vi
      .spyOn(client, 'api')
      .mockImplementation(async (path: string) => (path.startsWith('/recipes/') ? semis : ingredients) as never);
    const onAdd = vi.fn();
    renderPage(<IngredientPicker existing={new Set(['i2'])} onAdd={onAdd} onClose={() => {}} />);

    expect(await screen.findByText('Крем заварний')).toBeInTheDocument();
    expect(screen.getByText('лабораторний')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /Коробка/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Додати' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Пакування' }));
    await waitFor(() => expect(api).toHaveBeenCalledWith(expect.stringContaining('kind=PACK')));

    fireEvent.click(screen.getByRole('button', { name: 'Усе' }));
    const search = screen.getByLabelText('Пошук складника');
    fireEvent.change(search, { target: { value: 'barry' } });
    await waitFor(() => expect(api).toHaveBeenCalledWith(expect.stringContaining('search=barry')));
    expect(await screen.findByText('також: Какао Barry')).toBeInTheDocument();

    fireEvent.keyDown(search, { key: 'Enter' }); // the first row
    fireEvent.click(screen.getByRole('checkbox', { name: /Крем заварний/ }));
    expect(screen.getByText('Обрано: 2')).toBeInTheDocument();
    fireEvent.keyDown(search, { key: 'Enter', ctrlKey: true });

    expect(onAdd).toHaveBeenCalledWith([
      { key: 'i1', type: 'RAW', ingredient: 1, semi: null, name: 'Какао-порошок алкалізований', unit: 'g' },
      { key: 's8', type: 'SEMI', ingredient: null, semi: 8, name: 'Крем заварний', unit: 'g' },
    ]);
    expect(readRecent().map((x) => x.key)).toEqual(['i1', 's8']);
  });

  it('offers recent items before anything is typed', async () => {
    localStorage.setItem(
      'cakeerp.recentPicks',
      JSON.stringify([{ key: 'i5', type: 'RAW', ingredient: 5, semi: null, name: 'Масло 82%', unit: 'g' }]),
    );
    vi.spyOn(client, 'api').mockResolvedValue({ count: 0, results: [] } as never);
    const onAdd = vi.fn();
    renderPage(<IngredientPicker existing={new Set()} onAdd={onAdd} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Масло 82%' }));
    fireEvent.click(screen.getByRole('button', { name: 'Додати (1)' }));
    expect(onAdd).toHaveBeenCalledWith([expect.objectContaining({ key: 'i5', name: 'Масло 82%' })]);
  });

  it('closes on Escape', async () => {
    vi.spyOn(client, 'api').mockResolvedValue({ count: 0, results: [] } as never);
    const onClose = vi.fn();
    renderPage(<IngredientPicker existing={new Set()} onAdd={() => {}} onClose={onClose} />);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });
});
