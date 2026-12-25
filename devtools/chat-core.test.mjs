import test from 'node:test';
import assert from 'node:assert/strict';
import { answerQuestion, overviewAnswer, helpAnswer, coverageAnswer, authorityAnswer } from '../frontend/src/chat/answers.ts';
import { buildChatIndex, sourceEvidence, validEvidence } from '../frontend/src/chat/index.ts';
import { normalizeText, splitTokens, canonicalToken, quotedExcerpt, importantTokens } from '../frontend/src/chat/language.ts';
import { parseIntent } from '../frontend/src/chat/intent.ts';
import { relevantFindings, explainRanking } from '../frontend/src/chat/retrieve.ts';
import { suggestedQuestions } from '../frontend/src/chat/suggestions.ts';
import { appendExchange, exportTranscript, reportFingerprint } from '../frontend/src/chat/transcript.ts';
import { evidence, finding, report, valueChange } from './chat-fixtures.mjs';

const sample = report();
const index = buildChatIndex(sample);

function answer(question, options = {}) { return answerQuestion(index, question, options); }
function ids(answer) { return answer.findingIds; }

test('buildChatIndex preserves original finding ordering and source boundaries', () => {
  assert.deepEqual(index.entries.map(entry => entry.finding.id), ['f1', 'f2', 'f3', 'f4', 'f5']);
  assert.equal(index.omittedFindings, 0);
  assert.equal(index.limited, false);
  assert.equal(index.sourceDocumentCount, 2);
  assert.ok(index.averageLength > 0);
});

test('overview reflects four statuses without claiming official verification', () => {
  const answer = overviewAnswer(sample);
  assert.equal(answer.kind, 'overview');
  assert.match(answer.paragraphs[0], /5 findings/);
  assert.match(answer.paragraphs[0], /2 matched text differences/);
  assert.match(answer.paragraphs[0], /2 possible changes/);
  assert.match(answer.paragraphs[0], /1 unmatched statement/);
  assert.match(answer.limitation, /not a verified official notice/);
  assert.equal(answer.citations.length, 0);
});

test('generic summary yields report summary, never speculative added facts', () => {
  for (const question of ['Summarize all recorded changes.', 'What changed?', 'Give an overview']) {
    const result = answer(question);
    assert.equal(result.kind, 'overview', question);
    assert.equal(result.findingIds.length, 0);
  }
});

test('category question about deadlines cites the original and revised PDF', () => {
  const result = answer('Which registration deadlines changed?');
  assert.equal(result.kind, 'findings');
  assert.deepEqual(ids(result), ['f1']);
  assert.equal(result.citations.length, 2);
  assert.deepEqual(result.citations.map(c => c.documentId), ['original', 'revised']);
  assert.match(result.bullets[0], /10 June 2026/);
  assert.match(result.bullets[0], /20 June 2026/);
  assert.ok(result.citations.every(c => c.evidence.bbox.length === 4));
});

test('fee alias maps payments to fee findings with report-backed citations', () => {
  const result = answer('What changed about the examination payment?');
  assert.equal(result.kind, 'findings');
  assert.deepEqual(ids(result), ['f2']);
  assert.match(result.bullets[0], /INR 400/);
  assert.match(result.bullets[0], /INR 450/);
});

test('application alias family finds deadline text without inventing authority', () => {
  const result = answer('What happened to the registration application deadline?');
  assert.deepEqual(ids(result), ['f1']);
  assert.match(result.limitation, /official notice/);
});

test('eligibility is possible rather than confirmed', () => {
  const result = answer('Was the physics eligibility condition changed?');
  assert.deepEqual(ids(result), ['f3']);
  assert.match(result.bullets[0], /Possible change requiring review/);
  assert.match(result.paragraphs.join(' '), /uncertain/);
});

test('AI suggestion remains review-only, even when it includes both passages', () => {
  const result = answer('What changed in morning hall entry time?');
  assert.deepEqual(ids(result), ['f5']);
  assert.match(result.bullets[0], /local-AI pairing/);
  assert.match(result.bullets[0], /uncertain interpretation/);
});

