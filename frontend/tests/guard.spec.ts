import { test, expect } from '@playwright/test';

const routes = [
  '/dashboard',
  '/documents/doc-1?page=2&invoice=inv-1',
  '/review',
  '/search',
  '/reconciliation?result=saved-1',
  '/evaluation',
  '/evaluation/training',
  '/integrations',
];

test('Next protects every private entry point before serving HTML, retaining the local return path', async ({
  request,
  baseURL,
}) => {
  for (const path of routes) {
    const response = await request.get(path, { maxRedirects: 0 });
    expect([303, 307]).toContain(response.status());
    const dest = new URL(response.headers().location, baseURL);
    expect(dest.origin).toBe(baseURL);
    expect(dest.pathname).toBe('/login');
    expect(dest.searchParams.get('next')).toBe(path);
    expect(response.headers()['cache-control']).toMatch(/no-store/);
    expect(response.headers()['www-authenticate'] ?? '').not.toMatch(/Basic/i);
    expect(await response.text()).not.toContain('Upload documents');
  }
});

test('a stale session cookie does not unlock the SSR dashboard', async ({ request, baseURL }) => {
  const response = await request.get('/dashboard', {
    maxRedirects: 0,
    headers: { Cookie: '__Host-ledgerlens_session=expired-fixture' },
  });
  expect([303, 307]).toContain(response.status());
  expect(new URL(response.headers().location, baseURL).pathname).toBe('/login');
});

test('an explicit Basic API client still works without enabling a browser challenge', async ({
  request,
}) => {
  const basic = Buffer.from(`${process.env.UI_TEST_USER}:${process.env.UI_TEST_SECRET}`).toString(
    'base64',
  );
  const response = await request.get('/api/v1/documents', {
    headers: { Authorization: `Basic ${basic}` },
  });
  expect(response.status()).toBe(200);
  expect(Array.isArray((await response.json()).documents)).toBe(true);
});
