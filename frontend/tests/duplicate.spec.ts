import { test, expect } from './workspace';
import { csv, unique } from './live';

test('duplicate upload receipts point to the original record without adding another job', async ({
  page,
  request,
}) => {
  const one = csv(`DUP-${unique()}`),
    two = { ...one, name: `copy-${one.name}` };
  const before = (await (await request.get('/api/v1/documents')).json()).summary.total;
  await page.goto('/dashboard');
  await page.getByRole('button', { name: 'Upload documents' }).click();
  await page.getByLabel('Choose files').setInputFiles([one, two]);
  await page.getByRole('button', { name: 'Submit files' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Already on file');
  const first = await dialog.getByRole('link', { name: one.name, exact: true }).getAttribute('href');
  expect(first).toMatch(/^\/documents\/.+/);
  await expect(dialog.getByRole('link', { name: two.name, exact: true })).toHaveAttribute(
    'href',
    first!,
  );
  const after = (await (await request.get('/api/v1/documents')).json()).summary.total;
  expect(after).toBe(before + 1);
});