test('unmatched original statement does not imply cancellation', () => {
  const result = answer('What happened to offline verification?');
  assert.deepEqual(ids(result), ['f4']);
  assert.match(result.bullets[0], /does not prove cancellation/);
  assert.equal(result.citations.length, 1);
});

test('role-specific query selects revised citations when available', () => {
  const result = answer('What does the revised registration deadline say?');
  assert.deepEqual(ids(result), ['f1']);
  assert.deepEqual(result.citations.map(c => c.documentId), ['revised']);
});

test('role-specific query selects original citations when available', () => {
  const result = answer('What did the original registration deadline say?');
  assert.deepEqual(ids(result), ['f1']);
  assert.deepEqual(result.citations.map(c => c.documentId), ['original']);
});

test('comparison query cites both sides when both sides are present', () => {
  const result = answer('Compare original vs revised examination fee');
  assert.deepEqual(ids(result), ['f2']);
  assert.deepEqual(result.citations.map(c => c.documentId), ['original', 'revised']);
});

test('fully absent answer abstains rather than using unrelated category results', () => {
  const result = answer('What was the chemistry laboratory registration deadline?');
  assert.equal(result.kind, 'no_evidence');
  assert.equal(result.certainty, 'not_found');
  assert.deepEqual(result.citations, []);
});

test('unseen document topic abstains', () => {
  const result = answer('Is there a scholarship from IIT Madras?');
  assert.equal(result.kind, 'no_evidence');
  assert.equal(result.citations.length, 0);
});

test('coverage describes pages and OCR without suggesting text completeness', () => {
  const result = coverageAnswer(sample);
  assert.equal(result.kind, 'coverage');
  assert.match(result.paragraphs.join(' '), /cannot prove/);
  assert.equal(result.bullets.length, 2);
});

test('coverage discloses unreadable pages, OCR and unchecked images', () => {
  const r = report([], {
    text_coverage: 'partial',
    documents: [
      { ...sample.documents[0], pages_with_text: 1, pages_without_text: [2], ocr_page_count: 1, ocr_pages: [1] },
      { ...sample.documents[1], pages_with_unchecked_images: [1] },
    ],
  });
  const result = coverageAnswer(r);
  assert.match(result.paragraphs.join(' '), /no extractable text/);
  assert.match(result.paragraphs.join(' '), /machine-transcribed/);
  assert.match(result.paragraphs.join(' '), /image content/);
});

test('authority response rejects user-facing claim of issuer certification', () => {
  const result = authorityAnswer(sample);
  assert.equal(result.kind, 'authority');
  assert.match(result.paragraphs.join(' '), /does not establish/);
  assert.equal(result.citations.length, 0);
});

test('question asking about government authority uses dedicated caveat', () => {
  assert.equal(answer('Is this an official government verified notice?').kind, 'authority');
});

test('help response lists supported questions and local boundaries', () => {
  const result = helpAnswer();
  assert.equal(result.kind, 'help');
  assert.ok(result.bullets.length >= 4);
  assert.match(result.paragraphs.join(' '), /not generative AI/);
});

test('help query uses help answer rather than source retrieval', () => {
  assert.equal(answer('help').kind, 'help');
});

test('count queries report exact report-entry counts', () => {
  const result = answer('How many confirmed changes?');
  assert.equal(result.kind, 'overview');
  assert.match(result.paragraphs[0], /2 findings/);
  assert.match(result.paragraphs[1], /not distinct real-world rules/);
});

test('count queries support category and status intersections', () => {
  const result = answer('How many possible eligibility changes?');
  assert.equal(result.kind, 'overview');
  assert.match(result.paragraphs[0], /1 finding/);
});

test('plural missing-information and contradiction requests scope exact count status', () => {
  assert.equal(parseIntent('How many unmatched statements?').status, 'missing_information');
  const missing = answer('How many unmatched statements?');
  assert.equal(missing.kind, 'overview');
  assert.match(missing.paragraphs[0], /1 finding/);
  const contradictions = answer('How many contradictions?');
  assert.equal(parseIntent('How many contradictions?').status, 'contradiction');
  assert.match(contradictions.paragraphs[0], /0 findings/);
});

