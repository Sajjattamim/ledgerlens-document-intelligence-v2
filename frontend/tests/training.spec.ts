import { createHash } from 'node:crypto';
import { readFile, rename } from 'node:fs/promises';
import { join } from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { test, expect } from './workspace';
import { noOverflow } from './live';

const path = '/evaluation/training';
const metadata = `/api/v1${path}`;
const download = `${metadata}/download`;
test.use({ trace: 'off', video: 'off', screenshot: 'off' });

test('signing in restores the training deep link, and signing out revokes the download', async ({
  browser,
  baseURL,
}) => {
  const context = await browser.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  try {
    const page = await context.newPage();
    await page.goto(path);
    await expect(page).toHaveURL(
      (url) => url.pathname === '/login' && url.searchParams.get('next') === path,
    );
    await page.getByLabel('Username').fill(process.env.UI_TEST_USER!);
    await page.getByLabel('Password', { exact: true }).fill(process.env.UI_TEST_SECRET!);
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(page).toHaveURL(`${baseURL}${path}`);
    await expect(page.getByRole('link', { name: 'Download training bundle' })).toBeVisible();
    const previous = await browser.newContext({ baseURL, storageState: await context.storageState() });
    try {
      expect((await previous.request.get(download)).status()).toBe(200);
      await page.getByRole('button', { name: 'Sign out' }).click();
      await expect(page).toHaveURL(`${baseURL}/`);
      expect((await previous.request.get(download)).status()).toBe(401);
      expect((await previous.request.get(path, { maxRedirects: 0 })).status()).toBe(303);
    } finally {
      await previous.close();
    }
  } finally {
    await context.close();
  }
});

test('an administrator can navigate to the published split counts and download the matching archive', async ({
  page,
  request,
}, info) => {
  const response = await request.get(metadata);
  expect(response.status()).toBe(200);
  const bundle = await response.json();
  const errors: Error[] = [];
  page.on('pageerror', (error) => errors.push(error));
  await page.goto('/evaluation');
  const link = page.getByRole('link', { name: 'Training data', exact: true });
  await expect(link).toHaveAttribute('href', path);
  await link.click();
  await expect(page).toHaveURL((url) => url.pathname === path);
  await expect(page.getByRole('heading', { level: 1, name: 'Training data' })).toBeVisible();
  const splits = page.getByRole('region', { name: 'Dataset splits' });
  for (const [key, label] of [
    ['train', 'Training'],
    ['validation', 'Validation'],
    ['test', 'Held-out test'],
  ]) {
    await expect(
      splits
        .locator('dl > div')
        .filter({ has: page.getByText(label, { exact: true }) })
        .locator('dd'),
    ).toHaveText(String(bundle.splits[key]));
  }
  await expect(page.getByText(bundle.sha256, { exact: true })).toBeVisible();
  await expect(page.getByRole('main')).toContainText('No model was trained');
  const reload = await page.reload();
  expect(reload?.status()).toBe(200);
  expect(reload?.headers()['cache-control']).toContain('no-store');
  const save = page.getByRole('link', { name: 'Download training bundle' });
  await expect(save).toHaveAttribute('href', download);
  const [file] = await Promise.all([page.waitForEvent('download'), save.click()]);
  expect(file.suggestedFilename()).toBe(bundle.package);
  const bytes = await readFile((await file.path())!);
  expect(bytes.length).toBe(bundle.bytes);
  expect(createHash('sha256').update(bytes).digest('hex')).toBe(bundle.sha256);
  await noOverflow(page);
  if (info.project.name === 'mobile') {
    await page.setViewportSize({ width: 320, height: 700 });
    await noOverflow(page);
    await expect(save).toBeVisible();
  }
  const audit = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();
  expect(audit.violations.map((v) => v.id)).toEqual([]);
  await page.getByRole('main').getByRole('link', { name: 'Back to evaluation' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Evaluation', exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test('a non-admin browser session cannot see the entry, private markup or download', async ({
  browser,
  baseURL,
}) => {
  const context = await browser.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  try {
    const signedIn = await context.request.post('/api/v1/auth/login', {
      headers: { Origin: baseURL!, 'X-LedgerLens-Request': 'browser' },
      data: { username: process.env.UI_TEST_READER, password: process.env.UI_TEST_READER_SECRET },
    });
    expect(signedIn.status()).toBe(200);
    const page = await context.newPage();
    await page.goto('/evaluation');
    await expect(page.getByRole('link', { name: 'Training data' })).toHaveCount(0);
    const denied = await page.goto(path);
    expect(denied?.status()).toBe(403);
    await expect(page.getByRole('heading', { name: 'Administrator access required' })).toBeVisible();
    const coldBody = await denied!.text();
    expect(coldBody.includes('ledgerlens-training-v1.zip')).toBe(false);
    expect(coldBody.includes(download)).toBe(false);
    await expect(page.getByRole('link', { name: 'Download training bundle' })).toHaveCount(0);
    for (const url of [metadata, download]) {
      const result = await context.request.get(url);
      expect(result.status()).toBe(403);
      expect(result.headers()['cache-control']).toContain('no-store');
      expect(result.headers()['content-disposition']).toBeUndefined();
    }
  } finally {
    await context.close();
  }
});

test('anonymous and Basic clients cannot fetch the administrator package', async ({
  playwright,
  baseURL,
}) => {
  const client = await playwright.request.newContext({
    baseURL,
    storageState: { cookies: [], origins: [] },
  });
  try {
    const basic = Buffer.from(`${process.env.UI_TEST_USER}:${process.env.UI_TEST_SECRET}`).toString(
      'base64',
    );
    for (const url of [metadata, download]) {
      expect((await client.get(url)).status()).toBe(401);
      expect((await client.get(url, { headers: { Authorization: `Basic ${basic}` } })).status()).toBe(
        403,
      );
    }
    const denied = await client.get(path, {
      headers: { Authorization: `Basic ${basic}` },
      maxRedirects: 0,
    });
    expect(denied.status()).toBe(403);
    expect((await denied.text()).includes('ledgerlens-training-v1.zip')).toBe(false);
  } finally {
    await client.dispose();
  }
});

test('an unavailable publication clears metrics and offers no download', async ({ page, request }) => {
  const catalog = join(process.env.LEDGERLENS_DATA!, 'training', 'catalog.json');
  expect((await request.get(metadata)).status()).toBe(200);
  await rename(catalog, `${catalog}.unpublished`);
  try {
    expect((await request.get(metadata)).status()).toBe(503);
    expect((await request.get(download)).status()).toBe(503);
    await page.goto('/evaluation');
    await expect(page.getByRole('link', { name: 'Training data' })).toHaveCount(0);
    await page.goto(path);
    await expect(page.getByRole('heading', { name: 'Training data unavailable' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Dataset splits' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Download training bundle' })).toHaveCount(0);
  } finally {
    await rename(`${catalog}.unpublished`, catalog);
  }
});
