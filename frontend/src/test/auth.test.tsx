import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../api/client';
import type { Auth } from '../auth/useAuth';
import { AuthContext } from '../auth/useAuth';
import { Can, RequirePerm } from '../auth/RequirePerm';
import Login from '../pages/Login';

function withAuth(ui: React.ReactNode, auth: Partial<Auth>) {
  const value: Auth = {
    me: null,
    loading: false,
    can: () => false,
    login: vi.fn(),
    loginGoogle: vi.fn(),
    logout: vi.fn(),
    ...auth,
  };
  return render(<AuthContext.Provider value={value}>{ui}</AuthContext.Provider>);
}

describe('permissions', () => {
  it('RequirePerm hides the page without the permission', () => {
    withAuth(<RequirePerm perm="audit.view">секрет</RequirePerm>, { can: () => false });
    expect(screen.getByText('Немає доступу')).toBeInTheDocument();
    expect(screen.queryByText('секрет')).toBeNull();
  });
  it('Can renders children only with the permission', () => {
    withAuth(<Can perm="ingredient.edit">кнопка</Can>, { can: (p) => p === 'ingredient.edit' });
    expect(screen.getByText('кнопка')).toBeInTheDocument();
  });
});

describe('Login', () => {
  it('validates and calls login', async () => {
    const login = vi.fn().mockResolvedValue(undefined);
    withAuth(<Login />, { login });
    await userEvent.click(screen.getByRole('button', { name: 'Увійти' }));
    expect(await screen.findByText('Введіть логін')).toBeInTheDocument();
    expect(login).not.toHaveBeenCalled();
    await userEvent.type(screen.getByLabelText('Логін'), 'admin');
    await userEvent.type(screen.getByLabelText('Пароль'), 'secret');
    await userEvent.click(screen.getByRole('button', { name: 'Увійти' }));
    expect(login).toHaveBeenCalledWith('admin', 'secret', undefined);
  });
  it('asks for the authenticator code when the server needs it', async () => {
    const login = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(400, { otp: ['Введіть код із застосунку-автентифікатора.'] }))
      .mockResolvedValue(undefined);
    withAuth(<Login />, { login });
    await userEvent.type(screen.getByLabelText('Логін'), 'admin');
    await userEvent.type(screen.getByLabelText('Пароль'), 'secret');
    await userEvent.click(screen.getByRole('button', { name: 'Увійти' }));
    const code = await screen.findByLabelText('Код із застосунку-автентифікатора');
    await userEvent.type(code, '12 34-56');
    await userEvent.click(screen.getByRole('button', { name: 'Увійти' }));
    expect(login).toHaveBeenLastCalledWith('admin', 'secret', '123456');
  });
});

describe('Login: other ways to sign in', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.google;
  });

  it('links to the password reset form and hides Google without a Client ID', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ google_client_id: null, password_reset_url: '/api/account/password-reset/' }),
      }),
    );
    withAuth(<Login />, {});
    expect(screen.getByRole('link', { name: 'Забули пароль?' })).toHaveAttribute(
      'href',
      '/api/account/password-reset/',
    );
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/auth/options/'));
    expect(screen.queryByTestId('google-button')).toBeNull();
  });

  it('shows the Google button and signs in with its token', async () => {
    let callback: (r: { credential: string }) => void = () => {};
    const renderButton = vi.fn();
    window.google = {
      accounts: {
        id: {
          initialize: (o) => {
            callback = o.callback;
          },
          renderButton,
        },
      },
    };
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ google_client_id: 'cid.apps.googleusercontent.com', password_reset_url: '/r/' }),
      }),
    );
    const loginGoogle = vi.fn().mockResolvedValue(undefined);
    withAuth(<Login />, { loginGoogle });
    expect(await screen.findByTestId('google-button')).toBeInTheDocument();
    await vi.waitFor(() => expect(renderButton).toHaveBeenCalled());
    callback({ credential: 'id-token' });
    expect(loginGoogle).toHaveBeenCalledWith('id-token');
  });
});
