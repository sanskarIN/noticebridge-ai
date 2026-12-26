import { expect, test } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

test('baseline focus observation confirms old software takes focus after real response', async ({ page }) => {
  let release!: () => void;
  const hold = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/compare', async route => { await hold; await route.continue(); });
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/');
  const fixture = { title: 'Fictional grant notice', original: ['Application fee: Rs. 500'], revised: ['Application fee: Rs. 350'] };
  for (const role of ['original', 'revised'] as const) {
    await page.locator('#' + role).setInputFiles({
      name: role + '.pdf', mimeType: 'application/pdf', buffer: feePdf(fixture, role),
    });
  }
  try {
    const sent = page.waitForRequest(request => request.method() === 'POST' && new URL(request.url()).pathname === '/api/compare');
    await page.getByRole('button', { name: 'Compare documents' }).press('Enter');
    await sent;
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Shift+Tab');
    await expect(page.locator('.ocr-recovery summary')).toBeFocused();
  } finally {
    release();
  }
  const findings = page.getByRole('heading', { name: 'Findings', exact: true, level: 2 });
  await expect(findings).toBeFocused();
  await test.info().attach('baseline-focus', {
    body: Buffer.from(await page.evaluate(() => document.activeElement?.outerHTML ?? 'none')),
    contentType: 'text/html',
  });
});