test('specific count includes only matching topic and cites source pages', () => {
  const result = answer('How many registration deadlines changed?');
  assert.equal(result.kind, 'overview');
  assert.match(result.paragraphs[0], /1 source-backed finding/);
  assert.deepEqual(ids(result), ['f1']);
  assert.deepEqual(result.citations.map(item => item.documentId), ['original', 'revised']);
});

test('count with unsupported identifying terms abstains instead of returning category total', () => {
  const result = answer('How many nursing deadlines changed in 2027?');
  assert.equal(result.kind, 'no_evidence');
  assert.deepEqual(ids(result), []);
  assert.equal(result.citations.length, 0);
});

test('count requires identifying tokens in a cited PDF passage rather than derived metadata', () => {
  const injected = report([finding({
    id: 'f1', category: 'deadline',
    original: 'Registration deadline changed 10 June 2026',
    revised: 'Registration deadline changed 20 June 2026',
    fieldChanges: [valueChange('date', 'Nursing 2027', 'Nursing 2028')],
  })]);
  const response = answerQuestion(buildChatIndex(injected), 'How many nursing deadlines changed?');
  assert.equal(response.kind, 'no_evidence');
  assert.equal(response.citations.length, 0);
});

test('role-restricted topic counts cannot borrow matching words from the other PDF', () => {
  const source = report([finding({
    id: 'f1', category: 'deadline',
    original: 'Nursing application deadline 10 June 2026',
    revised: 'Application deadline 20 June 2026',
  })]);
  const indexed = buildChatIndex(source);
  const revised = answerQuestion(indexed, 'How many revised nursing deadlines?');
  assert.equal(revised.kind, 'no_evidence');
  assert.equal(revised.citations.length, 0);
  const original = answerQuestion(indexed, 'How many original nursing deadlines?');
  assert.equal(original.kind, 'overview');
  assert.deepEqual(original.citations.map(item => item.documentId), ['original']);
});

test('count does not combine identifying terms across unrelated PDF quotations', () => {
  const source = report([finding({
    id: 'f1', category: 'deadline',
    original: 'Nursing registration deadline 10 June 2026',
    revised: 'Scholarship application deadline 20 June 2026',
  })]);
  const response = answerQuestion(buildChatIndex(source), 'How many nursing scholarship deadlines?');
  assert.equal(response.kind, 'no_evidence');
  assert.equal(response.citations.length, 0);
});

test('specific count prioritizes a supporting quotation with a one-citation budget', () => {
  const source = report([finding({
    id: 'f1', category: 'deadline',
    original: 'Registration deadline 10 June 2026',
    revised: 'Nursing application deadline 20 June 2026',
  })]);
  const response = answerQuestion(buildChatIndex(source), 'How many nursing deadlines?', {
    maxCitations: 1,
  });
  assert.equal(response.kind, 'overview');
  assert.equal(response.citations.length, 1);
  assert.equal(response.citations[0].documentId, 'revised');
  assert.match(response.citations[0].text, /Nursing/);
});

test('ordinary chat cannot combine unrelated PDF passages into a composite topic', () => {
  const source = report([finding({
    id: 'f1', category: 'deadline',
    original: 'Nursing registration deadline 10 June 2026',
    revised: 'Scholarship application deadline 20 June 2026',
  })]);
  const response = answerQuestion(buildChatIndex(source),
    'What changed about nursing scholarship deadlines?');
  assert.equal(response.kind, 'no_evidence');
  assert.deepEqual(response.findingIds, []);
  assert.deepEqual(response.citations, []);
});

