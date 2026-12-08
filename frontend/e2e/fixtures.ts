import { expect, test as base, type Download, type Page } from '@playwright/test';

/** Demo users from `manage.py seed_demo`: the password is the login + '12345'. */
export type Role = 'admin' | 'technologist' | 'head_technologist' | 'economist' | 'production' | 'viewer';

export async function login(page: Page, role: Role): Promise<void> {
  await page.goto('/');
  await page.getByLabel('Логін').fill(role);
  await page.getByLabel('Пароль').fill(`${role}12345`);
  await page.getByRole('button', { name: 'Увійти' }).click();
  await expect(page.getByRole('navigation')).toBeVisible();
}

/** A page already signed in as the technologist: most scenarios start here. */
export const test = base.extend<{ technologist: Page }>({
  technologist: async ({ page }, provide) => {
    await login(page, 'technologist');
    await provide(page);
  },
});

/** The first bytes of a downloaded file: every PDF starts with `%PDF`. */
export async function fileHead(download: Download): Promise<string> {
  for await (const chunk of await download.createReadStream()) return (chunk as Buffer).toString('latin1', 0, 4);
  return '';
}

export { expect };
