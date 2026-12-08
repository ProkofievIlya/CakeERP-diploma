import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { renderPage } from '../test/render';
import Matching from './Matching';

afterEach(() => vi.restoreAllMocks());

const page = {
  count: 2,
  results: [
    {
      id: 7,
      name: 'Борошно пшен.',
      kind: 'RAW',
      unit: 'kg',
      used_in: 12,
      candidates: [
        { id: 70, name: 'Борошно пшеничне в/г', group_1c: 'Сировина Цех1', code_1c: '00-1', score: 0.86 },
        { id: 71, name: 'Борошно житнє', group_1c: '', code_1c: '', score: 0.5 },
      ],
    },
    { id: 8, name: 'Посипка', kind: 'RAW', unit: 'kg', used_in: 1, candidates: [] },
  ],
};

describe('Matching with 1C', () => {
  it('suggests 1C records and links the chosen one', async () => {
    vi.spyOn(client, 'api').mockResolvedValue(page as never);
    const post = vi.spyOn(client, 'post').mockResolvedValue({ id: 71, name: 'Борошно житнє' } as never);
    renderPage(<Matching />);
    expect(await screen.findByText('Борошно пшен.')).toBeInTheDocument();
    expect(screen.getByText('86%')).toBeInTheDocument();
    expect(screen.getByText('без зіставлення: 2')).toBeInTheDocument();
    // no suggestions: the search in 1C is open at once
    expect(screen.getByPlaceholderText('Пошук у довіднику 1С: назва або код')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText(/Борошно житнє/));
    fireEvent.click(screen.getAllByRole('button', { name: 'Прив’язати' })[0]);
    await waitFor(() => expect(post).toHaveBeenCalledWith('/integration/1c/link/', { ingredient: 7, target: 71 }));
  });

  it('accepts sure suggestions of the page in one go and matches recipes too', async () => {
    const sure = {
      count: 1,
      results: [
        {
          id: 9,
          name: 'Крем заварной',
          kind: 'SEMI',
          unit: '',
          used_in: 3,
          candidates: [{ id: 90, name: 'Крем заварний', group_1c: 'Напівфабрикат', code_1c: '', score: 0.95 }],
        },
      ],
    };
    const api = vi.spyOn(client, 'api').mockResolvedValue(sure as never);
    const post = vi.spyOn(client, 'post').mockResolvedValue({ linked: 1, remarks: [] } as never);
    renderPage(<Matching />);
    fireEvent.click(screen.getByRole('tab', { name: 'Рецептури з файлу технолога' }));
    await waitFor(() => expect(api).toHaveBeenLastCalledWith('/integration/1c/unmatched/?type=recipe&page=1'));
    fireEvent.click(await screen.findByRole('button', { name: 'Прийняти впевнені підказки на сторінці (1)' }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/integration/1c/link-bulk/', {
        entity: 'recipe',
        pairs: [{ record: 9, target: 90 }],
      }),
    );
  });

  it('says when everything is matched', async () => {
    vi.spyOn(client, 'api').mockResolvedValue({ count: 0, results: [] } as never);
    renderPage(<Matching />);
    expect(await screen.findByText('Усі складові зіставлено з 1С')).toBeInTheDocument();
  });
});
