import { test, expect } from './workspace';
import { csv, finished, upload, unique, noOverflow } from './live';

test('a narrow sheet preserves source rows and the invoice picker switches between actual records', async ({
  page,
  request,
}) => {
  const one = csv(`ROW-A-${unique()}`),
    other = csv(`ROW-B-${unique()}`, 'Second Source Ltd');
  const file = {
    ...one,
    buffer: Buffer.concat([one.buffer, Buffer.from(other.buffer.toString().split('\n')[1] + '\n')]),
  };
  const d = await upload(request, file);
  const doc = await finished(request, d.id);
  expect(doc.invoices).toHaveLength(2);
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto(`/documents/${d.id}`);
  await page
    .getByRole('combobox', { name: 'Invoice record', exact: true })
    .selectOption(doc.invoices[1].id);
  await expect(page.getByRole('region', { name: 'Invoice record' })).toContainText(
    doc.invoices[1].fields.invoice_number!,
  );
  const source = page.getByLabel('Source text');
  await expect(source).toContainText('Invoice Number');
  expect(await source.evaluate((el) => getComputedStyle(el).whiteSpace)).toBe('pre');
  await noOverflow(page);
});
