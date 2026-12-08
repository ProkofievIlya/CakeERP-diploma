import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { AuthContext, type Auth } from '../auth/useAuth';
import { renderPage } from '../test/render';
import Overview from './Overview';

afterEach(() => vi.restoreAllMocks());

const auth = (perms: string[]): Auth => ({
  me: { username: 'kate', first_name: 'Катя', role_name: 'Головний технолог' } as Auth['me'],
  loading: false,
  can: (p) => perms.includes(p),
  login: async () => {},
  loginGoogle: async () => {},
  logout: () => {},
});

function mockApi(changes: () => unknown) {
  vi.spyOn(client, 'api').mockImplementation(async (path: string) => {
    if (path.startsWith('/counters/')) return { unread: 2, no_price: 3, no_nutrition: 0, pending_versions: 1 } as never;
    if (path.startsWith('/analytics/changes/')) return changes() as never;
    if (path.startsWith('/health/')) return { postgres: 'ok' } as never;
    if (path.startsWith('/recipes/margin-risk/'))
      return [{ level: 'LOSS' }, { level: 'RISK' }, { level: 'RISK' }, { level: 'OK' }] as never;
    return { count: 12, results: [] } as never;
  });
}

const render = (perms: string[]) =>
  renderPage(
    <AuthContext.Provider value={auth(perms)}>
      <Overview />
    </AuthContext.Provider>,
  );

describe('Overview', () => {
  it('shows the technologist counters and the price changes', async () => {
    mockApi(() => ({
      prices: [
        {
          ingredient_id: 1,
          ingredient: 'Масло вершкове',
          first_price: '200.00',
          last_price: '230.00',
          change_pct: '15.0',
        },
      ],
    }));
    render(['view', 'view.prices', 'reports']);
    expect(await screen.findByText('Масло вершкове')).toBeInTheDocument();
    expect(screen.getByText('▲ 15 %')).toBeInTheDocument();
    expect(await screen.findByText('собівартість буде неповною')).toBeInTheDocument();
    expect(screen.getByText('усе заповнено')).toBeInTheDocument();
    expect(screen.getByText('версії чекають на рішення')).toBeInTheDocument();
    expect(await screen.findByText('Збиткові вироби')).toBeInTheDocument();
    expect(screen.getByText('ще 2 — при подорожчанні сировини на 10 %')).toBeInTheDocument();
  });

  it('reports a failed analytics request instead of "no changes"', async () => {
    mockApi(() => {
      throw new Error('Аналітична база недоступна');
    });
    render(['view', 'view.prices', 'reports']);
    expect(await screen.findByText(/Не вдалося завантажити зміни цін/)).toBeInTheDocument();
    expect(screen.queryByText('Ціни за 30 днів не змінювались')).not.toBeInTheDocument();
  });

  it('hides prices from the production line', async () => {
    mockApi(() => ({ prices: [] }));
    render(['view']);
    expect(await screen.findByText('Сировина без харчової цінності')).toBeInTheDocument();
    expect(screen.queryByText('Сировина без ціни')).not.toBeInTheDocument();
    expect(screen.queryByText('Збиткові вироби')).not.toBeInTheDocument();
    expect(screen.queryByText('Калькуляції')).not.toBeInTheDocument();
    expect(screen.getByText(/у картці — техкарта, робоча рецептура, ТІ й етикетка/)).toBeInTheDocument();
    expect(screen.queryByText('Зіставлення з 1С')).not.toBeInTheDocument();
  });
});
