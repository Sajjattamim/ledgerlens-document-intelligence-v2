import { test, expect } from './workspace';

test('missing and inaccessible documents give a recoverable error rather than fabricated evidence', async ({
  page,
}) => {
  await page.goto('/documents/unknown-ui-record');
  await expect(page.getByRole('main').getByRole('alert')).toContainText('Record not found');
  await expect(page.getByRole('link', { name: 'Back to documents' })).toHaveAttribute(
    'href',
    '/dashboard',
  );
  await expect(page.getByRole('button', { name: 'Retry processing' })).toHaveCount(0);
});
