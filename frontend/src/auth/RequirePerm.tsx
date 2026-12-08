import type { ReactNode } from 'react';
import { useAuth } from './useAuth';
import { t } from '../lib/i18n';

/** Route guard by permission. The server checks rights anyway; this only hides what the role can't use. */
export function RequirePerm({ perm, children }: { perm: string; children: ReactNode }) {
  const { can } = useAuth();
  if (!can(perm)) {
    return (
      <>
        <h1>{t('Немає доступу')}</h1>
        <p className="muted">{t('Ваша роль не має прав на цей розділ.')}</p>
      </>
    );
  }
  return <>{children}</>;
}

/** Renders children only if the user has the permission (buttons, columns). */
export function Can({ perm, children }: { perm: string; children: ReactNode }) {
  return useAuth().can(perm) ? <>{children}</> : null;
}
