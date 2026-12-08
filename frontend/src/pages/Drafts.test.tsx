import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { AuthContext, type Auth } from '../auth/useAuth';
import { renderPage } from '../test/render';
import Drafts from './Drafts';

afterEach(() => vi.restoreAllMocks());

const summary = {
  total: 3,
  ready: 1,
  with_issues: 2,
  reasons: [{ code: 'price_missing', text: 'немає ціни', count: 2 }],
};
const rows = {
  count: 2,
  next: null,
  previous: null,
  results: [
    {
      version: 11,
      recipe: 1,
      name: 'Торт Наполеон',
      kind: 'PRODUCT',
      no: 1,
      comment: 'Нормативи 1С',
      created_at: null,
      ready: true,
      issues: [],
      issue_count: 0,
    },
    {
      version: 12,
      recipe: 2,
      name: 'Крем',
      kind: 'SEMI',
      no: 1,
      comment: '',
      created_at: null,
      ready: false,
      issues: ['рядок 1: немає ціни'],
      issue_count: 1,
    },
  ],
};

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
      <Drafts />
    </AuthContext.Provider>,
  );

describe('Drafts review', () => {
  it('shows ready drafts and approves the selected ones', async () => {
    vi.spyOn(client, 'api').mockImplementation(((path: string) =>
      Promise.resolve(path.includes('summary') ? summary : rows)) as never);
    const post = vi.spyOn(client, 'post').mockResolvedValue({ approved: 1, skipped: [] } as never);
    withPerms(['view', 'recipe.approve']);
    expect(await screen.findByText('Торт Наполеон')).toBeInTheDocument();
    expect(screen.getByText('рядок 1: немає ціни')).toBeInTheDocument();
    expect(screen.getByLabelText('Вибрати «Крем»')).toBeDisabled();
    fireEvent.click(screen.getByLabelText('Вибрати «Торт Наполеон»'));
    fireEvent.click(screen.getByRole('button', { name: 'Затвердити вибрані (1)' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/recipe-versions/approve-drafts/', { versions: [11] }));

    vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.click(screen.getByRole('button', { name: 'Затвердити всі готові (1)' }));
    await waitFor(() => expect(post).toHaveBeenLastCalledWith('/recipe-versions/approve-drafts/', {}));
  });

  it('hides approval from a technologist without the right', async () => {
    vi.spyOn(client, 'api').mockImplementation(((path: string) =>
      Promise.resolve(path.includes('summary') ? summary : rows)) as never);
    withPerms(['view']);
    expect(await screen.findByText('Торт Наполеон')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Затвердити/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Вибрати «Торт Наполеон»')).not.toBeInTheDocument();
  });
});
