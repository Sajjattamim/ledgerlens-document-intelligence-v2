import { expect, test } from './workspace';
import { mutationHeaders, unique } from './live';

const keysPath = '/api/v1/integrations/keys';
const pageSize = 10;
test.use({ trace: 'off', video: 'off', screenshot: 'off' });

test('an older active key stays revocable while paging inactive history', async ({ page, request }) => {
  const admins = (process.env.LEDGERLENS_INTEGRATION_ADMINS ?? '').split(',').map((n) => n.trim());
  test.skip(
    !admins.includes(process.env.UI_TEST_USER!),
    'This scenario needs the isolated integration admin.',
  );
  const headers = await mutationHeaders(request);
  const prefix = `Inventory ${unique()}`;
  const live = `${prefix} live`;
  const other = `${prefix} refresh`;
  const archived = Array.from({ length: pageSize + 1 }, (_, i) => `${prefix} retired ${i}`);
  for (const name of [live, other, ...archived]) {
    const result = await request.post(keysPath, {
      headers,
      data: { name, scopes: ['events:read'], expires_in_days: 7 },
    });
    expect(result.status()).toBe(201);
    await result.dispose(); // Do not read the one-time issuance body, even in the test process.
  }
  const { keys } = (await (await request.get(keysPath)).json()) as {
    keys: { name: string; id: string }[];
  };
  const ids = new Map(keys.map((k) => [k.name, k.id]));
  for (const name of archived) {
    expect((await request.post(`${keysPath}/${ids.get(name)}/revoke`, { headers })).status()).toBe(200);
  }

  await page.goto('/integrations');
  const active = page.getByRole('region', { name: 'Active keys', exact: true });
  const history = page.getByRole('region', { name: 'Inactive key history', exact: true });
  const old = active.getByRole('article', { name: live, exact: true });
  const newest = history.getByRole('article', { name: archived[pageSize], exact: true });
  const oldest = history.getByRole('article', { name: archived[0], exact: true });
  const prev = history.getByRole('button', { name: 'Previous inactive keys' });
  const next = history.getByRole('button', { name: 'Next inactive keys' });
  await expect(old.getByRole('button', { name: 'Revoke', exact: true })).toBeEnabled();
  await expect(history.getByRole('article')).toHaveCount(pageSize);
  await expect(newest).toContainText('Revoked');
  await expect(oldest).toHaveCount(0);
  await expect(prev).toBeDisabled();
  // Losing a history read must not take away the already-loaded active register.
  await page.route(
    (url) => url.pathname === keysPath && url.searchParams.has('inactive_cursor'),
    (route) => route.abort(),
    { times: 1 },
  );
  await next.click();
  const problem = history.getByRole('alert');
  await expect(problem).toContainText('Could not load inactive history');
  await expect(old.getByRole('button', { name: 'Revoke', exact: true })).toBeEnabled();
  await expect(next).toBeDisabled();
  const secondRead = page.waitForResponse((r) => {
    const url = new URL(r.url());
    return r.ok() && url.pathname === keysPath && url.searchParams.has('inactive_cursor');
  });
  await problem.getByRole('button', { name: 'Retry' }).click();
  const second = await (await secondRead).json();
  await expect(oldest).toContainText('Revoked');
  await expect(newest).toHaveCount(0); // replace, don't append or fetch the entire history
  await expect(next).toBeEnabled({ enabled: second.next_inactive_cursor !== null });

  await old.getByRole('button', { name: 'Revoke', exact: true }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm revocation' }).click();
  await expect(old).toHaveCount(0);
  await expect(history.getByRole('article', { name: live, exact: true })).toContainText('Revoked');
  // A separate revocation should be reflected in both groups by an explicit refresh.
  await expect(active.getByRole('article', { name: other, exact: true })).toBeVisible();
  expect((await request.post(`${keysPath}/${ids.get(other)}/revoke`, { headers })).status()).toBe(200);
  await page.getByRole('button', { name: 'Refresh keys' }).click();
  await expect(active.getByRole('article', { name: other, exact: true })).toHaveCount(0);
  await expect(history.getByRole('article', { name: other, exact: true })).toContainText('Revoked');
  await expect(oldest).toBeVisible();
  await prev.click();
  await expect(newest).toBeVisible();
  await expect(oldest).toHaveCount(0);
  await expect(old).toHaveCount(0);
  await expect(prev).toBeDisabled();
});
