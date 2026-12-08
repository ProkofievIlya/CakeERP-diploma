import {
  ArrowLeftRight,
  CakeSlice,
  Calculator,
  FlaskConical,
  History,
  LayoutDashboard,
  Link2,
  ListChecks,
  type LucideIcon,
  Tag,
  TrendingUp,
  Truck,
  Users,
  Wheat,
} from 'lucide-react';

/** A page inside a section, shown as a tab under the section's title (and in Ctrl+K). */
export interface SectionTab {
  /** full path; the first tab of a section is the section's own path */
  path: string;
  title: string;
  perm: string;
  icon: LucideIcon;
}

/** A section of the left menu. The menu shows it when the role may open at least one of its tabs
 * (or `perm`, for a section without tabs). The server checks the rights anyway. */
export interface Module {
  path: string;
  title: string;
  group: string;
  perm: string;
  icon: LucideIcon;
  tabs?: SectionTab[];
}

export const MODULES: Module[] = [
  { path: '/', icon: LayoutDashboard, title: 'Робочий стіл', group: 'Робота', perm: 'view' },
  { path: '/recipes', icon: CakeSlice, title: 'Рецептури', group: 'Робота', perm: 'view' },
  {
    path: '/ingredients',
    icon: Wheat,
    title: 'Сировина і пакування',
    group: 'Робота',
    perm: 'view',
    tabs: [
      { path: '/ingredients', title: 'Сировина і пакування', perm: 'view', icon: Wheat },
      // prices: the production master does not see them, so the tab is not there for that role
      { path: '/ingredients/suppliers', title: 'Постачальники', perm: 'view.prices', icon: Truck },
    ],
  },
  { path: '/costing', icon: Calculator, title: 'Калькуляції', group: 'Робота', perm: 'view.prices' },
  { path: '/trials', icon: FlaskConical, title: 'Проробки', group: 'Робота', perm: 'view.lab' },
  // checking label layouts is the technologists' job; the label text of a product is a tab of its recipe card
  { path: '/labels', icon: Tag, title: 'Етикетки', group: 'Робота', perm: 'label.audit' },
  {
    path: '/integration',
    icon: ArrowLeftRight,
    title: 'Обмін з 1С',
    group: '1С',
    perm: 'integration',
    tabs: [
      { path: '/integration', title: 'Обмін з 1С', perm: 'integration', icon: ArrowLeftRight },
      { path: '/integration/matching', title: 'Зіставлення з 1С', perm: 'ingredient.edit', icon: Link2 },
      { path: '/integration/drafts', title: 'Розбір чернеток', perm: 'view.prices', icon: ListChecks },
    ],
  },
  {
    path: '/users',
    icon: Users,
    title: 'Користувачі',
    group: 'Адміністрування',
    perm: 'admin',
    tabs: [
      { path: '/users', title: 'Користувачі', perm: 'admin', icon: Users },
      { path: '/users/audit', title: 'Журнал дій', perm: 'audit.view', icon: History },
    ],
  },
];

/** Pages outside the menu that Ctrl+K still finds: a widget of the desk opens them. */
export const EXTRA_PAGES: Array<SectionTab & { parent: string }> = [
  { path: '/analytics', title: 'Динаміка цін', perm: 'reports', icon: TrendingUp, parent: '/' },
];

/** Old addresses (bookmarks, notifications, links in documents) and where they live now. */
export const MOVED: Record<string, string> = {
  '/drafts': '/integration/drafts',
  '/matching': '/integration/matching',
  '/audit': '/users/audit',
  '/tech-cards': '/recipes',
  '/line-recipes': '/recipes',
  '/instructions': '/recipes',
};

type Can = (perm: string) => boolean;

/** Tabs of a section the role may open. */
export const allowedTabs = (m: Module, can: Can): SectionTab[] => (m.tabs ?? []).filter((x) => can(x.perm));

/** Whether the menu shows the section. */
export const isVisible = (m: Module, can: Can): boolean => (m.tabs ? allowedTabs(m, can).length > 0 : can(m.perm));

/** Title of the section in the menu: when only one tab is open to the role, the menu names that tab
 * (the head technologist sees "Журнал дій", not "Користувачі"). */
export function menuTitle(m: Module, can: Can): string {
  const tabs = allowedTabs(m, can);
  return tabs.length === 1 ? tabs[0].title : m.title;
}

/** Where the menu item leads: the first tab the role may open. */
export function menuPath(m: Module, can: Can): string {
  return m.tabs ? (allowedTabs(m, can)[0]?.path ?? m.path) : m.path;
}

/** The section a location belongs to: the longest matching path. */
export function sectionOf(path: string, modules: Module[] = MODULES): Module | undefined {
  return modules
    .filter((m) => (m.path === '/' ? path === '/' : path === m.path || path.startsWith(`${m.path}/`)))
    .sort((a, b) => b.path.length - a.path.length)[0];
}

/** A menu item or a section tab by its path (for links on the desk). */
export function navItem(path: string): SectionTab | undefined {
  for (const m of MODULES) {
    const tab = m.tabs?.find((x) => x.path === path);
    if (tab) return tab;
    if (m.path === path) return { path, title: m.title, perm: m.perm, icon: m.icon };
  }
  return undefined;
}
