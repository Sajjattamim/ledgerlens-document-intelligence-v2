import { expect, test } from '@playwright/test';

// Exercise the real API behind the external Next rewrite. The API's expected
// Origin is the UI listener, NOT the private upstream's host and port.
test('direct Next preserves the configured browser origin for login and logout', async ({
  request,
  baseURL,
}) => {
  expect(process.env.LEDGERLENS_ORIGIN).toBe(baseURL);
  const signedIn = await request.post('/api/v1/auth/login', {
    headers: { Origin: baseURL!, 'X-LedgerLens-Request': 'browser' },
    data: { username: process.env.UI_TEST_USER, password: process.env.UI_TEST_SECRET },
  });
  expect(signedIn.status()).toBe(200);
  const session = await request.get('/api/v1/session');
  expect(session.status()).toBe(200);
  const state = await session.json();
  expect(state.user).toBe(process.env.UI_TEST_USER);
  const loggedOut = await request.post('/api/v1/auth/logout', {
    headers: { Origin: baseURL!, 'X-CSRF-Token': state.csrf_token },
  });
  expect(loggedOut.status()).toBe(204);
  expect((await request.get('/api/v1/session')).status()).toBe(401);
});
