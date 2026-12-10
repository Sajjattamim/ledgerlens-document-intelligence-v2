import { test, expect } from './workspace';
import AxeBuilder from '@axe-core/playwright';
import { noOverflow } from './live';

test('operator navigation reflows and the live register passes accessibility checks', async ({
  page,
}, testInfo) => {
  const errors: Error[] = [];
  page.on('pageerror', (e) => errors.push(e));
  await page.goto('/dashboard');
  await expect(page.getByTestId('total-documents')).not.toHaveText('—');
  const audit = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();
  expect(audit.violations.map((x) => `${x.id}: ${x.nodes.map((n) => n.target).join(', ')}`)).toEqual([]);
  await noOverflow(page);
  if (testInfo.project.name === 'mobile')
    await page.getByRole('button', { name: 'Open navigation' }).click();
  await expect(
    page.getByRole('navigation', { name: 'Workspace' }).getByRole('link', { name: 'Integrations' }),
  ).toHaveAttribute('href', '/integrations');
  await page.getByRole('link', { name: 'Review queue' }).click();
  await expect(page.getByRole('heading', { name: 'Review queue' })).toBeVisible();
  expect(errors).toEqual([]);
  await noOverflow(page);
});

test('same-origin proxy preserves authentication and rejects cross-site writes', async ({
  request,
  baseURL,
}) => {
  const anon = await fetch(`${baseURL}/api/v1/documents`);
  expect(anon.status).toBe(401);
  expect(anon.headers.get('www-authenticate') ?? '').not.toMatch(/Basic/i);
  const missingToken = await request.post('/api/v1/auth/logout', { headers: { Origin: baseURL! } });
  expect(missingToken.status()).toBe(403);
  const response = await request.post('/api/v1/documents', {
    headers: { Origin: 'https://unrelated.example' },
  });
  expect(response.status()).toBe(403);
});
