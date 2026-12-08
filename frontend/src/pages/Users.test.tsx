import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import type { Me } from '../api/types';
import { AuthContext, type Auth } from '../auth/useAuth';
import { renderPage } from '../test/render';
import Users from './Users';

afterEach(() => vi.restoreAllMocks());

const olena = {
  id: 2,
  username: 'olena',
  last_name: 'Коваль',
  first_name: 'Олена',
  patronymic: '',
  full_name: 'Коваль Олена',
  email: 'olena@cake.ua',
  phone: '',
  position: 'Технолог',
  language: 'uk',
  theme: 'system',
  email_notifications: true,
  avatar_url: null,
  role: 'TECHNOLOGIST',
  role_name: 'Технолог',
  is_active: true,
  last_login: null,
  date_joined: '2026-12-01T10:00:00Z',
};
const dictionaries = {
  allergens: {},
  units: {},
  item_kinds: {},
  roles: { ADMIN: 'Адміністратор', TECHNOLOGIST: 'Технолог' },
};

function routes(path: string) {
  if (path.startsWith('/dictionaries/')) return Promise.resolve(dictionaries);
  return Promise.resolve({ count: 1, next: null, previous: null, results: [olena] });
}

function renderUsers() {
  const auth: Auth = {
    me: { id: 1 } as Me,
    loading: false,
    can: () => true,
    login: vi.fn(),
    loginGoogle: vi.fn(),
    logout: vi.fn(),
  };
  return renderPage(
    <AuthContext.Provider value={auth}>
      <Users />
    </AuthContext.Provider>,
  );
}

describe('Users (administrator)', () => {
  it('lists users and changes a role', async () => {
    const api = vi.spyOn(client, 'api').mockImplementation(((p: string) => routes(p)) as never);
    const patch = vi.spyOn(client, 'patch').mockResolvedValue({ ...olena, role: 'ADMIN' } as never);
    renderUsers();
    expect(await screen.findByText('Коваль Олена')).toBeInTheDocument();
    expect(screen.getByText('olena · Технолог')).toBeInTheDocument();
    expect(screen.getByText('ще не входив')).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith(expect.stringContaining('is_active=true'));

    fireEvent.click(screen.getByRole('button', { name: 'Змінити' }));
    const role = await screen.findByLabelText('Роль', { selector: 'select:not([aria-label])' });
    await waitFor(() => expect(screen.getAllByRole('option', { name: 'Адміністратор' }).length).toBeGreaterThan(0));
    await userEvent.selectOptions(role, 'ADMIN');
    fireEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/users/2/', expect.objectContaining({ role: 'ADMIN', username: 'olena' })),
    );
  });

  it('requires a valid starting password for a new user', async () => {
    vi.spyOn(client, 'api').mockImplementation(((p: string) => routes(p)) as never);
    const post = vi.spyOn(client, 'post').mockResolvedValue(olena as never);
    renderUsers();
    fireEvent.click(await screen.findByRole('button', { name: /Новий користувач/ }));
    await userEvent.type(screen.getByLabelText("Ім'я"), 'Іван');
    await userEvent.type(screen.getByLabelText('Логін'), 'ivan');
    await userEvent.type(screen.getByLabelText('Початковий пароль'), '1234');
    fireEvent.click(screen.getByRole('button', { name: 'Створити' }));
    expect(await screen.findByText('Мінімум 8 символів')).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    await userEvent.clear(screen.getByLabelText('Початковий пароль'));
    await userEvent.type(screen.getByLabelText('Початковий пароль'), 'Tort-Napoleon-7');
    fireEvent.click(screen.getByRole('button', { name: 'Створити' }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        '/users/',
        expect.objectContaining({ username: 'ivan', first_name: 'Іван', password: 'Tort-Napoleon-7' }),
      ),
    );
  });
});
