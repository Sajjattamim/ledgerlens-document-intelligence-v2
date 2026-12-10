import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { noOverflow } from './live';

test('public homepage cites a published invoice without loading the workspace', async ({ page }) => {
  const apiCalls: string[] = [];
  const errors: Error[] = [];
  page.on('request', (r) => {
    if (new URL(r.url()).pathname.startsWith('/api/')) apiCalls.push(new URL(r.url()).pathname);
  });
  page.on('pageerror', (e) => errors.push(e));
  const response = await page.goto('/');
  expect(response?.status()).toBe(200);
  expect(response?.headers()['www-authenticate']).toBeUndefined();
  const main = page.getByRole('main');
  await expect(main.getByRole('heading', { level: 1 })).toContainText(/invoice/i);
  const example = main.getByRole('figure', { name: /public invoice/i });
  await expect(example).toContainText('£817.50');
  await expect(example).toContainText('£163.50');
  await expect(example).toContainText('£981.00');
  await expect(example.getByRole('link', { name: 'Council disclosure, page 8' })).toHaveAttribute(
    'href',
    /www\.dover\.gov\.uk\/.*FI15749-Spending-at-Local-Government-Conference-2023-and-2024\.pdf#page=8$/,
  );
  await expect(page.getByRole('navigation', { name: 'Workspace' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Upload documents' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Sign in', exact: true }).first()).toHaveAttribute(
    'href',
    '/login',
  );
  const audit = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();
  expect(audit.violations.map((v) => v.id)).toEqual([]);
  await noOverflow(page);
  await page.getByRole('link', { name: 'How it works' }).click();
  await expect(main.getByRole('heading', { name: 'From intake to reconciliation' })).toBeInViewport();
  await page.setViewportSize({ width: 320, height: 700 });
  await noOverflow(page);
  expect(apiCalls).toEqual([]);
  expect(errors).toEqual([]);
});
