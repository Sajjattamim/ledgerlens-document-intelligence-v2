import { test, expect } from './workspace';
import { api, csv, unique, noOverflow } from './live';
import type { Queue, UploadResult } from '../lib/types';

test('batch upload returns real receipts and filters and counts reflect the server', async ({
  page,
  request,
}) => {
  const id = unique(),
    first = csv(`QA-${id}`),
    second = csv(`QB-${id}`);
  await page.goto('/dashboard');
  await page.getByRole('button', { name: 'Upload documents' }).click();
  await page.getByLabel('Choose files').setInputFiles([first, second]);
  const created = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith(`${api}/documents`),
  );
  await page.getByRole('button', { name: 'Submit files' }).click();
  const r = await created;
  expect(r.status(), await r.text()).toBe(202);
  const receipt = (await r.json()) as UploadResult;
  expect(receipt.documents).toHaveLength(2);
  await expect(page.getByRole('dialog').getByRole('link', { name: first.name })).toHaveAttribute(
    'href',
    `/documents/${receipt.documents[0].id}`,
  );
  await page.getByRole('button', { name: 'Done' }).click();
  await expect(page.getByRole('link', { name: first.name, exact: true })).toBeVisible();
  const q = (await (await request.get(`${api}/documents`)).json()) as Queue;
  await expect(page.getByTestId('total-documents')).toHaveText(String(q.summary.total));
  const filtered = page.waitForResponse((r) => new URL(r.url()).searchParams.get('status') === 'failed');
  await page.getByLabel('Processing status').selectOption('failed');
  const response = await filtered;
  expect(response.ok()).toBe(true);
  const filteredRows = (await response.json()) as Queue;
  await expect(page.locator('.doc-link')).toHaveText(filteredRows.documents.map((d) => d.filename));
  await noOverflow(page);
});
