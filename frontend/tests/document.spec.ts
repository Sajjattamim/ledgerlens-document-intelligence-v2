import { test, expect } from './workspace';
import { api, csv, upload, finished, unique, noOverflow, corpusFile } from './live';

test('document opens its cited page and manual corrections preserve the original and audit trail', async ({
  page,
  request,
}) => {
  const num = `REVIEW-${unique()}`,
    doc = await upload(request, csv(num, 'Source Review Ltd', '79.00'));
  const detail = await finished(request, doc.id);
  expect(detail.invoices.length).toBe(1);
  await page.goto('/review');
  await page.getByRole('link', { name: doc.filename, exact: true }).click();
  await expect(page.getByRole('heading', { name: doc.filename })).toBeVisible();
  await page.getByRole('button', { name: 'Show evidence for Total', exact: true }).click();
  const proof = detail.invoices[0].evidence.total!;
  await expect(page.getByLabel('Selected evidence')).toContainText(proof.quote);
  await expect(page.getByLabel('Source text')).toContainText(num);
  await expect(page.getByRole('link', { name: /payment portal/i })).toHaveCount(0);
  await expect(page.getByRole('link', { name: /untrusted-bill-link/ })).toHaveCount(0);
  await page.getByRole('button', { name: 'Edit invoice' }).click();
  const dialog = page.getByRole('dialog', { name: 'Correct invoice' });
  await dialog.getByLabel('Total', { exact: true }).fill('83.00');
  await expect(dialog.getByRole('button', { name: 'Save correction' })).toBeDisabled();
  await dialog.getByLabel('Reason for correction').fill('Checked the source register and tax.');
  const saved = page.waitForResponse(
    (r) => r.request().method() === 'PATCH' && r.url().endsWith(`/invoices/${detail.invoices[0].id}`),
  );
  await dialog.getByRole('button', { name: 'Save correction' }).click();
  expect((await saved).ok()).toBe(true);
  await expect(dialog).not.toBeVisible();
  await page.getByRole('button', { name: 'Revision history' }).click();
  const audit = page.getByRole('region', { name: 'Revision history' });
  for (const text of [
    'Checked the source register and tax.',
    '79.00',
    '83.00',
    process.env.UI_TEST_USER!,
  ])
    await expect(audit).toContainText(text);
  const persisted = await (await request.get(`${api}/invoices/${detail.invoices[0].id}`)).json();
  expect(persisted.original_fields.total).toBe('79.00');
  expect(persisted.fields.total).toBe('83.00');
  await noOverflow(page);
});

test('recognized mobile bill offers only the optional backend-issued portal', async ({
  page,
  request,
}) => {
  const d = await upload(request, csv(`WIRE-${unique()}`, 'AT&T Mobility'));
  const doc = await finished(request, d.id);
  const portal = doc.invoices[0].payment_portal;
  expect(portal?.provider).toBe('AT&T');
  await page.goto(`/documents/${d.id}`);
  const link = page.getByRole('link', { name: 'Open AT&T payment portal' });
  await expect(link).toHaveAttribute('href', portal!.url);
  await expect(link).toHaveAttribute('target', '_blank');
  await expect(link).toHaveAttribute('rel', /noopener/);
  await expect(link).toHaveAttribute('rel', /noreferrer/);
  await expect(page.getByText('Leaving LedgerLens does not submit or verify payment.')).toBeVisible();
  await expect(
    page.getByRole('button', { name: /mark as paid|verify payment|submit payment/i }),
  ).toHaveCount(0);
});

test('failed document exposes the real error and only a server-confirmed retry', async ({
  page,
  request,
}) => {
  const d = await upload(
    request,
    corpusFile('corrupt/incomplete.pdf', 'application/pdf', `failure-${unique()}.pdf`),
  );
  const failed = await finished(request, d.id, 'failed');
  await page.goto(`/documents/${d.id}`);
  await expect(page.getByRole('main').getByRole('alert')).toContainText(failed.error!);
  await expect(page.getByRole('region', { name: 'Run extraction again' })).toHaveCount(0);
  const posted = page.waitForResponse((r) => r.url().endsWith(`/documents/${d.id}/reprocess`));
  await page.getByRole('button', { name: 'Retry processing' }).click();
  expect((await posted).status()).toBe(202);
  await expect
    .poll(
      async () =>
        (await (await request.get(`${api}/documents/${d.id}/history`)).json()).events.filter(
          (e: { stage: string }) => e.stage === 'queued',
        ).length,
    )
    .toBeGreaterThan(1);
  await expect(page.getByRole('region', { name: 'Processing history' })).toContainText(
    'Retry requested',
  );
  await noOverflow(page);
});
