import { test, expect } from './workspace';
import { csv, finished, unique, upload } from './live';

test('completed document explains resubmission separately from correcting a field', async ({
  page,
  request,
}) => {
  const doc = await upload(request, csv(`RESUBMIT-${unique()}`, 'Source Review Ltd', '79.00'));
  expect((await finished(request, doc.id)).needs_review).toBe(true);
  await page.goto(`/documents/${doc.id}`);
  const section = page.getByRole('region', { name: 'Run extraction again' });
  await expect(section).toContainText('edit the invoice');
  await expect(section.getByRole('button')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Retry processing', exact: true })).toHaveCount(0);
});
