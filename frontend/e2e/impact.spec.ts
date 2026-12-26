import { Buffer } from 'node:buffer';
import { test, expect } from '@playwright/test';

const placeholderPdf = Buffer.from('%PDF-1.4\n%%EOF\n');

test('renders first-class examination-date impact with source references', async ({ page }) => {
  await page.route('**/api/compare', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        documents: [
          { id: 'original', filename: 'old.pdf', page_count: 1, line_count: 1,
            has_extractable_text: true, sha256: 'a'.repeat(64), ocr_page_count: 0,
            ocr_pages: [], ocr_override_pages: [], pages_with_text: 1, pages_without_text: [] },
          { id: 'revised', filename: 'new.pdf', page_count: 1, line_count: 1,
            has_extractable_text: true, sha256: 'b'.repeat(64), ocr_page_count: 0,
            ocr_pages: [], ocr_override_pages: [], pages_with_text: 1, pages_without_text: [] },
        ],
        findings: [{
          id: 'f1', status: 'confirmed_change', category: 'exam_date',
          summary_en: 'Document wording differs at matched source passages. Authority is not verified.',
          summary_hi: '', similarity: 1, match_method: 'deterministic', authority_verified: false,
          original: { document_id: 'original', filename: 'old.pdf', page: 1,
            text: 'Examination date: 13 December 2026', bbox: [10, 10, 100, 20],
            extraction_method: 'native', page_width: 600, page_height: 800, page_rotation: 0 },
          revised: { document_id: 'revised', filename: 'new.pdf', page: 1,
            text: 'Examination date: 15 December 2026', bbox: [10, 10, 100, 20],
            extraction_method: 'native', page_width: 600, page_height: 800, page_rotation: 0 },
          supporting_evidence: [],
          field_changes: [{
            kind: 'date', outcome: 'changed',
            original: { kind: 'date', raw: '13 December 2026', canonical: '2026-12-13', confidence: 'parsed' },
            revised: { kind: 'date', raw: '15 December 2026', canonical: '2026-12-15', confidence: 'parsed' },
          }],
        }],
        impact_summaries: [{
          finding_id: 'f1', category: 'exam_date', kind: 'date', direction: 'later',
          magnitude: '2', unit: 'days', summary_en: 'Examination date moved 2 days later.',
          original_value: '13 December 2026', revised_value: '15 December 2026',
          original_filename: 'old.pdf', original_page: 1, revised_filename: 'new.pdf', revised_page: 1,
        }],
        checklist: [{
          description_en: 'Verify the exam_date statement with the official issuer.',
          description_hi: '', finding_id: 'f1', requires_human_verification: true,
        }],
        warnings: [], verification_policy: 'Verify consequential claims with the issuer.',
        text_coverage: 'all_pages_have_text', fuzzy_matching_limited: false,
        automatic_ocr: false, semantic_assistance: 'not_requested',
      }),
    });
  });

  await page.goto('/?view=compare');
  await page.locator('#original').setInputFiles({
    name: 'old.pdf', mimeType: 'application/pdf', buffer: placeholderPdf,
  });
  await page.locator('#revised').setInputFiles({
    name: 'new.pdf', mimeType: 'application/pdf', buffer: placeholderPdf,
  });
  await page.getByRole('button', { name: /Compare documents/ }).click();

  await expect(page.locator('.category')).toHaveText('Examination date');
  const impact = page.getByLabel('Structured change impact');
  await expect(impact).toContainText('Examination date moved 2 days later.');
  await expect(impact).toContainText('old.pdf p.1');
  await expect(impact).toContainText('new.pdf p.1');
});
