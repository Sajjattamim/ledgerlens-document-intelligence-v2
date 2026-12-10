import { test, expect } from './workspace';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { csv, unique, upload } from './live';

test('a queued record shows no invented progress and refreshes after the real worker resumes', async ({
  page,
  request,
}) => {
  // This PID belongs to THIS runner's isolated worker, not an operator service.
  const pid = Number(readFileSync(join(process.env.LEDGERLENS_DATA!, 'test-worker.pid'), 'utf8'));
  if (!Number.isSafeInteger(pid) || pid <= 1) throw new Error('Invalid isolated worker PID');
  let id = '';
  const file = csv(`WATCH-${unique()}`);
  process.kill(pid, 'SIGSTOP');
  try {
    const doc = await upload(request, file);
    id = doc.id;
    expect(doc.status).toBe('queued');
    await page.goto(`/documents/${id}`);
    await expect(page.locator('.record-strip')).toContainText('Queued');
    await expect(page.locator('.record-strip')).toContainText('Pages / blocks saved0');
    await expect(page.getByRole('progressbar')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Retry processing' })).toHaveCount(0);
    await expect(page.getByRole('region', { name: 'Run extraction again' })).toHaveCount(0);
  } finally {
    process.kill(pid, 'SIGCONT');
  }
  await expect(page.locator('.record-strip')).toContainText('Completed', { timeout: 35_000 });
  await expect(page.getByRole('region', { name: 'Invoice record' })).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`/documents/${id}$`));
});
