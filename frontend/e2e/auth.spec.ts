import { expect, login, test } from './fixtures';

test('вхід технолога і меню за роллю', async ({ page }) => {
  await login(page, 'technologist');
  // the user card in the menu shows the role (the demo name may change in seed_demo)
  await expect(page.getByRole('complementary').getByRole('button', { name: /Технолог/ })).toBeVisible();
  const menu = page.getByRole('navigation');
  for (const item of ['Рецептури', 'Калькуляції', 'Проробки', 'Етикетки', 'Обмін з 1С']) {
    await expect(menu.getByRole('link', { name: item, exact: true })).toBeVisible();
  }
  // documents of a recipe are tabs of its card; users are the admin's: 7 items for the technologist
  await expect(menu.getByRole('link')).toHaveCount(7);
  await expect(menu.getByRole('link', { name: 'Техкарти' })).toHaveCount(0);

  // old addresses (bookmarks, links in notifications) lead to the new places
  await page.goto('/drafts');
  await expect(page).toHaveURL(/\/integration\/drafts$/);
  await expect(page.getByRole('link', { name: 'Розбір чернеток', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await page.goto('/tech-cards');
  await expect(page).toHaveURL(/\/recipes$/);
  await page.goto('/matching');
  await expect(page).toHaveURL(/\/integration\/matching$/);
});

test('невірний пароль показує помилку і не впускає', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('Логін').fill('technologist');
  await page.getByLabel('Пароль').fill('wrong-password');
  await page.getByRole('button', { name: 'Увійти' }).click();
  await expect(page.getByRole('alert')).toHaveText('Невірний логін або пароль');
  await expect(page.getByRole('navigation')).toHaveCount(0);
});

test('виробництво не бачить цін і калькуляцій', async ({ page }) => {
  await login(page, 'production');
  const menu = page.getByRole('navigation');
  await expect(menu.getByRole('link', { name: 'Калькуляції' })).toHaveCount(0);
  await expect(menu.getByRole('link')).toHaveCount(3);
  await page.goto('/costing');
  await expect(page.getByRole('heading', { name: 'Калькуляції' })).toHaveCount(0);
});

test('вихід повертає на сторінку входу і не пускає назад після перезавантаження', async ({ page }) => {
  await login(page, 'admin');
  await page
    .getByRole('complementary')
    .getByRole('button', { name: /Адміністратор/ })
    .click();
  await page.getByRole('menu').getByRole('button', { name: 'Вийти' }).click();
  await expect(page.getByRole('button', { name: 'Увійти' })).toBeVisible();
  await expect(page.getByRole('navigation')).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('button', { name: 'Увійти' })).toBeVisible();
  await expect(page.getByRole('navigation')).toHaveCount(0);
});
