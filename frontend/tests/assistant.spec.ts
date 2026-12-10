import { expect, test } from './workspace';
import { noOverflow } from './live';
import AxeBuilder from '@axe-core/playwright';

test('private chat uses local shortcuts, respects language and returns focus', async ({ page }) => {
  const calls: Record<string, unknown>[] = [];
  page.on('request', (r) => {
    if (new URL(r.url()).pathname === '/api/v1/assistant/chat') calls.push(r.postDataJSON());
  });
  await page.goto('/dashboard');
  const open = page.getByRole('button', { name: 'Open workspace assistant' });
  await open.click();
  const dialog = page.getByRole('dialog', { name: 'Workspace assistant' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Send message' })).toBeDisabled();
  await dialog.getByLabel('Reply language').selectOption('bn');
  await dialog.getByRole('button', { name: 'Queue summary' }).click();
  await expect(dialog.getByText(/মোট নথি/)).toBeVisible();
  await dialog.getByLabel('Reply language').selectOption('es');
  await dialog.getByRole('textbox', { name: 'Message' }).fill('cola');
  await dialog.getByRole('button', { name: 'Send message' }).click();
  await expect(dialog.getByText(/En cola:/)).toBeVisible();
  expect(calls).toEqual([
    { topic: 'queue', language: 'bn' },
    { message: 'cola', language: 'es', use_azure: false },
  ]);
  await noOverflow(page);
  const audit = await new AxeBuilder({ page }).include('.wa-dialog').withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(audit.violations.map(v => v.id)).toEqual([]);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(open).toBeFocused();
});

test('only the typed turn with fresh opt-in can request cloud interpretation', async ({ page }) => {
  // Simulate configuration only, never inference. The isolated API has its LLM disabled.
  await page.route('**/api/v1/assistant/status', (route) =>
    route.fulfill({
      json: {
        azure_configured: true,
        azure_active: true,
        configured_model: 'gpt-4.1',
        inference_verified: false,
      },
    }),
  );
  const sent: Record<string, unknown>[] = [];
  page.on('request', (r) => {
    if (r.url().endsWith('/assistant/chat')) sent.push(r.postDataJSON());
  });
  await page.goto('/review');
  await page.getByRole('button', { name: 'Open workspace assistant' }).click();
  const pane = page.getByRole('dialog', { name: 'Workspace assistant' });
  const consent = pane.getByLabel(/Send only this typed message to Azure/);
  const input = pane.getByRole('textbox', { name: 'Message' });
  await expect(consent).toBeDisabled();
  await input.fill('a synthetic question');
  await consent.check();
  await input.fill('changed synthetic question');
  await expect(consent).not.toBeChecked();
  await consent.check();
  await pane.getByRole('button', { name: 'Queue summary' }).click();
  await expect(pane.getByText(/Flagged for review:/)).toBeVisible();
  await expect(consent).not.toBeChecked();
  expect(sent).toEqual([{ language: 'auto', topic: 'queue' }]);
  await consent.check();
  await pane.getByRole('button', { name: 'Send message' }).click();
  await expect(pane.getByText(/Azure did not complete this request/)).toBeVisible();
  expect(sent.at(-1)).toEqual({
    language: 'auto',
    message: 'changed synthetic question',
    use_azure: true,
  });
  await expect(consent).not.toBeChecked();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Open workspace assistant' }).click();
  await expect(page.getByRole('log')).toBeEmpty();
  await expect(page.getByRole('textbox', { name: 'Message' })).toBeEmpty();
});

test('public pages never render or initialize the assistant', async ({ browser, baseURL }) => {
  const anon = await browser.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  try {
    const page = await anon.newPage();
    expect((await anon.request.get('/api/v1/assistant/status')).status()).toBe(401);
    const assistantRequests: string[] = [];
    page.on('request', (r) => {
      if (r.url().includes('/api/v1/assistant/')) assistantRequests.push(r.url());
    });
    for (const path of ['/', '/login', '/dashboard']) {
      await page.goto(path);
      if (path === '/dashboard') await expect(page).toHaveURL(/\/login\?next=/);
      await expect(page.getByRole('button', { name: 'Open workspace assistant' })).toHaveCount(0);
    }
    expect(assistantRequests).toEqual([]);
  } finally {
    await anon.close();
  }
});
