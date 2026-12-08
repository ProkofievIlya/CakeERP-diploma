import type { Page } from '@playwright/test';
import { expect, fileHead, test } from './fixtures';

async function openCard(page: Page, tab: string) {
  await page.getByRole('navigation').getByRole('link', { name: 'Рецептури', exact: true }).click();
  await page.getByRole('searchbox', { name: 'Пошук' }).fill('Еталон');
  await page.getByRole('link', { name: 'Торт «Еталон»', exact: true }).click();
  await page.getByRole('link', { name: tab, exact: true }).click();
}

test('техкарта: вкладка картки рецептури, збереження і PDF', async ({ technologist: page }) => {
  await openCard(page, 'Техкарта');
  await expect(page).toHaveURL(/\/recipes\/\d+\/tech-card$/);

  await expect(page.getByRole('heading', { name: '1. Характеристика виробу' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '6. Енергетична цінність у 100 г' })).toBeVisible();

  await page.getByRole('button', { name: 'Зберегти' }).click();
  await expect(page.getByText('Техкарту збережено')).toBeVisible();

  const downloading = page.waitForEvent('download');
  await page.getByRole('button', { name: 'PDF', exact: true }).click();
  expect(await fileHead(await downloading)).toBe('%PDF');
});

test('етикетка: склад за спаданням маси, алергени й перевірка файлу штрихкодів', async ({ technologist: page }) => {
  await openCard(page, 'Етикетка');

  const rows = page.getByRole('table').first().getByRole('row');
  await expect(rows.nth(1)).toContainText('Яйце куряче');
  await expect(rows.nth(1)).toContainText('алерген');
  await expect(page.getByText(/Склад: ЯЙЦЕ КУРЯЧЕ, Цукор-пісок, БОРОШНО ПШЕНИЧНЕ В\/Г\./)).toBeVisible();

  // a file from the shop: a valid EAN-13 and a broken check digit
  await page.getByRole('navigation').getByRole('link', { name: 'Етикетки', exact: true }).click();
  await page.getByRole('tab', { name: 'Штрихкоди' }).click();
  await page.getByLabel('Файл зі штрихкодами', { exact: true }).setInputFiles({
    name: 'barcodes.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('штрихкод;назва\n4820000000001;Торт «Еталон»\n4820000000002;Торт «Еталон»\n'),
  });
  await page.getByRole('button', { name: 'Перевірити', exact: true }).click();
  await expect(page.getByText(/Рядків: 2, з помилками: [12]/)).toBeVisible();
});
