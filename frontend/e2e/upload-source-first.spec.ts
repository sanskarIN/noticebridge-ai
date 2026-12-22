import { expect, test } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

test('upload guidance follows the two selected sources and clears after removal', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=compare');
  const start = page.getByRole('button', { name: 'Compare documents' });
  const status = page.locator('.upload-readiness');
  await expect(start).toBeDisabled();
  await expect(status).toHaveText('Select both PDFs to start.');
  const fixture = { title: 'Fictional grants', original: ['Application fee: Rs. 500'], revised: ['Application fee: Rs. 350'] };
  for (const role of ['original', 'revised'] as const) {
    await page.locator('#' + role).setInputFiles({
      name: `genhacks-${role}.pdf`, mimeType: 'application/pdf', buffer: feePdf(fixture, role),
    });
    if (role === 'original') await expect(status).toHaveText('Next: select the updated notice.');
  }
  await expect(status).toHaveText('Both PDFs selected. Ready to compare.');
  await expect(start).toBeEnabled();
  await start.click();
  const sources = page.getByRole('region', { name: 'Sources at a glance' });
  await expect(sources).toContainText('Your uploaded PDFs');
  await expect(sources).toContainText('genhacks-original.pdf');
  await expect(sources).toContainText('genhacks-revised.pdf');
  await page.getByRole('button', { name: 'Remove original notice' }).click();
  await expect(status).toHaveText('Next: select the original notice.');
  await expect(page.locator('#original')).toBeFocused();
  await expect(sources).toHaveCount(0);
  await expect(start).toBeDisabled();
});
