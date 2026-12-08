import { expect, test } from './fixtures';

test('проробка: новий складник, порівняння «було / стало» і видалення', async ({ technologist: page }) => {
  await page.getByRole('navigation').getByRole('link', { name: 'Проробки', exact: true }).click();
  await page.getByRole('button', { name: 'Нова проробка' }).click();
  await page.getByRole('searchbox', { name: 'Рецептура для проробки' }).fill('Еталон');
  await page.getByRole('button', { name: 'Торт «Еталон»' }).click();

  await expect(page.getByText('Затверджена версія не змінюється.')).toBeVisible();

  // a saved line is struck through, can be brought back, and only goes away on save
  const first = page.getByRole('button', { name: /^Прибрати: / }).first();
  const firstName = ((await first.getAttribute('aria-label')) ?? '').replace('Прибрати: ', '');
  await first.click();
  await expect(page.getByText('буде прибрано')).toBeVisible();
  await page.getByRole('button', { name: `Повернути: ${firstName}` }).click();
  await expect(page.getByText('буде прибрано')).toHaveCount(0);

  await page.getByRole('button', { name: 'Додати складник' }).first().click();
  const picker = page.getByRole('dialog', { name: 'Додати складники' });
  await picker.getByRole('button', { name: 'Сировина' }).click();
  await picker.getByRole('searchbox', { name: 'Пошук складника' }).fill('Цукор');
  await picker.getByRole('checkbox', { name: /Цукор-пісок/ }).check();
  await picker.getByRole('button', { name: 'Додати (1)' }).click();
  await expect(picker).toBeHidden();
  await page.getByRole('textbox', { name: 'Кількість: Цукор-пісок' }).fill('50');

  await page.getByRole('button', { name: 'Зберегти й порівняти' }).click();
  await expect(page.getByText('Проробку збережено')).toBeVisible();
  await expect(page.getByText('Порівняння з чинною рецептурою')).toBeVisible();
  await expect(page.getByRole('row', { name: /Цукор-пісок.*додано/ })).toBeVisible();

  await page.getByRole('button', { name: 'Видалити проробку' }).click();
  await page.getByRole('dialog', { name: 'Видалити проробку?' }).getByRole('button', { name: 'Видалити' }).click();
  await expect(page.getByText('Оберіть проробку ліворуч')).toBeVisible();
});
