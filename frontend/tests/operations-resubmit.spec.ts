import { api, csv, finished, mutationHeaders, noOverflow, unique, upload } from './live';
import { test, expect } from './workspace';

test('resubmit requires a reason, keeps current data, and shows the candidate difference', async ({
  page,
  request,
}) => {
  const doc = await upload(request, csv(`RERUN-${unique()}`, 'প্রতিষ্ঠান'));
  const current = (await finished(request, doc.id)).invoices[0];
  const invoiceUrl = `${api}/invoices/${current.id}`;
  const edit = await request.patch(invoiceUrl, {
    headers: await mutationHeaders(request),
    data: {
      version: current.version,
      changes: { total: '84.00' },
      reason: 'Checked signed receipt',
    },
  });
  expect(edit.status()).toBe(200);
  await page.goto(`/documents/${doc.id}`);
  await page.getByRole('button', { name: 'Resubmit for processing' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('button', { name: 'Queue candidate reading' })).toBeDisabled();
  await expect(dialog).toContainText('does not replace');
  await dialog.getByLabel('Reason for resubmission').fill('Check the printed amount');
  const receipt = page.waitForResponse(
    (r) => r.url().endsWith('/resubmit') && r.request().method() === 'POST',
  );
  await dialog.getByRole('button', { name: 'Queue candidate reading' }).click();
  expect((await receipt).status()).toBe(202);
  await expect(dialog.getByText('Check the printed amount', { exact: true })).toBeVisible();
  await expect(dialog.getByRole('heading', { name: 'Candidate reading' })).toBeVisible({
    timeout: 35000,
  });
  await expect(dialog.getByText('Compared with revision 2')).toBeVisible();
  const amounts = dialog.getByRole('row', { name: 'Total 84.00 83.00' });
  await expect(amounts).toBeVisible();
  await expect(dialog).toContainText('প্রতিষ্ঠান');
  expect((await (await request.get(invoiceUrl)).json()).fields.total).toBe('84.00');
  await noOverflow(page);
  await dialog.getByRole('button', { name: 'Close dialog' }).click();
  await page.reload();
  await page.getByRole('button', { name: 'Resubmit for processing' }).click();
  await expect(page.getByRole('dialog')).toContainText('Compared with revision 2');
});
