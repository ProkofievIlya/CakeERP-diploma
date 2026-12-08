import { NavLink } from 'react-router-dom';
import { t } from '../lib/i18n';

/** Tabs of a section or a card that are separate addresses (a bookmark or a link opens the tab itself).
 * Titles are Ukrainian keys, translated here. */
export function PageTabs({ tabs, label }: { tabs: Array<{ to: string; title: string }>; label: string }) {
  return (
    <div className="page-tabs" aria-label={label}>
      {tabs.map((x) => (
        <NavLink key={x.to} to={x.to} end className={({ isActive }) => (isActive ? 'active' : undefined)}>
          {t(x.title)}
        </NavLink>
      ))}
    </div>
  );
}
