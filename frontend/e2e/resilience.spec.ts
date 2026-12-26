import { Buffer } from 'node:buffer';
import { test, expect } from '@playwright/test';

const placeholderPdf = Buffer.from('%PDF-1.4\n%%EOF\n');

async function uploadPair(page) {
  await page.locator('#original').setInputFiles({
    name: 'old.pdf', mimeType: 'application/pdf', buffer: placeholderPdf,
  });
  await page.locator('#revised').setInputFiles({
    name: 'new.pdf', mimeType: 'application/pdf', buffer: placeholderPdf,
  });
}

test('busy comparison reports retry guidance without clearing selected PDFs', async ({ page }) => {
  await page.route('**/api/compare', async route => {
    await route.fulfill({
      status: 503,
      headers: { 'Retry-After': '2' },
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'PDF processing capacity is busy; retry shortly' }),
    });
  });

  await page.goto('/?view=compare');
  await uploadPair(page);
  await page.getByRole('button', { name: /Compare documents/ }).click();

  const alert = page.getByRole('alert');
  await expect(alert).toContainText('PDF processing capacity is busy; retry shortly');
  await expect(alert).toContainText('Retry after 2 seconds.');
  await expect(page.getByText('PDF selected', { exact: false })).toHaveCount(2);
  await expect(page.getByRole('button', { name: 'Retry comparison' })).toBeEnabled();
});

test('result metrics expose source-backed structured impact count', async ({ page }) => {
  await page.route('**/api/compare', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        documents: [
          {
            id: 'original', filename: 'old.pdf', page_count: 1, line_count: 1,
            has_extractable_text: true, sha256: 'a'.repeat(64), ocr_page_count: 0,
            ocr_pages: [], ocr_override_pages: [], pages_with_text: 1,
            pages_without_text: [], pages_with_unchecked_images: [],
          },
          {
            id: 'revised', filename: 'new.pdf', page_count: 1, line_count: 1,
            has_extractable_text: true, sha256: 'b'.repeat(64), ocr_page_count: 0,
            ocr_pages: [], ocr_override_pages: [], pages_with_text: 1,
            pages_without_text: [], pages_with_unchecked_images: [],
          },
        ],
        findings: [{
          id: 'f1', status: 'confirmed_change', category: 'fee',
          summary_en: 'Document wording differs at matched source passages. Authority is not verified.',
          summary_hi: '', similarity: 1, match_method: 'deterministic', authority_verified: false,
          original: {
            document_id: 'original', filename: 'old.pdf', page: 1,
            text: 'Application fee: Rs. 200', bbox: [10, 10, 180, 30],
            extraction_method: 'native', page_width: 600, page_height: 800, page_rotation: 0,
          },
          revised: {
            document_id: 'revised', filename: 'new.pdf', page: 1,
            text: 'Application fee: Rs. 350', bbox: [10, 10, 180, 30],
            extraction_method: 'native', page_width: 600, page_height: 800, page_rotation: 0,
          },
          supporting_evidence: [],
          field_changes: [{
            kind: 'amount', outcome: 'changed',
            original: {
              kind: 'amount', raw: 'Rs. 200', canonical: 'INR 200.00', confidence: 'parsed',
            },
            revised: {
              kind: 'amount', raw: 'Rs. 350', canonical: 'INR 350.00', confidence: 'parsed',
            },
          }],
        }],
        impact_summaries: [{
          finding_id: 'f1', category: 'fee', kind: 'amount',
          direction: 'increased', magnitude: '150.00', unit: 'INR',
          summary_en: 'Fee increased by INR 150.00.',
          original_value: 'Rs. 200', revised_value: 'Rs. 350',
          original_filename: 'old.pdf', original_page: 1,
          revised_filename: 'new.pdf', revised_page: 1,
        }],
        checklist: [{
          description_en: 'Verify the fee statement with the official issuer.',
          description_hi: '', finding_id: 'f1', requires_human_verification: true,
        }],
        warnings: [], verification_policy: 'Verify consequential claims with the issuer.',
        text_coverage: 'all_pages_have_text', fuzzy_matching_limited: false,
        automatic_ocr: false, semantic_assistance: 'not_requested',
      }),
    });
  });

  await page.goto('/?view=compare');
  await uploadPair(page);
  await page.getByRole('button', { name: /Compare documents/ }).click();

  const metrics = page.locator('.metrics');
  await expect(metrics).toContainText('1Structured impacts');
  await expect(metrics).toContainText('1Changes found in the text');
  await expect(page.getByText('Fee increased by INR 150.00.')).toBeVisible();

  await page.setViewportSize({ width: 900, height: 900 });
  const tabletColumns = await metrics.evaluate(element =>
    getComputedStyle(element).gridTemplateColumns.split(' ').length);
  expect(tabletColumns).toBe(2);

  await page.setViewportSize({ width: 600, height: 900 });
  const mobileColumns = await metrics.evaluate(element =>
    getComputedStyle(element).gridTemplateColumns.split(' ').length);
  expect(mobileColumns).toBe(1);
});
