import {
  Languages,
  Bell,
  CakeSlice,
  LogOut,
  Menu,
  Monitor,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Sun,
  UserRound,
  type LucideIcon,
} from 'lucide-react';
import { Fragment, useEffect, useState, type ReactNode } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { useUnreadCount } from '../api/hooks';
import { useAuth } from '../auth/useAuth';
import { chooseLang, chooseTheme } from '../auth/prefs';
import { useDismiss } from './useDismiss';
import { useTheme, type Theme } from '../lib/theme';
import { EXTRA_PAGES, isVisible, menuPath, menuTitle, MODULES, sectionOf } from '../modules';
import { CommandPalette } from './CommandPalette';
import { LANGS, t, useLang, type Lang } from '../lib/i18n';
import { Avatar } from './Avatar';
import { useLiveConnection } from '../lib/useLive';

const COLLAPSED_KEY = 'cakeerp.sidebar.collapsed';
const THEMES: Array<[Theme, string, LucideIcon]> = [
  ['light', 'Світла', Sun],
  ['dark', 'Темна', Moon],
  ['system', 'Як у системі', Monitor],
];

export function LogoMark({ size = 20 }: { size?: number }) {
  return (
    <span className="logo-mark" aria-hidden>
      <CakeSlice size={size} strokeWidth={2.2} />
    </span>
  );
}

function ThemeOptions() {
  const theme = useTheme();
  return (
    <>
      <div className="menu-title">{t('Тема оформлення')}</div>
      {THEMES.map(([k, label, Icon]) => (
        <button
          key={k}
          type="button"
          role="menuitemradio"
          aria-checked={theme === k}
          className={theme === k ? 'on' : ''}
          onClick={() => chooseTheme(k)}
        >
          <Icon size={16} /> {t(label)}
        </button>
      ))}
    </>
  );
}

/** Quick light/dark switch: from "system" it goes to the opposite of what the OS shows now. */
export function ThemeToggle() {
  const theme = useTheme();
  const dark =
    theme === 'dark' || (theme === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches === true);
  return (
    <button
      type="button"
      className="icon-btn"
      onClick={() => chooseTheme(dark ? 'light' : 'dark')}
      aria-label={dark ? t('Світла тема') : t('Темна тема')}
      title={dark ? t('Світла тема') : t('Темна тема')}
    >
      {dark ? <Sun size={18} /> : <Moon size={18} />}
    </button>
  );
}

const SHORT: Record<Lang, string> = { uk: 'UA', en: 'EN' };

function LangOptions() {
  const lang = useLang();
  return (
    <>
      <div className="menu-title">{t('Мова інтерфейсу')}</div>
      {(Object.keys(LANGS) as Lang[]).map((k) => (
        <button
          key={k}
          type="button"
          role="menuitemradio"
          aria-checked={lang === k}
          className={lang === k ? 'on' : ''}
          onClick={() => chooseLang(k)}
          lang={k}
        >
          <Languages size={16} /> {LANGS[k]}
        </button>
      ))}
    </>
  );
}

/** Quick switch between Ukrainian (main) and English; shows the current language. */
export function LangToggle() {
  const lang = useLang();
  const next: Lang = lang === 'uk' ? 'en' : 'uk';
  return (
    <button
      type="button"
      className="icon-btn lang-btn"
      onClick={() => chooseLang(next)}
      aria-label={t('Мова інтерфейсу: {{cur}}. Перемкнути на {{next}}', { cur: LANGS[lang], next: LANGS[next] })}
      title={LANGS[next]}
    >
      {SHORT[lang]}
    </button>
  );
}

