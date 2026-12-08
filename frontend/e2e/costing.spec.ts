import { expect, fileHead, test } from './fixtures';

test('рецептура: склад і собівартість еталонного торта', async ({ technologist: page }) => {
  await page.getByRole('navigation').getByRole('link', { name: 'Рецептури', exact: true }).click();
  await page.getByRole('searchbox', { name: 'Пошук' }).fill('Еталон');
  await page.getByRole('link', { name: 'Торт «Еталон»', exact: true }).click();

  await expect(page.getByRole('heading', { level: 1, name: 'Торт «Еталон»' })).toBeVisible();
  // the numbers of the reference cake are fixed in docs/calc-rules.md
  await expect(page.getByRole('row', { name: /Бісквіт основний 400/ })).toBeVisible();
  await expect(page.getByRole('row', { name: /Повна собівартість 122,40/ })).toBeVisible();
  await expect(page.getByRole('row', { name: /Маржа 76,60/ })).toBeVisible();
});

test('калькуляції: рядок торта і калькуляційна карта PDF', async ({ technologist: page }) => {
  await page.goto('/costing');
  const row = page.getByRole('row', { name: /Торт «Еталон»/ });
  await expect(row).toContainText('122,40');

  const downloading = page.waitForEvent('download');
  await row.getByRole('button', { name: 'Калькуляція' }).click();
  const pdf = await downloading;
  expect(pdf.suggestedFilename()).toMatch(/\.pdf$/);
  expect(await fileHead(pdf)).toBe('%PDF');
});
