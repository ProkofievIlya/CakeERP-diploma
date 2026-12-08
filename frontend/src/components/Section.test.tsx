import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { AuthContext, type Auth } from '../auth/useAuth';
import { Moved, SectionIndex, SectionLayout } from './Section';

const auth = (perms: string[]): Auth => ({
  me: null,
  loading: false,
  can: (p) => perms.includes(p),
  login: async () => {},
  loginGoogle: async () => {},
  logout: () => {},
});

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

function open(path: string, perms: string[]) {
  render(
    <AuthContext.Provider value={auth(perms)}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/drafts" element={<Moved to="/integration/drafts" />} />
          <Route path="/integration" element={<SectionLayout path="/integration" />}>
            <Route
              index
              element={
                <SectionIndex path="/integration">
                  <h1>Обмін</h1>
                </SectionIndex>
              }
            />
            <Route path="matching" element={<Where />} />
            <Route path="drafts" element={<Where />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </AuthContext.Provider>,
  );
}

describe('Section', () => {
  it('an old bookmark keeps its filters on the new address', () => {
    open('/drafts?ready=true', ['view.prices']);
    expect(screen.getByTestId('where')).toHaveTextContent('/integration/drafts?ready=true');
  });

  it('shows the tabs the role may open', () => {
    open('/integration', ['integration', 'ingredient.edit', 'view.prices']);
    expect(screen.getByRole('heading', { name: 'Обмін' })).toBeInTheDocument();
    expect(screen.getAllByRole('link').map((a) => a.textContent)).toEqual([
      'Обмін з 1С',
      'Зіставлення з 1С',
      'Розбір чернеток',
    ]);
  });

  it('a role without the exchange goes to its first tab', () => {
    open('/integration', ['ingredient.edit', 'view.prices']);
    expect(screen.getByTestId('where')).toHaveTextContent('/integration/matching');
    expect(screen.queryByRole('link', { name: 'Обмін з 1С' })).not.toBeInTheDocument();
  });

  it('a role without any tab is told so', () => {
    open('/integration', ['view']);
    expect(screen.getByRole('heading', { name: 'Немає доступу' })).toBeInTheDocument();
  });
});
