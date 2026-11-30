import test from 'node:test';
import assert from 'node:assert/strict';
import {
  QuoteAuditError, auditReportCitations, buildPageSearch, exportAuditSummary,
  validateAuditSources,
} from '../frontend/src/chat/citationAudit.ts';
import { evidence, finding, report } from './chat-fixtures.mjs';

function makeSource(r, extra = {}) {
  const passages = [];
  let next = 0;
  for (const item of r.findings) {
    for (const passage of [item.original, item.revised, ...item.supporting_evidence]) {
      if (passage?.text) {
        passages.push({
          role: passage.document_id, filename: passage.filename,
          page: passage.page, text: passage.text,
          textLayerOnly: true, ordinal: next++,
        });
      }
    }
  }
  return {
    passages,
    documents: r.documents.map(document => ({
      role: document.id, filename: document.filename, sha256: document.sha256,
      totalPages: document.page_count, pagesWithText: document.page_count,
      pagesWithoutText: [], extractedPassages: passages.filter(p => p.role === document.id).length,
      truncatedPassages: 0, textCharacters: 1000, limitsReached: false,
    })),
    limited: false, warnings: [], ...extra,
  };
}

function only(original, revised = original) {
  return report([finding({
    id: 'f1', category: 'deadline', original, revised,
  })]);
}

function cases(r = report()) { return auditReportCitations(r, makeSource(r)); }

function firstStatus(r, source = makeSource(r)) {
  return auditReportCitations(r, source).entries[0].status;
}

test('audit of independently recovered native text never claims official authority', () => {
  const audit = cases();
  assert.equal(audit.type, 'noticebridge-browser-source-consistency-audit');
  assert.equal(audit.authorityVerified, false);
  assert.equal(audit.comparisonVerified, false);
  assert.equal(audit.evidenceReferences, 9);
  assert.equal(audit.counts.text_recovered, 9);
  assert.equal(audit.counts.text_not_recovered, 0);
  assert.equal(audit.counts.invalid_source, 0);
  assert.ok(audit.limitations.some(line => line.includes('not an authenticated')));
});

test('two PDF source fingerprints stay bound to audit output', () => {
  const audit = cases();
  assert.equal(audit.sourceFingerprints.original, 'a'.repeat(64));
  assert.equal(audit.sourceFingerprints.revised, 'b'.repeat(64));
});

test('browser quote matching tracks original and revised independently', () => {
  const r = only('Registration deadline 10 June 2026', 'Registration deadline 20 June 2026');
  const result = auditReportCitations(r, makeSource(r));
  assert.deepEqual(result.entries.map(entry => entry.sourceRole), ['original', 'revised']);
  assert.deepEqual(result.entries.map(entry => entry.status), ['text_recovered', 'text_recovered']);
});

test('confirmed report statuses do not override independent parser results', () => {
  const r = only('Original application deadline', 'New application deadline');
  const s = makeSource(r);
  s.passages = s.passages.filter(item => item.role === 'revised');
  const audit = auditReportCitations(r, s);
  assert.equal(audit.entries[0].status, 'page_unavailable');
  assert.equal(audit.entries[0].findingStatus, 'confirmed_change');
  assert.equal(audit.entries[1].status, 'text_recovered');
});

test('a paragraph missing from the non-truncated PDF is not marked recovered', () => {
  const r = only('Registration closes on 10 June', 'Registration closes on 20 June');
  const s = makeSource(r);
  s.passages[0].text = 'Unrelated notice about autumn vacation';
  assert.equal(firstStatus(r, s), 'text_not_recovered');
});

test('an unordered bag of quote terms is classified ambiguous, never confirmed', () => {
  const r = only('Registration deadline was extended until tomorrow');
  const s = makeSource(r);
  s.passages[0].text = 'Tomorrow until extended was deadline registration';
  assert.equal(firstStatus(r, s), 'ambiguous_text');
});

test('OCR source is marked review-only even if browser text seems to match', () => {
  const r = only('Text of OCR deadline');
  r.findings[0].original.extraction_method = 'ocr';
  const result = auditReportCitations(r, makeSource(r));
  assert.equal(result.entries[0].status, 'ocr_requires_review');
  assert.ok(result.warnings.some(item => item.includes('OCR quotations')));
});

test('native source with a missing text page is not declared absent from the PDF', () => {
  const r = only('Offline certificate needed');
  const s = makeSource(r);
  s.documents[0].pagesWithoutText = [1];
  s.passages = s.passages.filter(item => item.role !== 'original');
  const audit = auditReportCitations(r, s);
  assert.equal(audit.entries[0].status, 'page_unavailable');
  assert.match(audit.entries[0].reason, /No browser text/);
});

test('no search result after index truncation is not asserted absent', () => {
  const r = only('Fee of INR 100');
  const s = makeSource(r);
  s.passages[0].text = 'Unrelated terms';
  s.limited = true;
  const audit = auditReportCitations(r, s);
  assert.equal(audit.entries[0].status, 'not_audited');
  assert.equal(audit.limited, true);
});

