import { expect, login, test } from './fixtures';

test('обмін з 1С: живе з’єднання і хід перевірки файлу без оновлення сторінки', async ({ page }) => {
  await login(page, 'economist');
  await page.goto('/integration');
  await expect(page.getByText('наживо', { exact: true })).toBeVisible();
  const card = page.locator('.card', { has: page.getByRole('heading', { name: 'Файл з 1С' }) });
  const items = Array.from({ length: 3 }, (_, i) => ({ guid: `e2e-live-${i}`, name: `Сировина e2e ${i}`, unit: 'кг' }));
  await card.locator('input[type=file]:not([webkitdirectory])').setInputFiles({
    name: 'package.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify({ format: 'cakeerp-1c/1', items })),
  });
  await card.getByRole('button', { name: 'Перевірити' }).click();
  // the WebSocket reports the end of the run; the page shows it and the log refreshes
  await expect(page.getByRole('heading', { name: 'Обмін завершено' })).toBeVisible();
  await expect(page.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
});

test('відновлення пароля: Django-форма з перевіркою пошти', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('link', { name: 'Забули пароль?' }).click();
  await expect(page.getByRole('heading', { name: 'Відновлення пароля' })).toBeVisible();
  await page.getByLabel('Пошта').fill('не-пошта');
  await page.getByRole('button', { name: 'Надіслати посилання' }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await page.getByLabel('Пошта').fill('nobody@example.com');
  await page.getByRole('button', { name: 'Надіслати посилання' }).click();
  await expect(page.getByRole('heading', { name: 'Перевірте пошту' })).toBeVisible();
});
