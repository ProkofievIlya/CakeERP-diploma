import type { ReactNode } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { RequirePerm } from '../auth/RequirePerm';
import { useAuth } from '../auth/useAuth';
import { t } from '../lib/i18n';
import { allowedTabs, MODULES } from '../modules';
import { PageTabs } from './PageTabs';

const moduleAt = (path: string) => MODULES.find((m) => m.path === path)!;

/** A menu section with tabs (Обмін з 1С, Користувачі): the tabs the role may open, then the page. */
export function SectionLayout({ path }: { path: string }) {
  const { can } = useAuth();
  const m = moduleAt(path);
  const tabs = allowedTabs(m, can);
  return (
    <>
      {tabs.length > 1 && <PageTabs label={t(m.title)} tabs={tabs.map((x) => ({ to: x.path, title: x.title }))} />}
      <Outlet />
    </>
  );
}

/** The section's own page; a role without the right to it goes to the first tab it may open. */
export function SectionIndex({ path, children }: { path: string; children: ReactNode }) {
  const { can } = useAuth();
  const m = moduleAt(path);
  const own = m.tabs?.[0];
  if (own && !can(own.perm)) {
    const first = allowedTabs(m, can)[0];
    if (first) return <Navigate to={first.path} replace />;
  }
  return <RequirePerm perm={own?.perm ?? m.perm}>{children}</RequirePerm>;
}

/** An old address (bookmark, notification, link in a document): goes to the new one with the same query. */
export function Moved({ to }: { to: string }) {
  const { search, hash } = useLocation();
  return <Navigate to={`${to}${search}${hash}`} replace />;
}
