import { test, expect } from './workspace';
import { api, csv, upload, finished, unique, corpusFile, noOverflow, mutationHeaders } from './live';

test('version conflict preserves the draft and requires an explicit reload before resubmitting', async ({
  page,
  request,
}) => {
  const d = await upload(request, csv(`CONFLICT-${unique()}`));
  const doc = await finished(request, d.id);
  const inv = doc.invoices[0];
  await page.goto(`/documents/${d.id}`);
  await page.getByRole('button', { name: 'Edit invoice' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Total', { exact: true }).fill('85.01');
  await dialog.getByLabel('Reason for correction').fill('Read source a second time');
  const newer = await request.patch(`${api}/invoices/${inv.id}`, {
    headers: await mutationHeaders(request),
    data: { version: inv.version, reason: 'Concurrent operator check', changes: { total: '85.02' } },
  });
  expect(newer.ok()).toBe(true);
  await dialog.getByRole('button', { name: 'Save correction' }).click();
  await expect(dialog.getByRole('alert')).toContainText('newer revision');
  await expect(dialog.getByLabel('Total', { exact: true })).toHaveValue('85.01');
  await expect(dialog.getByRole('button', { name: 'Save correction' })).toBeDisabled();
  await dialog.getByRole('button', { name: 'Reload latest revision' }).click();
  await expect(dialog.getByLabel('Total', { exact: true })).toHaveValue('85.02');
});

test('native source uses an authenticated PNG preview and source text is selectable', async ({
  page,
  request,
}) => {
  const d = await upload(
    request,
    corpusFile('demo/service-invoice.pdf', 'application/pdf', 'compare-source.pdf'),
  );
  const doc = await finished(request, d.id);
  await page.goto(`/documents/${d.id}`);
  const img = page.getByRole('img', { name: /Source preview/ });
  await expect(img).toBeVisible();
  await expect
    .poll(async () => img.evaluate((el) => (el as HTMLImageElement).naturalWidth))
    .toBeGreaterThan(0);
  await page.getByRole('button', { name: 'Page text', exact: true }).click();
  await expect(page.getByLabel('Source text')).toContainText(doc.invoices[0].fields.invoice_number!);
  await noOverflow(page);
});
