import { test, expect } from './workspace';
import { csv, finished, unique, upload, noOverflow } from './live';

test('a reviewer can clear an uncertain value without turning it into a numeric zero', async ({
  page,
  request,
}) => {
  const d = await upload(request, csv(`NULL-${unique()}`));
  const doc = await finished(request, d.id);
  await page.goto(`/documents/${d.id}`);
  await page.getByRole('button', { name: 'Edit invoice' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Subtotal', { exact: true }).fill('');
  await dialog.getByLabel('Reason for correction').fill('Subtotal is not supported by the source.');
  await dialog.getByRole('button', { name: 'Save correction' }).click();
  await expect(dialog).not.toBeVisible();
  const inv = await (await request.get(`/api/v1/invoices/${doc.invoices[0].id}`)).json();
  expect(inv.fields.subtotal).toBeNull();
  await expect(
    page.locator('.field-list > div').filter({ has: page.locator('dt', { hasText: /^Subtotal$/ }) }),
  ).toContainText('Not provided');
  await expect(page.locator('.checks')).toContainText(
    inv.issues.find((i: { field: string }) => i.field === 'subtotal').message,
  );
  await noOverflow(page);
});