test('per-document truncation also prevents negative source claims', () => {
  const r = only('Fee of INR 100');
  const s = makeSource(r);
  s.passages[0].text = 'Unrelated terms';
  s.documents[0].limitsReached = true;
  assert.equal(firstStatus(r, s), 'not_audited');
});

test('a report quote with mismatched document filename cannot be recovered', () => {
  const r = only('Registration deadline 10 June');
  r.findings[0].original.filename = 'unrelated.pdf';
  const s = makeSource(r);
  assert.equal(firstStatus(r, s), 'invalid_source');
});

test('out-of-range page number is rejected at the reference level', () => {
  const r = only('Registration deadline 10 June');
  r.findings[0].original.page = 77;
  assert.equal(firstStatus(r), 'invalid_source');
});

test('negative page number is rejected as invalid evidence', () => {
  const r = only('Registration deadline 10 June');
  r.findings[0].original.page = -2;
  assert.equal(firstStatus(r), 'invalid_source');
});

test('empty evidence text is invalid rather than a universal substring match', () => {
  const r = only('Registration deadline 10 June');
  r.findings[0].original.text = '';
  assert.equal(firstStatus(r), 'invalid_source');
});

test('oversized evidence text is not treated as an authenticated source excerpt', () => {
  const r = only('Registration deadline 10 June');
  r.findings[0].original.text = 'D'.repeat(5001);
  assert.equal(firstStatus(r), 'invalid_source');
});

test('unsupported extraction methods are invalid evidence claims', () => {
  const r = only('Registration deadline 10 June');
  r.findings[0].original.extraction_method = 'official';
  assert.equal(firstStatus(r), 'invalid_source');
});

test('both roles must be present in source index', () => {
  const r = only('Registration deadline 10 June');
  const s = makeSource(r);
  s.documents.pop();
  assert.throws(() => validateAuditSources(r, s), QuoteAuditError);
});

test('mismatched SHA-256 rejects audit before any citation is inspected', () => {
  const r = only('Registration deadline 10 June');
  const s = makeSource(r);
  s.documents[0].sha256 = 'f'.repeat(64);
  assert.throws(() => auditReportCitations(r, s), /source identity differs/);
});

test('mismatched page counts reject audit before quoting source text', () => {
  const r = only('Registration deadline 10 June');
  const s = makeSource(r);
  s.documents[1].totalPages = 25;
  assert.throws(() => auditReportCitations(r, s), /source identity differs/);
});

test('mismatched sanitized display name rejects the source index', () => {
  const r = only('Registration deadline 10 June');
  const s = makeSource(r);
  s.documents[1].filename = 'forged-source.pdf';
  assert.throws(() => auditReportCitations(r, s), /source identity differs/);
});

test('mismatched source roles reject the comparison audit', () => {
  const r = only('Registration deadline 10 June');
  const s = makeSource(r);
  s.documents[0].role = 'other';
  assert.throws(() => auditReportCitations(r, s), QuoteAuditError);
});

test('all quote previews are bounded to 180 characters, without HTML execution', () => {
  const r = only('<script>malicious PDF text</script>' + 'x'.repeat(500));
  const audit = auditReportCitations(r, makeSource(r));
  assert.ok(audit.entries[0].quotePreview.length <= 181);
  assert.ok(audit.entries[0].quotePreview.includes('<script>'));
  assert.equal(audit.authorityVerified, false);
});

test('source quote export omits every quoted passage and filename', () => {
  const r = only('Sensitive deadline for student assistance');
  const audit = auditReportCitations(r, makeSource(r));
  const exported = exportAuditSummary(audit);
  assert.ok(!exported.includes('Sensitive deadline'));
  assert.ok(!exported.includes('original-notice.pdf'));
  assert.ok(!exported.includes('revised-notice.pdf'));
  const parsed = JSON.parse(exported);
  assert.equal(parsed.authority_verified, false);
  assert.equal(parsed.comparison_verified, false);
  assert.deepEqual(parsed.source_fingerprints, audit.sourceFingerprints);
});

test('audit export contains review metadata and source page without pixel bbox', () => {
  const audit = cases();
  const exported = JSON.parse(exportAuditSummary(audit));
  assert.equal(exported.entries.length, audit.evidenceReferences);
  assert.ok(exported.entries.every(item => Number.isInteger(item.page)));
  assert.ok(exported.entries.every(item => !Object.hasOwn(item, 'bbox')));
  assert.ok(exported.entries.every(item => !Object.hasOwn(item, 'quotePreview')));
  assert.ok(exported.entries.every(item => !Object.hasOwn(item, 'filename')));
});

test('duplicate supporting evidence is counted only once per finding', () => {
  const same = evidence('original', 'Repeated registration deadline', 1);
  const r = report([finding({
    id: 'f1', category: 'deadline', original: 'Repeated registration deadline',
    revised: null, supporting: [same, same],
  })]);
  r.findings[0].original = same;
  assert.equal(auditReportCitations(r, makeSource(r)).evidenceReferences, 1);
});

