import { lazy, Suspense } from 'react';
import { Route, Routes, useLocation } from 'react-router-dom';
import { RequirePerm } from './auth/RequirePerm';
import { useAuth } from './auth/useAuth';
import { ErrorBoundary } from './components/ErrorBoundary';
import { Moved, SectionIndex, SectionLayout } from './components/Section';
import { Shell } from './components/Shell';
import Ingredients from './pages/Ingredients';
import Login from './pages/Login';
import Notifications from './pages/Notifications';
import Overview from './pages/Overview';
import Recipes from './pages/Recipes';
import Soon from './pages/Soon';
import { t } from './lib/i18n';
import { MOVED } from './modules';

// rarely opened or heavy sections are loaded on demand (smaller first download)
const Analytics = lazy(() => import('./pages/Analytics'));
const Integration = lazy(() => import('./pages/Integration'));
const Matching = lazy(() => import('./pages/Matching'));
const Drafts = lazy(() => import('./pages/Drafts'));
const Costing = lazy(() => import('./pages/Costing'));
const Labels = lazy(() => import('./pages/Labels'));
const Trials = lazy(() => import('./pages/Trials'));
const Audit = lazy(() => import('./pages/Audit'));
const RecipeCard = lazy(() => import('./pages/RecipeCard'));
const Profile = lazy(() => import('./pages/Profile'));
const Users = lazy(() => import('./pages/Users'));
const Suppliers = lazy(() => import('./pages/Suppliers'));

export default function App() {
  const { me, loading } = useAuth();
  const { pathname } = useLocation();
  if (loading) return <div className="center">{t('Завантаження…')}</div>;
  if (!me) return <Login />;
  return (
    <Shell>
      <main key={pathname}>
        <ErrorBoundary key={pathname}>
          <Suspense fallback={<div className="muted">{t('Завантаження…')}</div>}>
            <Routes>
              <Route path="/" element={<Overview />} />
              <Route path="/ingredients" element={<SectionLayout path="/ingredients" />}>
                <Route
                  index
                  element={
                    <SectionIndex path="/ingredients">
                      <Ingredients />
                    </SectionIndex>
                  }
                />
                <Route
                  path="suppliers"
                  element={
                    <RequirePerm perm="view.prices">
                      <Suppliers />
                    </RequirePerm>
                  }
                />
              </Route>
              <Route path="/recipes" element={<Recipes />} />
              <Route path="/recipes/:id" element={<RecipeCard />} />
              <Route path="/recipes/:id/:tab" element={<RecipeCard />} />
              <Route
                path="/costing"
                element={
                  <RequirePerm perm="view.prices">
                    <Costing />
                  </RequirePerm>
                }
              />
              <Route
                path="/trials"
                element={
                  <RequirePerm perm="view.lab">
                    <Trials />
                  </RequirePerm>
                }
              />
              <Route path="/labels" element={<Labels />} />
              <Route path="/integration" element={<SectionLayout path="/integration" />}>
                <Route
                  index
                  element={
                    <SectionIndex path="/integration">
                      <Integration />
                    </SectionIndex>
                  }
                />
                <Route
                  path="matching"
                  element={
                    <RequirePerm perm="ingredient.edit">
                      <Matching />
                    </RequirePerm>
                  }
                />
                <Route
                  path="drafts"
                  element={
                    <RequirePerm perm="view.prices">
                      <Drafts />
                    </RequirePerm>
                  }
                />
              </Route>
              <Route path="/users" element={<SectionLayout path="/users" />}>
                <Route
                  index
                  element={
                    <SectionIndex path="/users">
                      <Users />
                    </SectionIndex>
                  }
                />
                <Route
                  path="audit"
                  element={
                    <RequirePerm perm="audit.view">
                      <Audit />
                    </RequirePerm>
                  }
                />
              </Route>
              {/* opened from the price widget of the desk and from Ctrl+K */}
              <Route
                path="/analytics"
                element={
                  <RequirePerm perm="reports">
                    <Analytics />
                  </RequirePerm>
                }
              />
              <Route path="/notifications" element={<Notifications />} />
              <Route path="/profile" element={<Profile />} />
              {Object.entries(MOVED).map(([from, to]) => (
                <Route key={from} path={from} element={<Moved to={to} />} />
              ))}
              <Route path="*" element={<Soon />} />
            </Routes>
          </Suspense>
        </ErrorBoundary>
      </main>
    </Shell>
  );
}
