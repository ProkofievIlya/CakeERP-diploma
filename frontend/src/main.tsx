import { StrictMode, useEffect, useRef } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { ApiError } from './api/client';
import { AuthProvider } from './auth/AuthContext';
import { ToastProvider } from './components/Toasts';
import App from './App';
import '@fontsource-variable/inter';
import { useLang } from './lib/i18n';
import { applyTheme } from './lib/theme';
import './styles.css';

applyTheme();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      // no retries for client errors (403/404/400), up to 2 for network/server errors and the rate limit (429)
      retry: (n, e) => !(e instanceof ApiError && e.status < 500 && e.status !== 429) && n < 2,
      // after a 429 the limit needs a few seconds: 4 s, then 8 s; otherwise the usual 1 s, 2 s
      retryDelay: (n, e) => (e instanceof ApiError && e.status === 429 ? 4000 : 1000) * 2 ** n,
    },
  },
});

/**
 * Re-renders the whole app (no re-mount: typed-in forms survive) when the interface language changes, so plain
 * t() calls show the new language, and refetches server data: API messages come in the Accept-Language language.
 */
function LangRoot() {
  const lang = useLang();
  const prev = useRef(lang);
  useEffect(() => {
    if (prev.current === lang) return;
    prev.current = lang;
    void queryClient.invalidateQueries();
  }, [lang]);
  return <App />;
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <ToastProvider>
          <AuthProvider>
            <LangRoot />
          </AuthProvider>
        </ToastProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
