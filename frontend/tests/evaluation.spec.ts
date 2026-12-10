import { test, expect } from './workspace';
import { noOverflow } from './live';

test('evaluation renders only the report returned by the workspace', async ({ page, request }) => {
  const response = await request.get('/api/v1/evaluation');
  expect(response.ok()).toBe(true);
  const data = await response.json();
  await page.goto('/evaluation');
  if (data.available) {
    for (const name of Object.keys(data.report.cohorts ?? {}))
      await expect(page.getByRole('heading', { name: new RegExp(`^${name}$`, 'i') })).toBeVisible();
    await page.getByText('Full evaluation JSON', { exact: true }).click();
    expect(JSON.parse(await page.getByLabel('Evaluation JSON').innerText())).toEqual(data.report);
  } else {
    await expect(page.getByRole('heading', { name: 'No evaluation published' })).toBeVisible();
  }
  await noOverflow(page);
});
