import { expect, test } from './workspace';
import { csv, finished, noOverflow, unique, upload } from './live';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';

const integrationApi = '/api/v1/integrations';
const admin =
  !!process.env.UI_TEST_USER &&
  (process.env.LEDGERLENS_INTEGRATION_ADMINS ?? '')
    .split(',')
    .map((name) => name.trim())
    .includes(process.env.UI_TEST_USER);

// Key issuance tests must never record a browser trace, video, or screenshot.
test.use({ trace: 'off', video: 'off', screenshot: 'off' });

test('operators can inspect all six HTTP recipes without contacting another service', async ({
  page,
  baseURL,
}) => {
  const outside: string[] = [];
  await page.route(/^https?:/, (route) => {
    const origin = new URL(route.request().url()).origin;
    if (origin === baseURL) return route.continue();
    outside.push(origin);
    return route.abort();
  });
  const response = await page.goto('/integrations');
  expect(response?.status()).toBe(200);
  await expect(page.getByRole('heading', { level: 1, name: 'Integration Center' })).toBeVisible();
  const recipes = page.getByRole('region', { name: 'Workflow recipes' });
  for (const name of ['CRM', 'Email', 'Make', 'Zapier', 'n8n', 'Power Automate']) {
    await recipes.getByLabel('Choose a recipe').selectOption({ label: name });
    await expect(recipes.getByRole('heading', { name, exact: true })).toBeVisible();
    await expect(recipes.locator('pre')).toContainText('Authorization: Bearer');
    await expect(recipes.locator('pre')).toContainText('/results');
    const download = page.waitForEvent('download');
    await recipes.getByRole('link', { name: 'Download .http' }).click();
    const file = await download;
    const filename = `${name.toLowerCase().replaceAll(' ', '-')}.http`;
    expect(file.suggestedFilename()).toBe(filename);
    const body = await readFile((await file.path())!, 'utf8');
    // Compare as booleans: even a regression inserting a credential must not dump it in a diff.
    expect(body === (await readFile(resolve('../examples/integrations', filename), 'utf8'))).toBe(true);
    expect(body === (await recipes.locator('pre').textContent())).toBe(true);
  }
  await noOverflow(page);
  expect(outside).toEqual([]);
});

test('key management follows the real operator permission', async ({ page, request, baseURL }) => {
  const metadata = await request.get(`${integrationApi}/keys`);
  expect(metadata.status()).toBe(200);
  expect((await metadata.json()).can_manage).toBe(admin);
  // A cookie session alone is not a machine credential, even for an administrator.
  expect((await request.get(`${integrationApi}/whoami`)).status()).toBe(403);
  await page.goto('/integrations');
  await expect(page.getByLabel('Workspace API base URL')).toHaveValue(`${baseURL}/api/v1`);
  const keys = page.getByRole('region', { name: 'Integration keys' });
  if (admin) {
    await expect(keys.getByRole('button', { name: 'Create key', exact: true })).toBeEnabled();
  } else {
    await expect(keys).toContainText('Only a designated integration administrator');
    await expect(keys.getByRole('button', { name: /create|revoke|replace/i })).toHaveCount(0);
    await expect(page.getByRole('region', { name: 'Key audit' })).toHaveCount(0);
  }
});

