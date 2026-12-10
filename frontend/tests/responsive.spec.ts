import { test, expect } from './workspace';
import { csv, unique, upload, finished, noOverflow } from './live';

test('queue and evidence desk remain usable at narrow mobile and tablet widths', async ({
  page,
  request,
}, info) => {
  const d = await upload(request, csv(`VIEW-${unique()}`));
  await finished(request, d.id);
  await page.setViewportSize(
    info.project.name === 'mobile' ? { width: 320, height: 720 } : { width: 800, height: 1000 },
  );
  await page.goto('/dashboard');
  await expect(page.getByRole('link', { name: d.filename, exact: true })).toBeVisible();
  await noOverflow(page);
  await page.getByRole('link', { name: d.filename, exact: true }).click();
  await expect(page.getByRole('region', { name: 'Invoice record' })).toBeVisible();
  await noOverflow(page);
});