test('ordinary chat prioritizes topic-bearing quote when only one citation fits', () => {
  const source = report([finding({
    id: 'f1', category: 'deadline',
    original: 'Registration deadline 10 June 2026',
    revised: 'Nursing application deadline 20 June 2026',
  })]);
  const response = answerQuestion(buildChatIndex(source),
    'What changed about nursing deadlines?', { maxCitations: 1 });
  assert.equal(response.kind, 'findings');
  assert.deepEqual(response.findingIds, ['f1']);
  assert.equal(response.citations.length, 1);
  assert.equal(response.citations[0].documentId, 'revised');
  assert.match(response.citations[0].text, /Nursing/);
});

test('ordinary chat cannot treat metadata-only topic words as citation evidence', () => {
  const source = report([finding({
    id: 'f1', category: 'deadline',
    original: 'Registration deadline 10 June 2026',
    revised: 'Registration deadline 20 June 2026',
    fieldChanges: [valueChange('date', 'Nursing 2027', 'Nursing 2028')],
  })]);
  const response = answerQuestion(buildChatIndex(source), 'What changed about nursing deadlines?');
  assert.equal(response.kind, 'no_evidence');
  assert.equal(response.citations.length, 0);
});

test('ordinary revised-only chat cannot borrow the named topic from original text', () => {
  const source = report([finding({
    id: 'f1', category: 'deadline',
    original: 'Nursing registration deadline 10 June 2026',
    revised: 'Registration deadline 20 June 2026',
  })]);
  const local = buildChatIndex(source);
  const revised = answerQuestion(local, 'What does the revised nursing deadline say?');
  assert.equal(revised.kind, 'no_evidence');
  assert.equal(revised.citations.length, 0);
  const original = answerQuestion(local, 'What did the original nursing deadline say?');
  assert.equal(original.kind, 'findings');
  assert.deepEqual(original.citations.map(item => item.documentId), ['original']);
});

test('role-specific count cannot include evidence from the other PDF', () => {
  const result = answer('How many revised offline verification instructions?');
  assert.equal(result.kind, 'no_evidence');
  assert.equal(result.citations.length, 0);
});

test('asking for a total fee is a value question, not a finding count', () => {
  const result = answer('What is the total examination fee?');
  assert.equal(result.kind, 'findings');
  assert.deepEqual(ids(result), ['f2']);
  assert.ok(result.citations.length >= 1);
});

test('specific count states a lower bound when the evidence index was truncated', () => {
  const limited = buildChatIndex(sample, 1);
  const result = answerQuestion(limited, 'How many registration deadlines changed?');
  assert.equal(result.kind, 'overview');
  assert.match(result.paragraphs[0], /At least 1 source-backed finding/);
  assert.match(result.paragraphs.join(' '), /4 later findings were not indexed/);
  assert.deepEqual(ids(result), ['f1']);
});


test('specific followup inherits prior user intent without consuming answer text', () => {
  const previous = { id: 1, question: 'What changed about the registration deadline?', answer: helpAnswer() };
  const result = answer('And the revised version?', { previous });
  assert.deepEqual(ids(result), ['f1']);
  assert.ok(result.citations.every(c => c.documentId === 'revised'));
});

test('non-followup does not inherit previous topic', () => {
  const previous = { id: 1, question: 'Which fees changed?', answer: helpAnswer() };
  const result = answer('Is there an astronomy scholarship?', { previous });
  assert.equal(result.kind, 'no_evidence');
});

test('empty and whitespace-only query has no evidence', () => {
  for (const query of ['', ' ', '\n\t ']) {
    const result = answer(query);
    assert.equal(result.kind, 'no_evidence');
    assert.deepEqual(result.citations, []);
  }
});

test('questions exceeding the input limit receive an explicit limit', () => {
  const result = answer('x'.repeat(501));
  assert.equal(result.kind, 'no_evidence');
  assert.match(result.paragraphs[0], /500/);
});

test('determinism across repeated questions including tied ranking', () => {
  const first = answer('Which fees changed?');
  for (let n = 0; n < 30; n += 1) assert.deepEqual(answer('Which fees changed?'), first);
});

