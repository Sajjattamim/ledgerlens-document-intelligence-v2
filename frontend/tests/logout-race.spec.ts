import { expect, test, type Page } from '@playwright/test';

// These are real API requests. Hold their responses to reproduce a previously timing-dependent
// race: an activity request returns 401 while the browser still awaits a successful logout.
test.use({ trace: 'off', video: 'off', screenshot: 'off' });

function gate() {
  let open!: () => void;
  const wait = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { wait, open };
}

async function verifyRace(page: Page, baseURL: string, delivery: 'success' | '503' | 'offline') {
  const posted = await page.request.post('/api/v1/auth/login', {
    headers: { Origin: baseURL!, 'X-LedgerLens-Request': 'browser' },
    data: { username: process.env.UI_TEST_USER, password: process.env.UI_TEST_SECRET },
  });
  expect(posted.status()).toBe(200);
  const revoked = gate();
  const handled = gate();
  let loginNavigation = false;
  let replyReleased = false;
  let redirectedBeforeLogoutReply = false;
  let lateStatus: number | undefined;
  let logoutStatus: number | undefined;
  await page.exposeFunction('lateActivityDelivered', handled.open);
  await page.addInitScript(() => {
    const original = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const response = await original(...args);
      if (response.status === 401 && new URL(response.url).pathname === '/api/v1/auth/activity') {
        // The app's request promise settles in a microtask before this notification.
        setTimeout(
          () => (window as Window & { lateActivityDelivered?: () => void }).lateActivityDelivered?.(),
          0,
        );
      }
      return response;
    };
  });
  await page.goto('/search');
  await expect(page.getByLabel('Search terms')).toBeEditable();
  page.on('request', (request) => {
    if (request.isNavigationRequest() && new URL(request.url()).pathname === '/login') {
      loginNavigation = true;
      if (!replyReleased) redirectedBeforeLogoutReply = true;
      handled.open();
    }
  });
  await page.route('**/api/v1/auth/activity', async (route) => {
    await revoked.wait;
    const real = await route.fetch();
    lateStatus = real.status();
    await route.fulfill({ response: real });
  });
  await page.route('**/api/v1/auth/logout', async (route) => {
    try {
      const real = await route.fetch();
      logoutStatus = real.status();
      revoked.open();
      await handled.wait;
      replyReleased = true;
      if (delivery === 'success') await route.fulfill({ response: real });
      else if (delivery === '503') await route.fulfill({ status: 503, body: 'Unavailable' });
      else await route.abort('failed');
    } finally {
      revoked.open();
    }
  });
  try {
    const activity = page.waitForRequest((r) => new URL(r.url()).pathname === '/api/v1/auth/activity');
    await page.keyboard.press('Tab');
    await activity;
    await page.getByRole('button', { name: 'Sign out' }).click();
    await expect.poll(() => logoutStatus).toBe(204);
    await expect.poll(() => lateStatus).toBe(401);
    if (delivery === 'success') {
      await expect(page).toHaveURL(`${baseURL}/`);
      expect(loginNavigation).toBe(false);
    } else {
      await expect(page).toHaveURL(
        (url) => url.pathname === '/login' && url.searchParams.get('next') === '/search',
      );
      expect(loginNavigation).toBe(true);
    }
    expect(redirectedBeforeLogoutReply).toBe(false);
    expect((await page.request.get('/api/v1/session')).status()).toBe(401);
  } finally {
    revoked.open();
    handled.open();
  }
}

test('a late activity 401 cannot replace the explicit sign-out destination', async ({
  page,
  baseURL,
}) => {
  await verifyRace(page, baseURL!, 'success');
});

for (const delivery of ['503', 'offline'] as const) {
  test(`a failed sign-out replays an observed expiry (${delivery})`, async ({ page, baseURL }) => {
    await verifyRace(page, baseURL!, delivery);
  });
}

test('failed sign-out without observed expiry preserves a valid session and can be retried', async ({
  page,
  baseURL,
}) => {
  const login = await page.request.post('/api/v1/auth/login', {
    headers: { Origin: baseURL!, 'X-LedgerLens-Request': 'browser' },
    data: { username: process.env.UI_TEST_USER, password: process.env.UI_TEST_SECRET },
  });
  expect(login.status()).toBe(200);
  await page.goto('/search');
  await page.route(
    '**/api/v1/auth/logout',
    (route) => route.fulfill({ status: 503, body: 'Unavailable' }),
    { times: 1 },
  );
  const signOut = page.getByRole('button', { name: 'Sign out' });
  await signOut.click();
  await expect(page.locator('.sign-out [role="alert"]')).toBeVisible();
  await expect(page).toHaveURL(`${baseURL}/search`);
  expect((await page.request.get('/api/v1/session')).status()).toBe(200);
  await signOut.click();
  await expect(page).toHaveURL(`${baseURL}/`);
  expect((await page.request.get('/api/v1/session')).status()).toBe(401);
});