function UserMenu() {
  const { me, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));
  if (!me) return null;
  const name = [me.first_name, me.last_name].filter(Boolean).join(' ') || me.username;
  return (
    <div className="menu-wrap" ref={ref}>
      <button
        type="button"
        className="user"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        title={name}
      >
        <Avatar name={me.full_name} url={me.avatar_url} />
        <span className="user-meta">
          <b>{name}</b>
          <small>{me.role_name}</small>
        </span>
      </button>
      {open && (
        <div className="menu-pop up" role="menu">
          <Link to="/profile" role="menuitem" className="menu-link" onClick={() => setOpen(false)}>
            <UserRound size={16} /> {t('Мій профіль')}
          </Link>
          <hr />
          <ThemeOptions />
          <hr />
          <LangOptions />
          <hr />
          <button type="button" onClick={logout}>
            <LogOut size={16} /> {t('Вийти')}
          </button>
        </div>
      )}
    </div>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const { can } = useAuth();
  const { pathname } = useLocation();
  const unread = useUnreadCount();
  useLiveConnection();
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(COLLAPSED_KEY) === '1');
  const [drawer, setDrawer] = useState(false);
  const [palette, setPalette] = useState(false);
  const visible = MODULES.filter((m) => isVisible(m, can));
  const here = sectionOf(pathname, visible);
  const extra = EXTRA_PAGES.find((x) => pathname === x.path || pathname.startsWith(`${x.path}/`));
  // a tab of a section (Зіставлення з 1С, Журнал дій) is named in the crumbs after its section
  const tab = here?.tabs?.find((x) => x.path === pathname && x.path !== here.path);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // e.code: the physical key, so it also works on the Cyrillic layout (e.key differs there)
      if ((e.ctrlKey || e.metaKey) && (e.code === 'KeyK' || e.key.toLowerCase() === 'k')) {
        e.preventDefault();
        setPalette((v) => !v);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const toggleCollapsed = () =>
    setCollapsed((v) => {
      localStorage.setItem(COLLAPSED_KEY, v ? '0' : '1');
      return !v;
    });

  return (
    <div className={`layout${collapsed ? ' collapsed' : ''}${drawer ? ' drawer' : ''}`}>
      <aside className="sidebar" aria-label={t('Головне меню')}>
        <Link to="/" className="logo">
          <LogoMark />
          <span className="logo-text">
            CakeERP
            <small>{t('робоче місце технолога')}</small>
          </span>
        </Link>
        <nav className="menu" onClick={() => setDrawer(false)}>
          {visible.map((m, i) => (
            <Fragment key={m.path}>
              {m.group && m.group !== visible[i - 1]?.group && <div className="group">{t(m.group)}</div>}
              <Link
                to={menuPath(m, can)}
                title={collapsed ? t(menuTitle(m, can)) : undefined}
                aria-current={here === m ? 'page' : undefined}
                className={`nav-item${here === m || extra?.parent === m.path ? ' active' : ''}`}
              >
                <m.icon size={18} strokeWidth={1.9} />
                <span className="nav-label">{t(menuTitle(m, can))}</span>
              </Link>
            </Fragment>
          ))}
        </nav>
        <div className="side-foot">
          <button
            type="button"
            className="nav-item collapse-btn"
            onClick={toggleCollapsed}
            aria-label={collapsed ? t('Розгорнути меню') : t('Згорнути меню')}
            title={collapsed ? t('Розгорнути меню') : t('Згорнути меню')}
          >
            {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
            <span className="nav-label">{t('Згорнути меню')}</span>
          </button>
          <UserMenu />
        </div>
      </aside>
      <div className="scrim" onClick={() => setDrawer(false)} aria-hidden />
      <div className="content">
        <header className="topbar">
          <button
            type="button"
            className="icon-btn burger"
            aria-label={t('Відкрити меню')}
            onClick={() => setDrawer(true)}
          >
            <Menu size={20} />
          </button>
          <div className="crumbs">
            {here && here.path !== '/' && (
              <span>{t(tab && menuTitle(here, can) !== tab.title ? menuTitle(here, can) : here.group)}</span>
            )}
            {here && here.path !== '/' && <span aria-hidden>/</span>}
            {extra && <span>{t('Робочий стіл')}</span>}
            {extra && <span aria-hidden>/</span>}
            <b>
              {tab
                ? t(tab.title)
                : here
                  ? t(menuTitle(here, can))
                  : extra
                    ? t(extra.title)
                    : pathname.startsWith('/notifications')
                      ? t('Сповіщення')
                      : pathname.startsWith('/profile')
                        ? t('Мій профіль')
                        : 'CakeERP'}
            </b>
          </div>
          <div className="spacer" />
          <button
            type="button"
            className="search-trigger"
            onClick={() => setPalette(true)}
            aria-label={t('Пошук за розділами')}
          >
            <Search size={16} />
            <span>{t('Пошук і дії')}</span>
            <kbd>Ctrl K</kbd>
          </button>
          <LangToggle />
          <ThemeToggle />
          <NavLink to="/notifications" className="icon-btn" aria-label={t('Сповіщення')} title={t('Сповіщення')}>
            <Bell size={18} />
            {unread.data ? <span className="count">{unread.data > 99 ? '99+' : unread.data}</span> : null}
          </NavLink>
        </header>
        {children}
      </div>
      {palette && <CommandPalette onClose={() => setPalette(false)} />}
    </div>
  );
}