test('normalized tokens preserve multilingual proper names and strip bidi controls', () => {
  assert.equal(normalizeText('  आवेदन\u202e Registration – June  '), 'आवेदन registration june');
  assert.deepEqual(splitTokens('FEE: INR-400'), ['fee', 'inr', '400']);
  assert.equal(canonicalToken('applications'), 'application');
  assert.deepEqual(importantTokens(['which', 'fee', 'payment', 'the']), ['fee', 'payment']);
});

test('excerpt truncates source text without malformed surrogate pairs', () => {
  assert.equal(quotedExcerpt('a'.repeat(600), 40).length, 40);
  assert.ok(quotedExcerpt('👋'.repeat(50), 40).endsWith('…'));
});

test('parseIntent identifies role, category and value type', () => {
  const parsed = parseIntent('What did the original application deadline date say?');
  assert.equal(parsed.category, 'deadline');
  assert.equal(parsed.requestedRole, 'original');
  assert.equal(parsed.valueRequested, 'date');
});

test('sourceEvidence removes exact duplicates in a finding', () => {
  const item = finding({ id: 'duplicate', category: 'fee', original: 'Fee 10', revised: 'Fee 20' });
  item.supporting_evidence.push({ ...item.original });
  assert.equal(sourceEvidence(item, sample).length, 2);
});

test('validEvidence checks page bounds, document identity and box shape', () => {
  const valid = evidence('original', 'Source line');
  assert.equal(validEvidence(valid, sample), true);
  for (const bad of [
    { ...valid, page: 0 },
    { ...valid, page: 4 },
    { ...valid, filename: 'spoofed.pdf' },
    { ...valid, bbox: [20, 30, 10, 40] },
    { ...valid, bbox: [0, 0, Infinity, 1] },
    { ...valid, page_rotation: 21 },
    { ...valid, text: '' },
    { ...valid, page_width: 0 },
  ]) assert.equal(validEvidence(bad, sample), false);
});

test('suggestions follow actual report topics rather than generic hallucinations', () => {
  const result = suggestedQuestions(sample);
  assert.ok(result.some(q => /fee|deadline/iu.test(q)));
  assert.ok(result.length <= 4);
});

test('empty reports still propose valid bounded questions', () => {
  assert.deepEqual(suggestedQuestions(report([])), ['Summarize all recorded changes.', 'Which findings need human review?']);
});

test('report fingerprint identifies original + revised source SHA', () => {
  assert.match(reportFingerprint(sample), /^original:a{64}\|revised:b{64}$/);
});

test('appendExchange enforces in-memory history cap', () => {
  let history = [];
  for (let n = 1; n <= 31; n += 1) {
    history = appendExchange(history, { id: n, question: `Question ${n}`, answer: helpAnswer() });
  }
  assert.equal(history.length, 20);
  assert.equal(history[0].id, 12);
  assert.equal(history.at(-1).id, 31);
});

test('exported transcript has no raw PDF bytes and includes structured citations', () => {
  const response = answer('Which registration deadline changed?');
  const output = exportTranscript(sample, [{ id: 1, question: 'Which registration deadline changed?', answer: response }]);
  const parsed = JSON.parse(output);
  assert.equal(parsed.schema_version, 1);
  assert.equal(parsed.exchanges[0].answer.citations.length, 2);
  assert.equal(parsed.documents.length, 2);
  assert.ok(!('pdf_bytes' in parsed));
  assert.ok(!('original_file' in parsed));
});

test('rank diagnostics do not leak unnecessary raw source passages', () => {
  const output = explainRanking(index, parseIntent('registration deadline'));
  assert.deepEqual(output.map(item => item.findingId), ['f1']);
  assert.ok(!JSON.stringify(output).includes('Registration application'));
});

test('retrieval caps the number of selected results', () => {
  const result = relevantFindings(index, parseIntent('fee'), 1);
  assert.equal(result.length, 1);
});

test('source references respect explicit bbox metadata', () => {
  const result = answer('registration deadline');
  assert.ok(result.citations.every(citation => Array.isArray(citation.evidence.bbox)));
  assert.equal(result.citations[0].filename, 'original-notice.pdf');
});

