import { test, expect } from './workspace';

test('the queue offers an accessible multi-document upload without claiming a job has started', async ({
  page,
}) => {
  await page.goto('/dashboard');
  await expect(page.getByRole('heading', { name: 'Document queue' })).toBeVisible();
  const trigger = page.getByRole('button', { name: 'Upload documents', exact: true });
  await trigger.click();
  const dialog = page.getByRole('dialog', { name: 'Upload documents' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel('Choose files')).toHaveAttribute('multiple', '');
  await expect(dialog.getByRole('button', { name: 'Submit files' })).toBeDisabled();
  await dialog
    .getByLabel('Choose files')
    .setInputFiles({
      name: 'unsupported.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('Rejected local file'),
    });
  await expect(dialog.getByRole('alert')).toContainText('not supported');
  await expect(dialog.getByRole('button', { name: 'Submit files' })).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(dialog).not.toBeVisible();
  await expect(trigger).toBeFocused();
});
