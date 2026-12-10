import type { APIRequestContext, Page } from '@playwright/test';
import { expect } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { DocumentDetail, UploadResult } from '../lib/types';

export const api = '/api/v1';
export const unique = () => randomUUID().slice(0, 8);
export const csv = (num: string, supplier = 'Source Review Ltd', total = '83.00') => ({
  name: `${num}.csv`,
  mimeType: 'text/csv',
  buffer: Buffer.from(
    `Invoice Number,Invoice Date,Supplier Name,Customer Name,Subtotal,Tax,Total,Currency,Due Date,Note\n${num},2025-05-01,${supplier},Review Office,75.00,8.00,${total},USD,2025-06-01,https://example.invalid/untrusted-bill-link\n`,
  ),
});
export const corpusFile = (path: string, mimeType: string, name: string) => ({
  name,
  mimeType,
  buffer: readFileSync(resolve('../evaluation/fixtures', path)),
});
export async function mutationHeaders(req: APIRequestContext) {
  const session = await req.get(`${api}/session`);
  expect(session.status()).toBe(200);
  const { csrf_token } = await session.json();
  expect(typeof csrf_token).toBe('string');
  return { Origin: new URL(session.url()).origin, 'X-CSRF-Token': csrf_token as string };
}
export async function upload(req: APIRequestContext, file: ReturnType<typeof csv>) {
  const r = await req.post(`${api}/documents`, {
    headers: await mutationHeaders(req),
    multipart: { files: file },
  });
  expect(r.status(), await r.text()).toBe(202);
  return ((await r.json()) as UploadResult).documents[0];
}
export async function finished(req: APIRequestContext, id: string, state = 'completed') {
  const url = `${api}/documents/${encodeURIComponent(id)}`;
  await expect
    .poll(async () => (await (await req.get(`${url}/status`)).json()).status, { timeout: 45_000 })
    .toBe(state);
  return (await (await req.get(url)).json()) as DocumentDetail;
}
export async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}