test('semantically paired finding remains explicitly labeled semantic in audit', () => {
  const r = report([finding({
    id: 'ai1', category: 'deadline', status: 'possible_change',
    matchMethod: 'semantic_proposal', original: 'Deadline is 10 June',
    revised: 'Deadline moved to 20 June',
  })]);
  const audit = auditReportCitations(r, makeSource(r));
  assert.ok(audit.entries.every(item => item.matchMethod === 'semantic_proposal'));
  assert.ok(audit.entries.every(item => item.status === 'text_recovered'));
  assert.equal(audit.authorityVerified, false);
});

test('whitespace differences can still be recovered from same native page', () => {
  const r = only('Student registration   deadline:  10 June');
  const s = makeSource(r);
  s.passages[0].text = 'Student registration deadline: 10 June';
  assert.equal(firstStatus(r, s), 'text_recovered');
});

test('fullwidth Unicode text normalizes before quote comparison', () => {
  const r = only('ＦＥＥ ＩＮＲ ２００');
  const s = makeSource(r);
  s.passages[0].text = 'fee inr 200';
  assert.equal(firstStatus(r, s), 'text_recovered');
});

test('bidirectional display controls do not cause a fake mismatch', () => {
  const r = only('\u202eDeadline registration 2026\u202c');
  const s = makeSource(r);
  s.passages[0].text = 'Deadline registration 2026';
  assert.equal(firstStatus(r, s), 'text_recovered');
});

test('source indexing order follows native page ordinals', () => {
  const r = only('Registration deadline 10 June');
  const s = makeSource(r);
  s.passages = [
    { ...s.passages[0], text: 'June', ordinal: 1 },
    { ...s.passages[0], text: 'Registration deadline 10', ordinal: 0 },
    ...s.passages.slice(1),
  ];
  assert.equal(firstStatus(r, s), 'text_recovered');
});

test('citation text does not accidentally match an unrelated PDF page', () => {
  const r = only('Registration deadline 10 June');
  const s = makeSource(r);
  s.passages[0].page = 2;
  assert.equal(firstStatus(r, s), 'page_unavailable');
});

test('citation text does not accidentally match the revised PDF instead of original', () => {
  const r = only('Registration deadline 10 June');
  const s = makeSource(r);
  s.passages[0].role = 'revised';
  assert.equal(firstStatus(r, s), 'page_unavailable');
});

test('quote in a different line on the same page can still be found', () => {
  const r = only('Register before June 10');
  const s = makeSource(r);
  s.passages[0].text = 'Other passage. Register before June 10';
  assert.equal(firstStatus(r, s), 'text_recovered');
});

test('quote terms scattered in unrelated order remain ambiguous', () => {
  const r = only('Payment deadline must be before Thursday');
  const s = makeSource(r);
  s.passages[0].text = 'Thursday before be must deadline Payment';
  assert.equal(firstStatus(r, s), 'ambiguous_text');
});

test('many findings are capped to the documented interactive audit budget', () => {
  const base = report();
  const template = base.findings[0];
  base.findings = Array.from({ length: 4005 }, (_, index) => ({
    ...template, id: `f${index + 1}`,
  }));
  const s = makeSource(report());
  const audit = auditReportCitations(base, s);
  assert.equal(audit.examinedFindings, 4000);
  assert.equal(audit.totalFindings, 4005);
  assert.equal(audit.evidenceReferences, 8000);
  assert.equal(audit.limited, true);
  assert.ok(audit.warnings.some(w => w.includes('Audit limits')));
});

test('all returned audit entries have stable source roles and nonblank reasons', () => {
  const audit = cases();
  for (const entry of audit.entries) {
    assert.ok(['original', 'revised'].includes(entry.sourceRole));
    assert.ok(entry.reason.length > 0);
    assert.ok(entry.id.startsWith(entry.findingId));
    assert.ok(entry.quoteLength > 0);
  }
});

test('re-running the same report and source produces deterministic audit output', () => {
  const r = report();
  const source = makeSource(r);
  const first = auditReportCitations(r, source);
  const second = auditReportCitations(r, source);
  assert.deepEqual(first, second);
});

test('audit does not mutate the source page passages or comparison report', () => {
  const r = report();
  const source = makeSource(r);
  const reportBefore = JSON.stringify(r);
  const sourceBefore = JSON.stringify(source);
  auditReportCitations(r, source);
  assert.equal(JSON.stringify(r), reportBefore);
  assert.equal(JSON.stringify(source), sourceBefore);
});

test('pages without indexed native text are reported as unavailable', () => {
  const r = only('An application deadline was extended');
  const s = makeSource(r);
  s.passages = [];
  const audit = auditReportCitations(r, s);
  assert.equal(audit.counts.page_unavailable, 2);
  assert.equal(audit.counts.text_recovered, 0);
});

test('source text entry is not treated as a PDF pixel-level highlight', () => {
  const page = buildPageSearch(makeSource(report())).get('original:1');
  assert.ok(page);
  assert.equal(Object.hasOwn(page, 'bbox'), false);
  assert.equal(Object.hasOwn(page, 'pageRotation'), false);
});