test('field extraction includes numeric value changes without inventing units', () => {
  const v = valueChange('amount', 'INR 999', 'INR 1299');
  const r = report([finding({ id: 'g1', category: 'fee', original: 'Fee INR 999', revised: 'Fee INR 1299', fieldChanges: [v] })]);
  const output = answerQuestion(buildChatIndex(r), 'What fee changed?');
  assert.match(output.bullets[0], /INR 999/);
  assert.match(output.bullets[0], /INR 1299/);
});

test('coverage question suggestion triggers coverage explanation', () => {
  const result = answer('Which PDF pages need checking?');
  assert.equal(result.kind, 'coverage');
});

test('review question suggestion triggers uncertainty overview', () => {
  const result = answer('Which findings need human review?');
  assert.equal(result.kind, 'overview');
  assert.match(result.paragraphs[0], /3 findings/);
  assert.match(result.paragraphs.join(' '), /review findings panel/);
});

test('next-step question provides a bounded human-review checklist rather than compliance advice', () => {
  const r = report();
  const answer = answerQuestion(buildChatIndex(r), 'What should I do next?');
  assert.equal(answer.heading, 'Source checks to perform next');
  assert.ok(answer.bullets.length > 0);
  assert.ok(answer.bullets.every(line => line.includes('PDF page')));
  assert.ok(answer.citations.length > 0);
  assert.ok(answer.findingIds.every(id => r.findings.some(f => f.id === id)));
  assert.match(answer.limitation, /not a verified official notice/i);
});

test('next-step question does not infer completion from an empty checklist', () => {
  const r = report([], { checklist: [] });
  const answer = answerQuestion(buildChatIndex(r), 'What should I verify next?');
  assert.equal(answer.bullets.length, 0);
  assert.match(answer.paragraphs.join(' '), /does not prove verification is complete/);
});

test('direct finding ID asks for the exact record and both source locations', () => {
  const result = answerQuestion(buildChatIndex(report()), 'Explain finding #f1');
  assert.equal(result.heading, 'Finding f1');
  assert.deepEqual(result.findingIds, ['f1']);
  assert.ok(result.citations.some(c => c.documentId === 'original'));
  assert.ok(result.citations.some(c => c.documentId === 'revised'));
  assert.match(result.paragraphs[0], /not proof of official authority/);
});

test('direct finding ID can request one source role without hallucinating a counterpart', () => {
  const result = answerQuestion(buildChatIndex(report()), 'Show revised evidence for finding f4');
  assert.equal(result.heading, 'Finding f4');
  assert.equal(result.citations.length, 0);
  assert.equal(result.certainty, 'not_found');
  assert.match(result.paragraphs.join(' '), /does not prove absence/);
});

test('nonexistent explicit finding IDs are not treated as free-form text matches', () => {
  const result = answerQuestion(buildChatIndex(report()), 'Explain finding #f9999');
  assert.equal(result.heading, 'Finding ID not available');
  assert.equal(result.certainty, 'not_found');
  assert.equal(result.citations.length, 0);
});


test('next-step Q&A excludes already reviewed findings without certifying authority', () => {
  const r = report();
  const reviewed = new Set(r.checklist.map(item => item.finding_id));
  const answer = answerQuestion(buildChatIndex(r), 'What should I do next?', { reviewed });
  assert.equal(answer.citations.length, 0);
  assert.match(answer.paragraphs.join(' '), /No source-backed checklist tasks/);
  assert.match(answer.paragraphs.join(' '), /does not prove verification is complete/);
});

test('explicit deadline comparison refuses a revised passage with an invalid page anchor', () => {
  const item = {
    ...finding({
      id: 'f81', category: 'deadline',
      original: 'Beacon Garden registration deadline: 9 April 2028.',
    }),
    revised: evidence('revised', 'Beacon Garden registration deadline: 21 April 2028.', 0),
  };
  const index = buildChatIndex(report([item]));
  const answer = answerQuestion(index, 'Compare the original and revised registration deadline.');
  assert.equal(answer.kind, 'no_evidence');
  assert.deepEqual(answer.citations, []);
  assert.doesNotMatch(answer.bullets.join(' '), /21 April 2028/);
});

