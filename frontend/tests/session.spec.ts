import { test, expect, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { noOverflow } from './live';

async function enterAccount(page: Page, password = process.env.UI_TEST_SECRET!) {
  await expect(page.getByLabel('Username')).toBeEditable();
  await page.getByLabel('Username').fill(process.env.UI_TEST_USER!);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
}

test('existing-account sign in is public, accessible and rejects incorrect credentials', async ({
  page,
}) => {
  await page.goto('/');
  await page.getByRole('link', { name: 'Sign in', exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  const main = page.getByRole('main');
  await expect(main.getByRole('heading', { name: /sign in/i, level: 1 })).toBeVisible();
  await expect(page.getByLabel('Username')).toHaveAttribute('autocomplete', 'username');
  await expect(page.getByLabel('Password', { exact: true })).toHaveAttribute(
    'autocomplete',
    'current-password',
  );
  await expect(page.getByRole('navigation', { name: 'Workspace' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: /sign up|create account|reset password/i })).toHaveCount(
    0,
  );
  const audit = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();
  expect(audit.violations.map((v) => v.id)).toEqual([]);
  const response = page.waitForResponse(
    (r) => new URL(r.url()).pathname === '/api/v1/auth/login' && r.request().method() === 'POST',
  );
  await enterAccount(page, `${process.env.UI_TEST_SECRET!}-incorrect`);
  const rejected = await response;
  expect(rejected.status()).toBe(401);
  expect(rejected.headers()['www-authenticate'] ?? '').not.toMatch(/basic/i);
  expect(await rejected.request().headerValue('x-ledgerlens-request')).toBe('browser');
  await expect(main.getByRole('alert')).toContainText(/username or password/i);
  await expect(page.getByLabel('Password', { exact: true })).toBeEmpty();
  await noOverflow(page);
});

test('cold login markup cannot submit credentials before hydration', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ javaScriptEnabled: false, baseURL });
  try {
    const page = await context.newPage();
    await page.goto('/login');
    await expect(page.getByRole('form', { name: 'Workspace account' })).toHaveAttribute(
      'method',
      'post',
    );
    await expect(page.getByLabel('Username')).toBeDisabled();
    await expect(page.getByLabel('Password', { exact: true })).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Sign in' })).toBeDisabled();
  } finally {
    await context.close();
  }
});

test('a real browser session restores a deep link and logout revokes it', async ({
  page,
  playwright,
  baseURL,
}) => {
  const next = '/review?source=register';
  const protectedPage = await page.goto(next);
  expect(protectedPage?.status()).toBe(200);
  await expect(page).toHaveURL(
    (url) => url.pathname === '/login' && url.searchParams.get('next') === next,
  );
  const login = page.waitForResponse(
    (r) => r.url().endsWith('/api/v1/auth/login') && r.request().method() === 'POST',
  );
  await enterAccount(page);
  expect((await login).status()).toBe(200);
  await expect(page).toHaveURL(`${baseURL}${next}`);
  await expect(page.getByRole('heading', { name: 'Review queue', exact: true })).toBeVisible();
  const refreshed = await page.reload();
  expect(refreshed?.headers()['cache-control']).toMatch(/no-store/);
  await expect(page.getByRole('heading', { name: 'Review queue', exact: true })).toBeVisible();
  const cookie = (await page.context().cookies()).find((c) => c.name === '__Host-ledgerlens_session');
  expect(Boolean(cookie?.secure && cookie.httpOnly && cookie.path === '/')).toBe(true);
  expect(await page.evaluate(() => document.cookie.includes('__Host-ledgerlens_session'))).toBe(false);
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);
  // Copy this isolated session in memory to distinguish server revocation from merely deleting a cookie.
  const other = await playwright.request.newContext({
    baseURL,
    storageState: await page.context().storageState(),
  });
  try {
    expect((await other.get('/api/v1/documents')).status()).toBe(200);
    // Leave a previously visited private page in this tab's history.
    await page.goto('/search');
    await expect(page.getByLabel('Search terms')).toBeVisible();
    const logout = page.waitForResponse(
      (r) => r.url().endsWith('/api/v1/auth/logout') && r.request().method() === 'POST',
    );
    await page.getByRole('button', { name: 'Sign out' }).click();
    const ended = await logout;
    expect(ended.status()).toBe(204);
    expect(Boolean(await ended.request().headerValue('x-csrf-token'))).toBe(true);
    await expect(page).toHaveURL(`${baseURL}/`);
    expect((await other.get('/api/v1/documents')).status()).toBe(401);
    expect((await other.get('/dashboard', { maxRedirects: 0 })).status()).toBe(303);
    await page.goBack();
    await expect(page).toHaveURL(
      (url) => url.pathname === '/login' && url.searchParams.get('next') === next,
    );
    await page.goto(next);
    await expect(page.getByLabel('Username')).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Workspace' })).toHaveCount(0);
  } finally {
    await other.dispose();
  }
});

test('invalid login return path lands in the authenticated document queue', async ({
  page,
  baseURL,
}) => {
  await page.goto('/login?next=' + encodeURIComponent('//other.invalid/not-local'));
  await enterAccount(page);
  await expect(page).toHaveURL(`${baseURL}/dashboard`);
  await expect(page.getByTestId('total-documents')).not.toHaveText('—');
  await noOverflow(page);
  // A private SWR refresh after expiry must leave the workspace, not show stale data.
  await page.context().clearCookies();
  await page.getByRole('button', { name: 'Refresh documents' }).click();
  await expect(page).toHaveURL(
    (url) => url.pathname === '/login' && url.searchParams.get('next') === '/dashboard',
  );
  await expect(page.getByRole('navigation', { name: 'Workspace' })).toHaveCount(0);
});
