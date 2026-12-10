import { test, expect } from './workspace';
import { api, corpusFile, finished, upload, noOverflow } from './live';
import type { Comparison } from '../lib/types';

test('comparison selects real PDF and workbook invoices and shows the saved values and deltas', async ({
  page,
  request,
}) => {
  const left = await upload(
    request,
    corpusFile('demo/service-invoice.pdf', 'application/pdf', 'compare-source.pdf'),
  );
  const right = await upload(
    request,
    corpusFile(
      'demo/service-register.xlsx',
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      'compare-register.xlsx',
    ),
  );
  const [a, b] = await Promise.all([finished(request, left.id), finished(request, right.id)]);
  await page.goto('/reconciliation');
  await page.getByLabel('Left document').selectOption(left.id);
  await page.getByLabel('Left invoice').selectOption(a.invoices[0].id);
  await page.getByLabel('Right document').selectOption(right.id);
  await page.getByLabel('Right invoice').selectOption(b.invoices[0].id);
  const resp = page.waitForResponse(
    (r) => r.url().endsWith(`${api}/reconciliation`) && r.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Compare invoices' }).click();
  const r = await resp;
  expect(r.ok()).toBe(true);
  const result = (await r.json()) as Comparison & { id: string };
  const region = page.getByRole('region', { name: 'Comparison result' });
  for (const row of result.rows) {
    const tr = region.locator(`[data-field="${row.field}"]`);
    await expect(tr).toContainText(row.left ?? 'Not provided');
    await expect(tr).toContainText(row.right ?? 'Not provided');
    if (row.delta !== null) await expect(tr).toContainText(row.delta);
  }
  const saved = await request.get(`${api}/reconciliation/${result.id}`);
  expect((await saved.json()).rows).toEqual(result.rows);
  await noOverflow(page);
});
