import { expect, test } from './workspace';

// A server-rendered form must not accept keystrokes that React cannot observe yet.
test('search controls stay unavailable until the search form is interactive', async ({
  browser,
  baseURL,
  workspaceState,
}) => {
  const context = await browser.newContext({
    javaScriptEnabled: false,
    baseURL,
    storageState: workspaceState,
  });
  try {
    const page = await context.newPage();
    await page.goto('/search');
    await expect(page.getByLabel('Search terms')).toBeDisabled();
    await expect(page.getByLabel('Search mode')).toBeDisabled();
  } finally {
    await context.close();
  }
});
