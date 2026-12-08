import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { AuthContext, type Auth } from '../auth/useAuth';
import { renderPage } from '../test/render';
import { NutritionBulk } from './NutritionBulk';

afterEach(() => vi.restoreAllMocks());

const withPerms = (perms: string[]) =>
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
      <NutritionBulk />
    </AuthContext.Provider>,
  );

describe('NutritionBulk', () => {
  it('downloads the template, checks and uploads the filled-in file', async () => {
    const download = vi.spyOn(client, 'download').mockResolvedValue();
    const upload = vi
      .spyOn(client, 'upload')
      .mockResolvedValueOnce({
        rows: 3,
        updated: 2,
        unchanged: 0,
        issues: ['Рядок 4: невідомий алерген «Шоколад»'],
        dry_run: true,
      } as never)
      .mockResolvedValueOnce({ rows: 3, updated: 2, unchanged: 0, issues: [], dry_run: false } as never);
    withPerms(['view', 'ingredient.edit']);

    fireEvent.click(screen.getByRole('button', { name: 'Шаблон: лише незаповнена сировина' }));
    expect(download).toHaveBeenCalledWith('/ingredients/nutrition-template/?missing=1', 'kbzhv.xlsx');

    const file = new File(['x'], 'kbzhv.xlsx');
    fireEvent.change(screen.getByLabelText('Заповнений шаблон'), { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: 'Перевірити' }));
    expect(await screen.findByText('Рядок 4: невідомий алерген «Шоколад»')).toBeInTheDocument();
    expect(upload.mock.calls[0][0]).toBe('/ingredients/nutrition-import/?dry_run=1');
    expect(screen.getByText(/Перевірка, нічого не збережено/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Завантажити' }));
    expect(await screen.findByText('Рядків: 3, змінено: 2, без змін: 0, з помилками: 0.')).toBeInTheDocument();
    expect(upload.mock.calls[1][0]).toBe('/ingredients/nutrition-import/');
  });

  it('shows what is missing, offers the template with suggestions and fills solids from the workbook', async () => {
    vi.spyOn(client, 'api').mockResolvedValue({
      raw_total: 1600,
      used: 420,
      used_missing_kbzhv: 400,
      used_missing_dry: 410,
      used_missing_declaration: 415,
      used_missing_with_typical: 150,
      unused_missing: 1180,
    } as never);
    const download = vi.spyOn(client, 'download').mockResolvedValue();
    const upload = vi.spyOn(client, 'upload').mockResolvedValue({
      names: 2,
      matched: 1,
      updated: 1,
      dry_run: true,
      rows: [
        {
          name: 'Мука пшеничная в/с',
          target_id: 5,
          target: 'Борошно пшеничне вищого гатунку',
          score: 1,
          dry: '85.5',
          fat: null,
          sugar: null,
          filled: ['dry_matter_pct'],
          note: '',
        },
        {
          name: 'Кефир',
          target_id: null,
          target: '',
          score: 0,
          dry: null,
          fat: null,
          sugar: null,
          filled: [],
          note: 'у файлі різні значення',
        },
      ],
    } as never);
    withPerms(['view', 'ingredient.edit']);
    expect(await screen.findByText(/У рецептурах — 420 позицій сировини з 1600/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Шаблон: сировина з рецептур + типові значення' }));
    expect(download).toHaveBeenCalledWith('/ingredients/nutrition-template/?missing=1&used=1&suggest=1', 'kbzhv.xlsx');

    fireEvent.change(screen.getByLabelText('Файл технолога'), { target: { files: [new File(['x'], 'book.xlsx')] } });
    fireEvent.click(screen.getByRole('button', { name: 'Показати, що заповниться' }));
    expect(await screen.findByText('Борошно пшеничне вищого гатунку')).toBeInTheDocument();
    expect(upload.mock.calls[0][0]).toBe('/ingredients/solids-from-workbook/?dry_run=1');
    expect(screen.getByText('у файлі різні значення')).toBeInTheDocument();
  });

  it('only offers the template without the edit permission', () => {
    withPerms(['view']);
    expect(screen.getByRole('button', { name: 'Шаблон: уся сировина' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Завантажити' })).not.toBeInTheDocument();
  });
});
