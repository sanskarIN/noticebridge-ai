import assert from 'node:assert/strict';
import test from 'node:test';

import { serializeReviewCsv } from '../frontend/src/exportCsv.ts';
import { finding, report, valueChange } from './chat-fixtures.mjs';

test('CSV review export preserves structured field and impact intelligence', () => {
  const source = report([
    finding({
      id: 'f1',
      category: 'eligibility',
      original: 'Eligibility: minimum percentage 60%.',
      revised: 'Eligibility: minimum percentage 65%.',
      fieldChanges: [valueChange('percentage', '60%', '65%')],
    }),
  ], {
    checklist: [{
      finding_id: 'f1',
      description_en: 'Verify eligibility against the issuer.',
      description_hi: '',
      requires_human_verification: true,
    }],
    impact_summaries: [{
      finding_id: 'f1',
      category: 'eligibility',
      kind: 'percentage',
      direction: 'increased',
      magnitude: '5',
      unit: 'percentage_points',
      summary_en: 'Eligibility percentage increased by 5 percentage points.',
      original_value: '60%',
      revised_value: '65%',
      original_filename: 'original-notice.pdf',
      original_page: 1,
      revised_filename: 'revised-notice.pdf',
      revised_page: 1,
    }],
  });

  const csv = serializeReviewCsv(source, new Set(['f1']));
  assert.match(csv, /"field_changes_json"/);
  assert.match(csv, /"impact_summaries_json"/);
  assert.match(csv, /""kind"":""percentage""/);
  assert.match(csv, /""unit"":""percentage_points""/);
  assert.match(csv, /Eligibility percentage increased by 5 percentage points/);
  assert.match(csv, /"yes"/);
});

test('CSV source quotations remain inert when they begin with spreadsheet formula syntax', () => {
  const source = report([
    finding({
      id: 'f1',
      category: 'instruction',
      original: '=HYPERLINK("https://example.invalid","open")',
      revised: '+SUM(1,2)',
    }),
  ], { checklist: [] });

  const csv = serializeReviewCsv(source, new Set());
  assert.match(csv, /"'=HYPERLINK/);
  assert.match(csv, /"'\+SUM/);
});
