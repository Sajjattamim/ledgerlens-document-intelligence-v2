import { test, expect } from './workspace';
import { api, csv, finished, unique, upload, noOverflow } from './live';

test('semantic mode displays the real engine or its explicit unavailable response', async ({
  page,
  request,
}) => {
  const d = await upload(request, csv(`VECTOR-${unique()}`));
  await finished(request, d.id);
  await page.goto('/search');
  await page.getByLabel('Search terms').fill('billing charges');
  await page.getByLabel('Search mode').selectOption('semantic');
  const response = page.waitForResponse(
    (r) =>
      r.url().includes(`${api}/search?`) && new URL(r.url()).searchParams.get('mode') === 'semantic',
  );
  await page.getByRole('button', { name: 'Search pages' }).click();
  const r = await response;
  const body = await r.json();
  if (process.env.LEDGERLENS_DISABLE_SEMANTIC === '1') expect(r.status()).toBe(503);
  else if (process.env.UI_TEST_EXPECT_SEMANTIC === '1') {
    expect(r.status()).toBe(200);
    expect(body.engine).toBe('semantic');
  }
  if (r.ok())
    await expect(page.getByRole('region', { name: 'Search results' })).toContainText(body.engine);
  else {
    expect(r.status()).toBe(503);
    await expect(page.getByRole('main').getByRole('alert')).toContainText(body.detail);
  }
  await noOverflow(page);
});
