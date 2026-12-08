import { useCallback, useEffect, useMemo, useRef, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { login as apiLogin, loginWithGoogle, logout as apiLogout } from '../api/client';
import { useMe } from '../api/hooks';
import { syncPrefs } from './prefs';
import { AuthContext, type Auth } from './useAuth';

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const { data, isLoading } = useMe();
  const me = data ?? null;
  // once per signed-in user: apply the language and theme saved in the profile
  const synced = useRef<number | null>(null);
  useEffect(() => {
    if (!me || synced.current === me.id) return;
    synced.current = me.id;
    syncPrefs(me);
  }, [me]);
  const login = useCallback(
    async (u: string, p: string, otp?: string) => {
      await apiLogin(u, p, otp);
      await qc.invalidateQueries({ queryKey: ['me'] });
    },
    [qc],
  );
  const loginGoogle = useCallback(
    async (credential: string) => {
      await loginWithGoogle(credential);
      await qc.invalidateQueries({ queryKey: ['me'] });
    },
    [qc],
  );
  const logout = useCallback(() => {
    apiLogout();
    // qc.clear() would also drop the ['me'] query that useMe() observes: the observer keeps the old
    // cached user and the page stays signed in. So the user is set to null in place and only the
    // other queries (data of the previous user) are dropped.
    void qc.cancelQueries();
    qc.setQueryData(['me'], null);
    qc.removeQueries({ predicate: (q) => q.queryKey[0] !== 'me' });
  }, [qc]);
  const value = useMemo<Auth>(
    () => ({ me, loading: isLoading, can: (p) => !!me?.permissions.includes(p), login, loginGoogle, logout }),
    [me, isLoading, login, loginGoogle, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
