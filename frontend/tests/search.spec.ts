import { test, expect } from './workspace';
import { api, csv, upload, finished, unique, noOverflow } from './live';
import type { SearchResponse } from '../lib/types';

test('page search reports the actual engine and links to the matched source page', async ({
  page,
  request,
}) => {
  const term = `FIND-${unique()}`;
  const d = await upload(request, csv(term));
  await finished(request, d.id);
  await page.goto('/search');
  const input = page.getByLabel('Search terms');
  await input.fill(term);
  await page.getByRole('button', { name: 'Search pages' }).click();
  await expect(page.getByRole('region', { name: 'Search results' })).toContainText('keyword');
  const source = page.getByRole('link', { name: d.filename });
  await expect(source).toHaveAttribute('href', `/documents/${d.id}?page=1`);
  await source.click();
  await expect(page.getByLabel('Source text')).toContainText(term);
  await page.goto('/search');
  await input.fill(term);
  await page.getByLabel('Search mode').selectOption('hybrid');
  const responded = page.waitForResponse((r) => r.url().includes(`${api}/search?`));
  await page.getByRole('button', { name: 'Search pages' }).click();
  const result = (await (await responded).json()) as SearchResponse;
  if (process.env.LEDGERLENS_DISABLE_SEMANTIC === '1') expect(result.engine).toMatch(/fallback/);
  else if (process.env.UI_TEST_EXPECT_SEMANTIC === '1') expect(result.engine).toBe('hybrid');
  await expect(page.getByRole('region', { name: 'Search results' })).toContainText(result.engine);
  await noOverflow(page);
});
