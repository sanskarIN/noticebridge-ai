import { expect, test } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

const fixture = {
  title: 'Fictional grants notice',
  original: ['Application fee: Rs. 500'],
  revised: ['Application fee: Rs. 350'],
};
const roles = ['original', 'revised'] as const;

const good = (role: typeof roles[number]) => ({
  name: `${role}-accepted.pdf`,
  mimeType: 'application/pdf',
  buffer: feePdf(fixture, role),
});

test('desktop keyboard points to both invalid PDF roles before any upload and keeps the corrected input', async ({ page }) => {
  let comparisons = 0;
  page.on('request', request => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/compare') comparisons += 1;
  });
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/?view=compare');
  for (const role of roles) {
    await page.locator('#' + role).setInputFiles({
      name: `${role}-renamed.pdf`, mimeType: 'application/pdf', buffer: Buffer.from('Not a PDF.'),
    });
  }
  const compare = page.getByRole('button', { name: 'Compare documents' });
  await compare.press('Enter');
  const original = page.locator('#original');
  const revised = page.locator('#revised');
  await expect(original).toBeFocused();
  await expect(original).toHaveAttribute('aria-invalid', 'true');
  await expect(revised).toHaveAttribute('aria-invalid', 'true');
  await expect(original).toHaveAccessibleDescription(/Original notice does not contain a valid PDF header/);
  await expect(revised).toHaveAccessibleDescription(/Updated notice does not contain a valid PDF header/);
  await expect(page.locator('.upload-readiness')).toHaveText('Replace both PDFs before comparing.');
  await expect(compare).toBeDisabled();
  expect(comparisons).toBe(0);

  await original.setInputFiles(good('original'));
  await expect(original).not.toHaveAttribute('aria-invalid', 'true');
  await expect(revised).toHaveAttribute('aria-invalid', 'true');
  await expect(page.locator('.upload-readiness')).toHaveText('Replace the updated PDF before comparing.');
  await expect(compare).toBeDisabled();

  await revised.setInputFiles(good('revised'));
  await expect(compare).toBeEnabled();
  await compare.press('Enter');
  const sources = page.getByRole('region', { name: 'Sources at a glance' });
  await expect(sources).toContainText('original-accepted.pdf');
  await expect(sources).toContainText('revised-accepted.pdf');
  expect(comparisons).toBe(1);
});

test('320px service recovery preserves sources and keeps keyboard focus through a retry', async ({ page }) => {
  let comparisons = 0;
  await page.route('**/api/compare', async route => {
    comparisons += 1;
    if (comparisons === 1) {
      await route.fulfill({
        status: 503, headers: { 'Retry-After': '0' },
        json: { detail: 'PDF processing capacity is busy; retry shortly' },
      });
    } else {
      await route.continue();
    }
  });
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/?view=compare');
  for (const role of roles) await page.locator('#' + role).setInputFiles(good(role));
  await page.getByRole('button', { name: 'Compare documents' }).press('Enter');

  const retry = page.getByRole('button', { name: 'Retry comparison' });
  const recovery = page.getByRole('alert').filter({ hasText: 'No comparison report was generated' });
  await expect(retry).toBeFocused();
  await expect(recovery).toContainText('Keep these PDFs selected and retry');
  await expect(recovery).toContainText('Retry after 0 seconds.');
  await expect(page.locator('.upload-readiness')).toHaveText('Both PDFs are still selected.');
  await expect(page.locator('.upload-slot').first()).toContainText('original-accepted.pdf');
  await expect(page.locator('.upload-slot').last()).toContainText('revised-accepted.pdf');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
  expect(comparisons).toBe(1);

  await retry.press('Enter');
  await expect(page.getByRole('region', { name: 'Sources at a glance' })).toBeVisible();
  await expect(recovery).toHaveCount(0);
  expect(comparisons).toBe(2);
});

for (const failure of [
  { status: 422, detail: 'The selected PDF is encrypted', next: 'replace a PDF or adjust your comparison settings' },
  { status: 503, detail: 'PDF processing failed; no evidence report was generated', next: 'Check the local comparison service before trying again.' },
  { status: 504, detail: 'PDF processing timed out; try smaller documents', next: 'Try smaller PDFs or fewer selected OCR pages' },
]) {
  test(`HTTP ${failure.status} without busy guidance keeps the pair but does not promise a retry`, async ({ page }) => {
    let comparisons = 0;
    await page.route('**/api/compare', async route => {
      comparisons += 1;
      await route.fulfill({ status: failure.status, json: { detail: failure.detail } });
    });
    await page.goto('/?view=compare');
    for (const role of roles) await page.locator('#' + role).setInputFiles(good(role));
    const compare = page.getByRole('button', { name: 'Compare documents' });
    await compare.press('Enter');
    const alert = page.getByRole('alert').filter({ hasText: 'No comparison report was generated' });
    await expect(alert).toContainText(failure.detail);
    await expect(alert).toContainText(failure.next);
    await expect(page.getByRole('button', { name: 'Retry comparison' })).toHaveCount(0);
    await expect(compare).toBeFocused();
    await expect(page.locator('.upload-readiness')).toHaveText('Both PDFs are still selected.');
    expect(comparisons).toBe(1);
  });
}

test('a failed connection offers a retry without forcing either PDF to be reselected', async ({ page }) => {
  await page.route('**/api/compare', route => route.abort('failed'));
  await page.goto('/?view=compare');
  for (const role of roles) await page.locator('#' + role).setInputFiles(good(role));
  await page.getByRole('button', { name: 'Compare documents' }).press('Enter');
  await expect(page.getByRole('alert')).toContainText('Could not reach the comparison service.');
  await expect(page.getByRole('alert')).toContainText('Check that the local comparison service is running');
  await expect(page.getByRole('button', { name: 'Retry comparison' })).toBeFocused();
  await expect(page.locator('.upload-readiness')).toHaveText('Both PDFs are still selected.');
});

for (const moveFocus of [false, true]) {
  test(`live comparison ${moveFocus ? 'preserves intervening keyboard focus' : 'focuses Findings when the user waits'}`, async ({ page }) => {
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/compare', async route => {
      await held;
      await route.continue();
    });
    await page.setViewportSize({ width: 320, height: 760 });
    await page.goto('/?view=compare');
    for (const role of roles) await page.locator('#' + role).setInputFiles(good(role));
    const compare = page.locator('button[type="submit"]').filter({ hasText: 'Compare documents' });
    const settings = page.locator('.ocr-recovery summary');
    try {
      const started = page.waitForRequest(request =>
        request.method() === 'POST' && new URL(request.url()).pathname === '/api/compare');
      await compare.press('Enter');
      await started;
      if (moveFocus) {
        await page.keyboard.press('Shift+Tab'); // local semantic option
        await page.keyboard.press('Shift+Tab'); // collapsed selected-page OCR settings
        await expect(settings).toBeFocused();
      }
    } finally {
      release();
    }

    const findings = page.getByRole('heading', { name: 'Findings', exact: true, level: 2 });
    await expect(findings).toBeVisible();
    if (moveFocus) {
      await expect(page.locator('.upload-readiness[role="status"]'))
        .toHaveText('Comparison complete. Findings are available below.');
      await expect(settings).toBeFocused();
    } else {
      await expect(findings).toBeFocused();
      await expect(page.getByText('Comparison complete. Findings are available below.')).toHaveCount(0);
    }
  });
}
