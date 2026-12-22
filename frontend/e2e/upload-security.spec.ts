import { Buffer } from 'node:buffer';
import { test, expect } from '@playwright/test';

const minimalPdf = Buffer.from('%PDF-1.4\n%%EOF\n');

test('rejects disguised PDF uploads before sending document bytes', async ({ page }) => {
  let compareRequests = 0;
  await page.route('**/api/compare', async route => {
    compareRequests += 1;
    await route.abort();
  });
  await page.goto('/?view=compare');
  await page.locator('#original').setInputFiles({
    name: 'renamed.pdf',
    mimeType: 'application/pdf',
    buffer: Buffer.from('this is not a PDF'),
  });
  await page.locator('#revised').setInputFiles({
    name: 'valid.pdf',
    mimeType: 'application/pdf',
    buffer: minimalPdf,
  });

  await page.getByRole('button', { name: /Compare documents/ }).click();

  await expect(page.getByRole('alert')).toContainText(
    'Original notice does not contain a valid PDF header',
  );
  expect(compareRequests).toBe(0);
});

test('accepts leading PDF whitespace like the backend parser does', async ({ page }) => {
  await page.route('**/api/compare', async route => {
    const request = route.request();
    expect(request.method()).toBe('POST');
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        documents: [
          { id: 'original', filename: 'a.pdf', page_count: 1, line_count: 0,
            has_extractable_text: false, sha256: 'a'.repeat(64), ocr_page_count: 0,
            pages_with_text: 0, pages_without_text: [1] },
          { id: 'revised', filename: 'b.pdf', page_count: 1, line_count: 0,
            has_extractable_text: false, sha256: 'b'.repeat(64), ocr_page_count: 0,
            pages_with_text: 0, pages_without_text: [1] },
        ],
        findings: [], impact_summaries: [], checklist: [],
        warnings: ['comparison incomplete'],
        verification_policy: 'Verify consequential claims with the issuer.',
        text_coverage: 'inconclusive', fuzzy_matching_limited: false,
        automatic_ocr: false, semantic_assistance: 'not_requested',
      }),
    });
  });
  await page.goto('/?view=compare');
  await page.locator('#original').setInputFiles({
    name: 'a.pdf', mimeType: 'application/pdf',
    buffer: Buffer.from(' \r\n\t%PDF-1.4\n%%EOF\n'),
  });
  await page.locator('#revised').setInputFiles({
    name: 'b.pdf', mimeType: 'application/pdf', buffer: minimalPdf,
  });
  await page.getByRole('button', { name: /Compare documents/ }).click();
  await expect(page.getByRole('heading', { name: 'Findings' })).toBeVisible();
});

test('comparison form exposes busy state while an upload is processing', async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/compare', async route => {
    await gate;
    await route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Temporary test failure' }),
    });
  });
  await page.goto('/?view=compare');
  for (const [selector, name] of [['#original', 'a.pdf'], ['#revised', 'b.pdf']] as const) {
    await page.locator(selector).setInputFiles({
      name, mimeType: 'application/pdf', buffer: minimalPdf,
    });
  }
  await page.getByRole('button', { name: /Compare documents/ }).click();
  await expect(page.locator('form')).toHaveAttribute('aria-busy', 'true');
  release();
  await expect(page.getByRole('alert')).toContainText('Temporary test failure');
  await expect(page.locator('form')).toHaveAttribute('aria-busy', 'false');
});
