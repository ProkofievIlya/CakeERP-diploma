import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import type { Me } from '../api/types';
import { AuthContext, type Auth } from '../auth/useAuth';
import { renderPage } from '../test/render';
import Profile from './Profile';

afterEach(() => vi.restoreAllMocks());

const me = {
  id: 1,
  username: 'tech',
  last_name: 'Шевченко',
  first_name: 'Олена',
  patronymic: '',
  full_name: 'Шевченко Олена',
  email: '',
  phone: '',
  position: '',
  language: 'uk',
  theme: 'system',
  email_notifications: true,
  avatar_url: null,
  role: 'TECHNOLOGIST',
  role_name: 'Технолог',
  permissions: ['view'],
} as Me;

function renderProfile() {
  const auth: Auth = { me, loading: false, can: () => true, login: vi.fn(), loginGoogle: vi.fn(), logout: vi.fn() };
  return renderPage(
    <AuthContext.Provider value={auth}>
      <Profile />
    </AuthContext.Provider>,
  );
}

describe('My profile', () => {
  it('saves personal details and shows server field errors', async () => {
    const patch = vi
      .spyOn(client, 'patch')
      .mockRejectedValue(new client.ApiError(400, { email: ['Цей email уже має інший користувач.'] }));
    renderProfile();
    expect(screen.getByRole('heading', { name: 'Шевченко Олена' })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Email'), 'taken@cake.ua');
    await userEvent.type(screen.getByLabelText('Посада'), 'Технолог цеху');
    await userEvent.click(screen.getAllByRole('button', { name: 'Зберегти' })[0]);
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith(
        '/me/',
        expect.objectContaining({ email: 'taken@cake.ua', position: 'Технолог цеху' }),
      ),
    );
    expect(await screen.findByText('Цей email уже має інший користувач.')).toBeInTheDocument();
  });

  it('checks the password repeat before sending', async () => {
    const post = vi.spyOn(client, 'post').mockResolvedValue(null as never);
    renderProfile();
    await userEvent.type(screen.getByLabelText('Поточний пароль'), 'old-pass-1');
    await userEvent.type(screen.getByLabelText('Новий пароль'), 'Tort-Napoleon-7');
    await userEvent.type(screen.getByLabelText('Повторіть новий пароль'), 'Tort-Napoleon-8');
    await userEvent.click(screen.getByRole('button', { name: 'Змінити пароль' }));
    expect(await screen.findByText('Паролі не збігаються')).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    await userEvent.clear(screen.getByLabelText('Повторіть новий пароль'));
    await userEvent.type(screen.getByLabelText('Повторіть новий пароль'), 'Tort-Napoleon-7');
    await userEvent.click(screen.getByRole('button', { name: 'Змінити пароль' }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/me/password/', {
        old_password: 'old-pass-1',
        new_password: 'Tort-Napoleon-7',
      }),
    );
  });
});
