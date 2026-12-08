import { describe, expect, it } from 'vitest';
import { isVisible, menuPath, menuTitle, MODULES, MOVED, navItem, sectionOf } from './modules';

/** Rights of each role, as in backend/apps/core/rbac.py (the server checks them; the menu only follows). */
const TECH = ['ADMIN', 'HEAD_TECHNOLOGIST', 'TECHNOLOGIST'];
const MONEY = [...TECH, 'ECONOMIST'];
const MATRIX: Record<string, string[]> = {
  view: [...MONEY, 'PRODUCTION', 'VIEWER'],
  'view.prices': MONEY,
  'view.lab': MONEY,
  'ingredient.edit': TECH,
  'recipe.edit': TECH,
  'label.audit': TECH,
  integration: ['ADMIN', 'HEAD_TECHNOLOGIST', 'ECONOMIST'],
  reports: MONEY,
  'audit.view': ['ADMIN', 'HEAD_TECHNOLOGIST'],
  admin: ['ADMIN'],
};
const can = (role: string) => (perm: string) => (MATRIX[perm] ?? []).includes(role);
const menu = (role: string) => MODULES.filter((m) => isVisible(m, can(role))).map((m) => menuTitle(m, can(role)));

describe('menu by role', () => {
  it('has at most 8 items', () => {
    expect(MODULES).toHaveLength(8);
  });

  it('admin sees everything', () => {
    expect(menu('ADMIN')).toEqual([
      'Робочий стіл',
      'Рецептури',
      'Сировина і пакування',
      'Калькуляції',
      'Проробки',
      'Етикетки',
      'Обмін з 1С',
      'Користувачі',
    ]);
  });

  it('the head technologist sees the audit log under its own name', () => {
    expect(menu('HEAD_TECHNOLOGIST').at(-1)).toBe('Журнал дій');
    const users = MODULES.find((m) => m.path === '/users')!;
    expect(menuPath(users, can('HEAD_TECHNOLOGIST'))).toBe('/users/audit');
  });

  it('a technologist reaches 1C matching and drafts, not the exchange itself', () => {
    expect(menu('TECHNOLOGIST')).toContain('Обмін з 1С');
    const exchange = MODULES.find((m) => m.path === '/integration')!;
    expect(menuPath(exchange, can('TECHNOLOGIST'))).toBe('/integration/matching');
    expect(menu('TECHNOLOGIST')).not.toContain('Користувачі');
  });

  it('the economist sees prices and 1C, not label checks', () => {
    expect(menu('ECONOMIST')).toEqual([
      'Робочий стіл',
      'Рецептури',
      'Сировина і пакування',
      'Калькуляції',
      'Проробки',
      'Обмін з 1С',
    ]);
  });

  it('the production line and the viewer see no prices, no 1C and no administration', () => {
    for (const role of ['PRODUCTION', 'VIEWER']) {
      expect(menu(role)).toEqual(['Робочий стіл', 'Рецептури', 'Сировина і пакування']);
    }
  });
});

describe('addresses', () => {
  it('every old address leads to a page that exists', () => {
    for (const to of Object.values(MOVED)) {
      expect(sectionOf(to), to).toBeDefined();
      expect(navItem(to), to).toBeDefined();
    }
  });

  it('a tab and a card belong to their section', () => {
    expect(sectionOf('/integration/drafts')?.path).toBe('/integration');
    expect(sectionOf('/recipes/5/label')?.path).toBe('/recipes');
    expect(sectionOf('/')?.path).toBe('/');
    expect(sectionOf('/users-x')).toBeUndefined();
  });
});
