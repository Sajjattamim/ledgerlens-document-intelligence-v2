import { test, expect } from './workspace';
import { api, corpusFile, csv, finished, noOverflow, unique, upload } from './live';
import type { Comparison, Invoice } from '../lib/types';

// The normal UI harness runs only against a new loopback workspace and real worker.
test('counterparts stay suggestions until the reviewer chooses and saves a comparison', async ({
  page,
  request,
}) => {
  const left = await upload(
    request,
    corpusFile('demo/service-invoice.pdf', 'application/pdf', 'discovery-source.pdf'),
  );
  const book = await upload(
    request,
    corpusFile(
      'demo/service-register.xlsx',
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      'discovery-register.xlsx',
    ),
  );
  const copy = await upload(
    request,
    corpusFile('documents/service-copy.pdf', 'application/pdf', 'discovery-copy.pdf'),
  );
  const lone = await upload(request, csv(`LONE-${unique()}`, 'Isolated Harbour Workshop'));
  const [a, b, c, alone] = await Promise.all(
    [left, book, copy, lone].map((doc) => finished(request, doc.id)),
  );
  const read = async (id: string): Promise<Invoice> => {
    const r = await request.get(`${api}/invoices/${id}`);
    expect(r.ok()).toBe(true);
    return r.json();
  };
  const leftId = a.invoices[0].id,
    rightId = b.invoices[0].id;
  const before = await Promise.all([read(leftId), read(rightId)]);
  const writes: string[] = [];
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname;
    if (
      path.startsWith(api + '/') &&
      path !== `${api}/auth/activity` &&
      !['GET', 'HEAD'].includes(r.method())
    )
      writes.push(`${r.method()} ${path}`);
  });

  await page.goto('/reconciliation');
  const leftDoc = page.getByLabel('Left document'),
    leftInvoice = page.getByLabel('Left invoice');
  const rightDoc = page.getByLabel('Right document'),
    rightInvoice = page.getByLabel('Right invoice');
  const panel = page.getByRole('region', { name: 'Counterpart suggestions' });
  const compare = page.getByRole('button', { name: 'Compare invoices' });
  await leftDoc.selectOption(lone.id);
  await leftInvoice.selectOption(alone.invoices[0].id);
  await expect(panel).toContainText('No counterpart suggested');
  await expect(rightDoc).toHaveValue('');
  await expect(compare).toBeDisabled();

  await leftDoc.selectOption(left.id);
  await leftInvoice.selectOption(leftId);
  await expect(panel).toContainText('Ambiguous counterparts');
  const choices = panel.getByRole('listitem');
  const register = choices.filter({ hasText: b.filename });
  await expect(choices.filter({ hasText: c.filename })).toBeVisible();
  await expect(register).toContainText('Invoice number');
  await expect(register).toContainText(before[1].fields.total!);
  await expect(rightDoc).toHaveValue('');
  await expect(compare).toBeDisabled();
  await expect(page.getByRole('link', { name: 'Saved comparison' })).toHaveCount(0);
  await register.getByRole('button', { name: 'Use as right invoice' }).click();
  await expect(rightDoc).toHaveValue(book.id);
  await expect(rightInvoice).toHaveValue(rightId);
  await expect(compare).toBeEnabled();
  expect(writes).toEqual([]);
  await noOverflow(page);

  const response = page.waitForResponse(
    (r) => new URL(r.url()).pathname === `${api}/reconciliation` && r.request().method() === 'POST',
  );
  await compare.click();
  const saved = await response;
  expect(saved.ok()).toBe(true);
  expect(saved.request().postDataJSON()).toEqual({ left_id: leftId, right_id: rightId });
  const result = (await saved.json()) as Comparison & { id: string };
  const persisted = await request.get(`${api}/reconciliation/${result.id}`);
  expect(await persisted.json()).toMatchObject({
    left_id: leftId,
    right_id: rightId,
    left_version: before[0].version,
    right_version: before[1].version,
    status: 'mismatch',
    rows: result.rows,
  });
  const total = page.getByRole('region', { name: 'Comparison result' }).locator('[data-field="total"]');
  await expect(total).toContainText(before[0].fields.total!);
  await expect(total).toContainText(before[1].fields.total!);
  await expect(page.getByRole('link', { name: 'Saved comparison' })).toBeVisible();
  expect(writes).toEqual([`POST ${api}/reconciliation`]);
  expect(await Promise.all([read(leftId), read(rightId)])).toEqual(before);
});
