import { expect, test } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';
const fixture = { title: 'Fictional grants notice', original: ['Application fee: Rs. 500'], revised: ['Application fee: Rs. 350'] };

test('published same-tab trust round trip loses a checked review and selected source pair', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto('./');
  const root = new URL('./', page.url());
  let comparisons = 0;
  page.on('request', request => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/compare') comparisons += 1;
  });
  for (const role of ['original', 'revised'] as const) {
    await page.locator('#' + role).setInputFiles({
      name: role + '-trust-fictional.pdf', mimeType: 'application/pdf', buffer: feePdf(fixture, role),
    });
  }
  await page.getByRole('button', { name: 'Compare documents' }).press('Enter');
  const sources = page.getByRole('region', { name: 'Sources at a glance' });
  await expect(sources).toBeVisible();
  const review = page.getByRole('checkbox', { name: /Verify the fee/ }).first();
  await review.check();
  await expect(review).toBeChecked();
  const about = page.getByRole('navigation', { name: 'Site information' }).getByRole('link', { name: 'About', exact: true });
  await expect(about).not.toHaveAttribute('target', '_blank');
  await about.press('Enter');
  await expect(page).toHaveURL(new URL('about.html', root).href);
  await expect(page.getByRole('heading', { name: 'About NoticeBridge AI', level: 1 })).toBeVisible();
  const back = page.getByRole('link', { name: 'Back to NoticeBridge', exact: true });
  await back.press('Enter');
  await expect(page).toHaveURL(new URL('index.html', root).href);
  await expect(sources).toHaveCount(0);
  await expect(review).toHaveCount(0);
  await expect(page.locator('.upload-readiness')).toHaveText('Select both PDFs to start.');
  expect(comparisons).toBe(1);
});
