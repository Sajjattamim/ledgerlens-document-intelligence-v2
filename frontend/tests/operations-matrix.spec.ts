import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { api, csv, finished, noOverflow, unique, upload } from './live';
import { test, expect } from './workspace';

test('matrix reports real queued work, supports pausing, and respects reduced motion', async ({
  page,
  request,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const pid = Number(readFileSync(join(process.env.LEDGERLENS_DATA!, 'test-worker.pid'), 'utf8'));
  if (!Number.isSafeInteger(pid) || pid <= 1) throw Error('Missing isolated worker');
  const file = csv(`MATRIX-${unique()}`);
  process.kill(pid, 'SIGSTOP');
  let docId = '';
  try {
    docId = (await upload(request, file)).id;
    await page.goto('/dashboard');
    const region = page.getByRole('region', { name: 'Processing matrix' });
    await expect(region.getByRole('button', { name: 'Resume updates' })).toBeVisible();
    const job = region
      .getByRole('listitem')
      .filter({ has: page.getByRole('link', { name: file.name }) })
      .first();
    await expect(job).toContainText('Queued');
    await expect(job).toContainText('0 pages / blocks saved');
    await expect(region.getByRole('progressbar')).toHaveCount(0);
    await job.getByText('Recorded stages').click();
    await expect(job.locator('time[datetime]').first()).toBeVisible();
    const snapshot = await (await request.get(`${api}/operations/matrix`)).json();
    const csvFormat = snapshot.formats.find((f: { format: string }) => f.format === 'csv');
    const row = region.getByRole('row', { name: /^CSV / });
    await expect(row.getByRole('cell').first()).toHaveText(String(csvFormat.queued));
    await noOverflow(page);
  } finally {
    process.kill(pid, 'SIGCONT');
  }
  await finished(request, docId);
  const region = page.getByRole('region', { name: 'Processing matrix' });
  await expect(region.getByRole('link', { name: file.name })).toBeVisible(); // Still paused
  await region.getByRole('button', { name: 'Resume updates' }).click();
  await expect(region.getByRole('link', { name: file.name })).toHaveCount(0);
  await region.getByRole('button', { name: 'Pause updates' }).click();
  const was = await region.locator('time').first().getAttribute('datetime');
  await page.route('**/api/v1/operations/matrix', (route) => route.abort());
  await region.getByRole('button', { name: 'Refresh matrix' }).click();
  await expect(region.getByRole('alert')).toContainText('Showing the last received snapshot');
  await expect(region.locator('time').first()).toHaveAttribute('datetime', was!);
});