test('admin issues, checks, replaces and explicitly revokes a scoped key', async ({ page, request }) => {
  test.skip(!admin, 'Set LEDGERLENS_INTEGRATION_ADMINS=ui-reviewer before starting the isolated API.');
  const name = `Invoice sync ${unique()}`;
  await page.goto('/integrations');
  await page.getByRole('button', { name: 'Create key', exact: true }).click();
  const dialog = page.getByRole('dialog');
  const issue = dialog.getByRole('button', { name: 'Issue key', exact: true });
  await dialog.getByLabel('Key name').fill(name);
  await expect(issue).toBeDisabled();
  await dialog.getByRole('checkbox', { name: /events:read/ }).check();
  await dialog.getByLabel('Expires in days').fill('91');
  await expect(issue).toBeDisabled();
  await dialog.getByLabel('Expires in days').fill('7');
  await issue.click();

  // Do not read the secret into the test process or reveal/copy it on screen.
  // The API-issued value is consumed only by the app's cookie-free identity check.
  const checked = page.waitForResponse((r) => new URL(r.url()).pathname === `${integrationApi}/whoami`);
  await dialog.getByRole('button', { name: 'Test connection' }).click();
  expect((await checked).status()).toBe(200);
  await expect(dialog.getByRole('status').filter({ hasText: 'Connection verified' })).toBeVisible();
  await dialog.getByRole('button', { name: 'Done' }).click();
  await page.reload();
  const row = page.getByRole('article', { name, exact: true });
  await expect(row).toContainText('events:read');
  await expect(row).toContainText('Active');
  await expect(row).not.toContainText('Not used yet');
  await expect(page.getByRole('button', { name: 'Show key' })).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);

  await row.getByRole('button', { name: 'Issue replacement' }).click();
  await expect(dialog.getByRole('checkbox', { name: /events:read/ })).toBeChecked();
  await dialog.getByLabel('Key name').fill(`${name} replacement`);
  await issue.click();
  await dialog.getByRole('button', { name: 'Test connection' }).click();
  await expect(dialog.getByRole('status').filter({ hasText: 'Connection verified' })).toBeVisible();
  await dialog.getByRole('button', { name: 'Done' }).click();
  await expect(row).toContainText('Active'); // issuing a replacement is not a revocation
  await row.getByRole('button', { name: 'Revoke', exact: true }).click();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(row).toContainText('Active');
  await row.getByRole('button', { name: 'Revoke', exact: true }).click();
  await dialog.getByRole('button', { name: 'Confirm revocation' }).click();
  await expect(row).toContainText('Revoked');
  await expect(page.getByRole('article', { name: `${name} replacement`, exact: true })).toContainText(
    'Active',
  );
  const listing = (await (await request.get(`${integrationApi}/keys`)).json()).keys as {
    name: string;
    scopes: string[];
    revoked_at: string | null;
    created_at: string;
    expires_at: string;
  }[];
  const key = listing.find((k) => k.name === name)!;
  expect(key.scopes).toEqual(['events:read']);
  expect(Boolean(key.revoked_at)).toBe(true);
  expect(Date.parse(key.expires_at) - Date.parse(key.created_at)).toBe(7 * 86_400_000);
  expect(Object.hasOwn(key, 'secret')).toBe(false);
  await expect(page.getByRole('region', { name: 'Key audit' })).toContainText('key_revoke');
  await noOverflow(page);
});

test('the event preview follows the server cursor without document contents', async ({
  page,
  request,
}) => {
  const doc = await upload(request, csv(`EV-${unique()}`));
  await finished(request, doc.id);
  // The isolated DB may already contain pages of older events from the full UI suite.
  // Compare against the actual first page, not a hard-coded delivery ID or length.
  const url = `${integrationApi}/events?after=0&limit=10`;
  const read = await request.get(url);
  expect(read.status()).toBe(200);
  const { events, next_cursor, has_more } = await read.json();
  expect(events.length).toBeGreaterThan(0);
  await page.goto('/integrations');
  const feed = page.getByRole('region', { name: 'Event feed preview' });
  await feed.getByRole('button', { name: 'Preview events' }).click();
  await expect(feed).toContainText(`Next cursor: ${next_cursor}`);
  for (const event of events) {
    const delivery = feed.getByRole('listitem').filter({ hasText: `#${event.id} · ` });
    await expect(delivery).toContainText(event.stage);
    await expect(delivery.getByRole('link')).toHaveAttribute('href', `/documents/${event.document_id}`);
  }
  await expect(feed).not.toContainText(doc.filename);
  const next = page.waitForResponse((r) => {
    const url = new URL(r.url());
    return (
      url.pathname === `${integrationApi}/events` &&
      url.searchParams.get('after') === String(next_cursor)
    );
  });
  await feed.getByRole('button', { name: has_more ? 'Next page' : 'Check for newer events' }).click();
  expect((await next).status()).toBe(200);
  await feed.getByRole('button', { name: 'Close preview' }).click();
  await expect(feed.getByRole('listitem')).toHaveCount(0);
});
