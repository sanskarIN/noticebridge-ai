import { Buffer } from 'node:buffer';
import { test, expect } from '@playwright/test';

const placeholderPdf = Buffer.from('%PDF-1.4\n%%EOF\n');

function evidence(role: 'original' | 'revised', text: string) {
  return {
    document_id: role,
    filename: role === 'original' ? 'old.pdf' : 'new.pdf',
    page: 1,
    text,
    bbox: [10, 10, 200, 30],
    extraction_method: 'native',
    page_width: 600,
    page_height: 800,
    page_rotation: 0,
  };
}

test('renders eligibility thresholds and instruction modality with source-linked impact', async ({ page }) => {
  await page.route('**/api/compare', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        documents: [
          {
            id: 'original', filename: 'old.pdf', page_count: 1, line_count: 2,
            has_extractable_text: true, sha256: 'a'.repeat(64), ocr_page_count: 0,
            ocr_pages: [], ocr_override_pages: [], pages_with_text: 1,
            pages_without_text: [], pages_with_unchecked_images: [],
          },
          {
            id: 'revised', filename: 'new.pdf', page_count: 1, line_count: 2,
            has_extractable_text: true, sha256: 'b'.repeat(64), ocr_page_count: 0,
            ocr_pages: [], ocr_override_pages: [], pages_with_text: 1,
            pages_without_text: [], pages_with_unchecked_images: [],
          },
        ],
        findings: [
          {
            id: 'f1', status: 'confirmed_change', category: 'eligibility',
            summary_en: 'Document wording differs at matched source passages. Authority is not verified.',
            summary_hi: '', similarity: 1, match_method: 'deterministic',
            authority_verified: false,
            original: evidence('original', 'Eligibility: minimum marks 60%'),
            revised: evidence('revised', 'Eligibility: minimum marks 65%'),
            supporting_evidence: [],
            field_changes: [{
              kind: 'percentage', outcome: 'changed',
              original: {
                kind: 'percentage', raw: '60%', canonical: '60', confidence: 'parsed',
              },
              revised: {
                kind: 'percentage', raw: '65%', canonical: '65', confidence: 'parsed',
              },
            }],
          },
          {
            id: 'f2', status: 'confirmed_change', category: 'instruction',
            summary_en: 'Document wording differs at matched source passages. Authority is not verified.',
            summary_hi: '', similarity: 1, match_method: 'deterministic',
            authority_verified: false,
            original: evidence('original', 'Candidates must upload the certificate'),
            revised: evidence('revised', 'Candidates may upload the certificate'),
            supporting_evidence: [],
            field_changes: [{
              kind: 'modality', outcome: 'changed',
              original: {
                kind: 'modality', raw: 'must', canonical: 'required', confidence: 'parsed',
              },
              revised: {
                kind: 'modality', raw: 'may', canonical: 'permitted', confidence: 'parsed',
              },
            }],
          },
        ],
        impact_summaries: [
          {
            finding_id: 'f1', category: 'eligibility', kind: 'percentage',
            direction: 'increased', magnitude: '5', unit: 'percentage_points',
            summary_en: 'Eligibility percentage increased by 5 percentage points; verify how the criterion applies.',
            original_value: '60%', revised_value: '65%',
            original_filename: 'old.pdf', original_page: 1,
            revised_filename: 'new.pdf', revised_page: 1,
          },
          {
            finding_id: 'f2', category: 'instruction', kind: 'modality',
            direction: 'changed', magnitude: null, unit: null,
            summary_en: 'Instruction modality changed from required to permitted; verify the instruction before acting.',
            original_value: 'must', revised_value: 'may',
            original_filename: 'old.pdf', original_page: 1,
            revised_filename: 'new.pdf', revised_page: 1,
          },
        ],
        checklist: [
          {
            description_en: 'Verify the eligibility statement with the official issuer.',
            description_hi: '', finding_id: 'f1', requires_human_verification: true,
          },
          {
            description_en: 'Verify the instruction statement with the official issuer.',
            description_hi: '', finding_id: 'f2', requires_human_verification: true,
          },
        ],
        warnings: [],
        verification_policy: 'Verify consequential claims with the issuer.',
        text_coverage: 'all_pages_have_text',
        fuzzy_matching_limited: false,
        automatic_ocr: false,
        semantic_assistance: 'not_requested',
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

  await expect(page.getByText('Eligibility threshold changed')).toBeVisible();
  await expect(page.getByText('Instruction requirement changed')).toBeVisible();
  await expect(page.getByText('Eligibility percentage increased by 5 percentage points', {
    exact: false,
  })).toBeVisible();
  await expect(page.getByText('Instruction modality changed from required to permitted', {
    exact: false,
  })).toBeVisible();
  await expect(page.getByText('Percentage: Changed')).toBeVisible();
  await expect(page.getByText('Instruction modality: Changed')).toBeVisible();
  await expect(page.getByText('Source: old.pdf p.1 → new.pdf p.1').first()).toBeVisible();
});
