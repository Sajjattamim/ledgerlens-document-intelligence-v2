import { expect, test } from './workspace';

const activity = '/api/v1/auth/activity';
test.use({ trace: 'off', screenshot: 'off', video: 'off' });

test('only visible reviewer input sends a throttled, CSRF-protected activity signal', async ({
  page,
  baseURL,
  hasTouch,
}) => {
  let signals = 0;
  page.on('request', (req) => {
    if (new URL(req.url()).pathname === activity) signals++;
  });
  await page.clock.install();
  await page.goto('/dashboard');
  await expect(page.getByTestId('total-documents')).not.toHaveText('—');
  // Observe a real passive register poll after moving past the signal's cooldown.
  async function idlePoll() {
    const poll = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/v1/documents');
    await page.clock.fastForward('02:00');
    expect((await poll).status()).toBe(200);
  }
  await page.dispatchEvent('main', 'pointerdown'); // Scripted input isn't reviewer activity.
  await idlePoll();
  expect(signals).toBe(0);

  const receipt = () =>
    page.waitForResponse((r) => new URL(r.url()).pathname === activity, { timeout: 5000 });
  const first = receipt();
  await page.keyboard.press('Tab');
  const response = await first;
  expect(response.status()).toBe(204);
  expect(response.request().method()).toBe('POST');
  expect(response.request().postData() === null).toBe(true);
  expect(Boolean(await response.request().headerValue('authorization'))).toBe(false);
  expect(await response.request().headerValue('origin')).toBe(baseURL);
  expect(Boolean(await response.request().headerValue('x-csrf-token'))).toBe(true);
  await page.keyboard.press('Tab');
  await page.mouse.click(1, 1);
  await idlePoll();
  expect(signals).toBe(1); // No trailing timer or unattended renewal.

  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
  });
  await page.keyboard.press('Tab');
  await page.evaluate(() => Reflect.deleteProperty(document, 'visibilityState'));
  await page.dispatchEvent('main', 'keydown');
  await idlePoll();
  expect(signals).toBe(1);
  const second = receipt();
  if (hasTouch) await page.touchscreen.tap(1, 1);
  else await page.mouse.click(1, 1);
  expect((await second).status()).toBe(204);
  expect(signals).toBe(2);

  await page.goto('/');
  await page.keyboard.press('Tab');
  await page.goto('/login');
  await page.keyboard.press('Tab');
  expect(signals).toBe(2);
});
