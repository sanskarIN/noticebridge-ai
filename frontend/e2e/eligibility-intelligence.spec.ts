import { Buffer } from 'node:buffer';
import { test, expect } from '@playwright/test';

const placeholderPdf = Buffer.from('%PDF-1.4\n%%EOF\n');

function evidence(role: 'original' | 'revised', text: string) {
  return {
    document_id: role,
    filename: role === 'original' ? 'old.pdf' : 'new.pdf',
    page: 1,
    text,
    bbox: [10, 10, 260, 30],
    extraction_method: 'native',
    page_width: 600,
    page_height: 800,
    page_rotation: 0,
  };
}

test('renders structured qualification and experience intelligence with evidence', async ({ page }) => {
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
            original: evidence('original', 'Required qualification: B.Tech'),
            revised: evidence('revised', 'Required qualification: M.Tech'),
            supporting_evidence: [],
            field_changes: [{
              kind: 'qualification', outcome: 'changed',
              original: {
                kind: 'qualification', raw: 'B.Tech', canonical: 'btech', confidence: 'parsed',
              },
              revised: {
                kind: 'qualification', raw: 'M.Tech', canonical: 'mtech', confidence: 'parsed',
              },
            }],
          },
          {
            id: 'f2', status: 'confirmed_change', category: 'eligibility',
            summary_en: 'Document wording differs at matched source passages. Authority is not verified.',
            summary_hi: '', similarity: 1, match_method: 'deterministic',
            authority_verified: false,
            original: evidence('original', 'Minimum experience: 2 years'),
            revised: evidence('revised', 'Minimum experience: 3 years'),
            supporting_evidence: [],
            field_changes: [{
              kind: 'experience', outcome: 'changed',
              original: {
                kind: 'experience', raw: '2 years', canonical: '24', confidence: 'parsed',
              },
              revised: {
                kind: 'experience', raw: '3 years', canonical: '36', confidence: 'parsed',
              },
            }],
          },
        ],
        impact_summaries: [
          {
            finding_id: 'f1', category: 'eligibility', kind: 'qualification',
            direction: 'changed', magnitude: null, unit: null,
            summary_en: 'Educational qualification changed; verify the exact qualification, specialization and equivalency requirements in both source notices.',
            original_value: 'B.Tech', revised_value: 'M.Tech',
            original_filename: 'old.pdf', original_page: 1,
            revised_filename: 'new.pdf', revised_page: 1,
          },
          {
            finding_id: 'f2', category: 'eligibility', kind: 'experience',
            direction: 'increased', magnitude: '12', unit: 'months',
            summary_en: 'Required experience increased by 12 months; verify the role, field and equivalency conditions in the source notice.',
            original_value: '2 years', revised_value: '3 years',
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
            description_en: 'Verify the eligibility statement with the official issuer.',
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

  await expect(page.getByText('Educational qualification changed').first()).toBeVisible();
  await expect(page.getByText('Experience requirement changed').first()).toBeVisible();
  await expect(page.getByText('Educational qualification changed; verify the exact qualification', {
    exact: false,
  })).toBeVisible();
  await expect(page.getByText('Required experience increased by 12 months', {
    exact: false,
  })).toBeVisible();
  await expect(page.getByText('Educational qualification: Changed')).toBeVisible();
  await expect(page.getByText('Experience requirement: Changed')).toBeVisible();
  await expect(page.getByText('Source: old.pdf p.1 → new.pdf p.1').first()).toBeVisible();
});
