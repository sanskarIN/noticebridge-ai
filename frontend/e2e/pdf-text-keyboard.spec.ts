import { expect, test, type Page } from '@playwright/test';
import { feePdf } from './fee-source-fixtures.mjs';

async function openExample(page: Page) {
  await page.goto('/?view=compare');
  await page.getByRole('button', { name: 'Try a fictional notice' }).click();
  const action = page.getByRole('button', { name: 'Prepare both PDFs for search' });
  await expect(action).toBeEnabled();
  return action;
}

test('desktop keyboard: index, search, return from cited page, and clear without losing focus', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const action = await openExample(page);
  await action.focus();
  await page.keyboard.press('Enter');

  const field = page.getByRole('textbox', { name: 'Question about printed PDF text' });
  await expect(field).toBeFocused();
  await expect(page.getByRole('status').filter({ hasText: 'Ready to search the printed text.' })).toBeVisible();
  const liveLog = page.getByRole('log', { name: 'Local PDF text questions' });
  await expect(liveLog).toBeAttached();
  await expect(liveLog.getByRole('article')).toHaveCount(0);

  await field.fill('Compare the application deadline in the original and revised notices.');
  await page.keyboard.press('Enter');
  await expect(liveLog.getByRole('article')).toHaveCount(1);
  const openPage = liveLog.getByRole('button', { name: 'Open source PDF page' }).first();
  await openPage.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(openPage).toBeFocused();

  const clear = page.getByRole('button', { name: 'Clear text Q&A' });
  await clear.focus();
  await page.keyboard.press('Enter');
  await expect(liveLog).toBeAttached();
  await expect(liveLog.getByRole('article')).toHaveCount(0);
  await expect(field).toBeFocused();
});

test('320px: indexing does not steal focus and the persistent shortcut enters text search', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 760 });
  const action = await openExample(page);
  const reportQuestion = page.getByRole('textbox', { name: 'Your question', exact: true });
  const reportInput = await reportQuestion.elementHandle();
  if (!reportInput) throw new Error('Missing report question field');
  // Start indexing, then move to the other scope in the same event turn.
  // No assumption about PDF.js load time or network interception is needed.
  await action.evaluate((button, target) => {
    if (!(button instanceof HTMLButtonElement) || !(target instanceof HTMLTextAreaElement)) {
      throw new Error('Unexpected search control types');
    }
    button.focus();
    button.click();
    target.focus();
  }, reportInput);
  await reportInput.dispose();

  const shortcut = page.getByRole('button', { name: 'Go to PDF text search' });
  await expect(shortcut).toBeVisible();
  await expect(reportQuestion).toBeFocused();
  await shortcut.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('textbox', { name: 'Question about printed PDF text' })).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
});

// A visible figure without an embedded text layer. Files are synthetic and
// the comparison is handled by the real loopback API, never a stubbed route.
function vectorOnlyPdf(x: number): Buffer {
  const draw = `q 0.15 0.45 0.55 rg ${x} 670 110 42 re f Q\n`;
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << >> /Contents 4 0 R >>',
    `<< /Length ${Buffer.byteLength(draw)} >>\nstream\n${draw}endstream`,
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = objects.map((object, index) => {
    const offset = Buffer.byteLength(pdf);
    pdf += `${index + 1} 0 obj\n${object}\nendobj\n`;
    return offset;
  });
  const xref = Buffer.byteLength(pdf);
  return Buffer.from(pdf + `xref\n0 ${offsets.length + 1}\n0000000000 65535 f \n`
    + offsets.map(offset => `${String(offset).padStart(10, '0')} 00000 n \n`).join('')
    + `trailer\n<< /Size ${offsets.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
}

for (const hasText of [false, true]) {
  test(`320px real uploads: ${hasText ? 'partial text remains searchable' : 'no text has a useful empty state'}`,
    async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 760 });
      await page.goto('/?view=compare');
      const originalText = feePdf({
        title: 'Fictional Cedar Reach circular', original: ['Applications close on March 18, 2027.'], revised: [],
      }, 'original');
      await page.locator('#original').setInputFiles({
        name: hasText ? 'original-fictional-text.pdf' : 'original-fictional-vector.pdf',
        mimeType: 'application/pdf', buffer: hasText ? originalText : vectorOnlyPdf(40),
      });
      await page.locator('#revised').setInputFiles({
        name: 'revised-fictional-vector.pdf', mimeType: 'application/pdf', buffer: vectorOnlyPdf(55),
      });
      const response = page.waitForResponse(r => r.request().method() === 'POST' &&
        new URL(r.url()).pathname === '/api/compare');
      await page.getByRole('button', { name: 'Compare documents' }).click();
      const compared = await response;
      expect(compared.ok()).toBeTruthy();
      const report = await compared.json();
      expect(report.automatic_ocr).toBe(false);
      expect(report.semantic_assistance).toBe('not_requested');
      expect(report.documents.map((d: { page_count: number }) => d.page_count)).toEqual([1, 1]);

      const entry = page.getByRole('region', { name: 'Search inside the PDFs' });
      const action = entry.locator('.local-search-entry button');
      await expect(action).toHaveText('Prepare both PDFs for search');
      await action.focus();
      await page.keyboard.press('Enter');
      const question = entry.getByRole('textbox', { name: 'Question about printed PDF text' });
      if (!hasText) {
        await expect(entry.getByRole('status').filter({ hasText: 'No searchable PDF text' })).toBeVisible();
        await expect(action).toBeFocused();
        await expect(action).toHaveAccessibleDescription(/No searchable PDF text/);
        await expect(action).toHaveAttribute('aria-disabled', 'true');
        await expect(question).toHaveCount(0);
        await expect(entry.getByText(/This browser search does not run OCR/)).toBeVisible();
        await expect(entry.getByRole('button', {name:'Cross-check source quotations'})).toBeVisible();
        await page.keyboard.press('Enter');
        await expect(action).toBeFocused();
        await expect(question).toHaveCount(0);
      } else {
        await expect(entry.getByRole('status').filter({ hasText: 'Ready to search the printed text.' })).toBeVisible();
        await expect(question).toBeFocused();
        await question.fill('What is the application deadline in the original notice?');
        await page.keyboard.press('Enter');
        await expect(entry.getByRole('log').locator('blockquote')).toHaveText('Applications close on March 18, 2027.');
        await expect(entry.getByRole('log')).toContainText('Original · Page 1');
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
    });
}