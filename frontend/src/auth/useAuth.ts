import { createContext, useContext } from 'react';
import type { Me } from '../api/types';

export interface Auth {
  me: Me | null;
  loading: boolean;
  can: (perm: string) => boolean;
  login: (username: string, password: string, otp?: string) => Promise<void>;
  /** Sign-in with the ID token from the Google button. */
  loginGoogle: (credential: string) => Promise<void>;
  logout: () => void;
}

export const AuthContext = createContext<Auth | null>(null);

export function useAuth(): Auth {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth outside AuthProvider');
  return ctx;
}