test('original-role and finding-ID replies do not quote an uncitable revised fee', () => {
  const item = {
    ...finding({
      id: 'f82', category: 'fee',
      original: 'Ginkgo Walk application fee: INR 240.',
      fieldChanges: [valueChange('amount', 'INR 240', 'INR 875')],
    }),
    revised: evidence('revised', 'Ginkgo Walk application fee: INR 875.', 1, { bbox: [40, 10, 20, 50] }),
  };
  const index = buildChatIndex(report([item]));
  for (const question of ['What was the fee in the original notice?', 'Show finding f82']) {
    const answer = answerQuestion(index, question);
    assert.equal(answer.kind, 'findings');
    assert.deepEqual(answer.citations.map(({ documentId, page }) => [documentId, page]), [['original', 1]]);
    assert.match(answer.bullets.join(' '), /Partial source evidence/);
    assert.doesNotMatch(JSON.stringify(answer), /INR 875/);
  }
});

test('explicit fee comparison retains both exact cited passages when both are valid', () => {
  const item = finding({
    id: 'f83', category: 'fee',
    original: 'Glass Orchard application fee: INR 360.',
    revised: 'Glass Orchard application fee: INR 440.',
  });
  const index = buildChatIndex(report([item]));
  const answer = answerQuestion(index, 'Compare the original and revised application fee.');
  assert.equal(answer.kind, 'findings');
  assert.deepEqual(answer.citations.map(({ documentId, page, text }) => [documentId, page, text]), [
    ['original', 1, 'Glass Orchard application fee: INR 360.'],
    ['revised', 1, 'Glass Orchard application fee: INR 440.'],
  ]);
});

test('explicit comparison cannot use a one-citation budget, but single-role lookup can', () => {
  const actual = finding({
    id: 'f90', category: 'fee',
    original: 'Snowglass application fee: INR 345.',
    revised: 'Snowglass application fee: INR 425.',
  });
  const index = buildChatIndex(report([actual]));
  for (const question of ['Compare the original and revised application fee.', 'Compare original and revised evidence for finding f90']) {
    const answer = answerQuestion(index, question, { maxCitations: 1 });
    assert.equal(answer.kind, 'no_evidence');
    assert.deepEqual(answer.citations, []);
    assert.match(answer.paragraphs.join(' '), /both notice pages/);
  }
  const single = answerQuestion(index, 'What was the fee in the original notice?', { maxCitations: 1 });
  assert.equal(single.kind, 'findings');
  assert.deepEqual(single.citations.map(c => c.documentId), ['original']);
});

test('odd citation budget never quotes another comparison whose pair would be truncated', () => {
  const a = finding({
    id: 'f91', category: 'fee', original: 'Application fee: INR 101.', revised: 'Application fee: INR 201.',
    supporting: [evidence('original', 'Supplement: application fee code only.')],
  });
  const b = finding({
    id: 'f92', category: 'fee', original: 'Application fee: INR 302.', revised: 'Application fee: INR 402.',
  });
  const index = buildChatIndex(report([a,b]));
  const question = 'Compare the original and revised application fee.';
  const full = answerQuestion(index, question);
  assert.equal(full.findingIds.length, 2);
  assert.equal(full.citations.length, 4);
  const limited = answerQuestion(index, question, { maxCitations: 3 });
  assert.equal(limited.kind, 'findings');
  assert.equal(limited.findingIds.length, 1);
  assert.equal(limited.bullets.length, 1);
  assert.deepEqual(limited.citations.map(c => [c.findingId,c.documentId]), [
    [limited.findingIds[0], 'original'], [limited.findingIds[0], 'revised'],
  ]);
  assert.match(limited.paragraphs.join(' '), /exceed the citation limit/);
  assert.doesNotMatch(JSON.stringify(limited), /Supplement/);
});
