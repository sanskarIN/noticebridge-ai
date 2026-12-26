import { expect, test } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

test('source action announcements are persistent and ignore rejected replacements', async ({ page }) => {
  await page.goto('/?view=compare');
  const status = page.getByRole('status', { name: 'PDF selection changes' });
  await expect(status).toBeAttached();
  const fixture = { title: 'Fictional notice', original: ['Application fee: Rs. 500'],
    revised: ['Application fee: Rs. 350'] };
  async function upload(role: 'original' | 'revised', name: string) {
    await page.locator('#' + role).setInputFiles({
      name, mimeType: 'application/pdf', buffer: feePdf(fixture, role),
    });
  }

  await upload('original', 'first-original.pdf');
  await upload('revised', 'first-revised.pdf');
  await expect(status).toBeEmpty();
  await page.getByRole('button', { name: 'Compare documents' }).click();
  const sources = page.getByRole('region', { name: 'Sources at a glance' });
  await expect(sources).toContainText('first-original.pdf');

  const sourceButton = page.locator('.review-findings .evidence-card')
    .getByRole('button', { name: 'Open PDF page' }).first();
  await expect(sourceButton).toHaveAccessibleDescription(/(?:Original|Updated) notice.*first-.*\.pdf.*Page 1/i);

  await page.locator('#original').setInputFiles({
    name: 'denied.txt', mimeType: 'text/plain', buffer: Buffer.from('not a PDF'),
  });
  await expect(status).toBeEmpty();
  await expect(sources).toContainText('first-original.pdf');
  await upload('original', 'replacement.pdf');
  await expect(status).toContainText(/original.*replaced/i);
  await expect(sources).toHaveCount(0);
  await page.getByRole('button', { name: /Swap original and updated notices/ }).click();
  await expect(status).toContainText('Original and updated notices swapped');
  await page.getByRole('button', { name: /Remove original notice/i }).click();
  await expect(status).toContainText(/original.*removed/i);
});
