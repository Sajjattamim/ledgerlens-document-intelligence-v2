import { expect, test } from './workspace';
import { csv, finished, mutationHeaders, upload, unique } from './live';

test('preparing or discarding does not write; an explicit confirmation saves one revision', async ({
  page,
  request,
}) => {
  const doc = await upload(request, csv(`ASSIST-${unique()}`));
  const inv = (await finished(request, doc.id)).invoices[0];
  const invoice = async () => (await request.get(`/api/v1/invoices/${inv.id}`)).json();
  const confirmations: unknown[] = [];
  page.on('request', (r) => {
    if (new URL(r.url()).pathname.endsWith('/proposals/confirm')) confirmations.push(r.postDataJSON());
  });
  await page.goto(`/documents/${doc.id}`);
  await page.getByRole('button', { name: 'Open workspace assistant' }).click();
  const pane = page.getByRole('dialog', { name: 'Workspace assistant' });
  async function prepare() {
    await pane.getByRole('button', { name: 'This document' }).click();
    await pane.getByRole('button', { name: 'Draft correction' }).click();
    await pane.getByLabel('Invoice record').selectOption(inv.id);
    await pane.getByLabel('Field to correct').selectOption('total');
    await pane.getByLabel('Proposed value').fill('84.00');
    await pane.getByLabel('Reason for change').fill('Checked the printed total');
    await pane.getByRole('button', { name: 'Prepare proposal' }).click();
    await expect(pane.getByRole('heading', { name: 'Review proposed change' })).toBeVisible();
    await expect(pane.getByText('83.00', { exact: true })).toBeVisible();
    await expect(pane.getByText('84.00', { exact: true })).toBeVisible();
    await expect(pane.getByText('Checked the printed total', { exact: true })).toBeVisible();
  }
  await prepare();
  expect((await invoice()).version).toBe(inv.version);
  await expect(pane.getByRole('button', { name: 'Confirm change' })).toBeDisabled();
  await pane.getByRole('button', { name: 'Discard proposal' }).click();
  expect(confirmations).toEqual([]);
  await prepare();
  await pane.getByLabel('I reviewed the target, values and reason').check();
  await pane.getByRole('button', { name: 'Confirm change' }).click();
  await expect(pane.getByText(`Correction saved as revision ${inv.version + 1}.`)).toBeVisible();
  const saved = await invoice();
  expect(saved.version).toBe(inv.version + 1);
  expect(saved.original_fields.total).toBe('83.00');
  expect(saved.fields.total).toBe('84.00');
  expect(saved.history[0].reason).toBe('Checked the printed total');
  expect(confirmations).toEqual([{ proposal_id: expect.any(String), confirmed: true }]);
});

test('a stale reviewed proposal cannot overwrite a concurrent revision', async ({ page, request }) => {
  const doc = await upload(request, csv(`STALE-${unique()}`));
  const inv = (await finished(request, doc.id)).invoices[0];
  await page.goto(`/documents/${doc.id}`);
  await page.getByRole('button', { name: 'Open workspace assistant' }).click();
  const pane = page.getByRole('dialog', { name: 'Workspace assistant' });
  await pane.getByRole('button', { name: 'This document' }).click();
  await pane.getByRole('button', { name: 'Draft correction' }).click();
  await pane.getByLabel('Invoice record').selectOption(inv.id);
  await pane.getByLabel('Field to correct').selectOption('total');
  await pane.getByLabel('Proposed value').fill('81.00');
  await pane.getByLabel('Reason for change').fill('Check one reading');
  await pane.getByRole('button', { name: 'Prepare proposal' }).click();
  const ack = pane.getByLabel('I reviewed the target, values and reason');
  await expect(ack).toBeVisible();
  const url = `/api/v1/invoices/${inv.id}`;
  expect(
    (
      await request.patch(url, {
        headers: await mutationHeaders(request),
        data: {
          version: inv.version,
          changes: { total: '82.00' },
          reason: 'Another reviewer changed the record',
        },
      })
    ).ok(),
  ).toBe(true);
  await ack.check();
  await pane.getByRole('button', { name: 'Confirm change' }).click();
  await expect(pane.getByRole('alert')).toContainText('prepare a new');
  await expect(pane.getByRole('button', { name: 'Confirm change' })).toHaveCount(0);
  expect((await (await request.get(url)).json()).fields.total).toBe('82.00');
});
