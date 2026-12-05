import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { fileFromBytes, clone, packet } from './fixtures.mjs';
import { sha256 } from '../../frontend/src/independent-review/json.ts';
import {
  ReviewValidationError, reviewerPseudonym, noteText,
  validateReviewPacket, validateReviewSubmission, validateDecision,
  normalizeDecision,
} from '../../frontend/src/independent-review/validate.ts';
import { blankForm } from '../../frontend/src/independent-review/forms.ts';
import { loadReviewPacket } from '../../frontend/src/independent-review/crypto.ts';

const fixture = new URL('./synthetic-packet.json', import.meta.url);

const readFixture = () => JSON.parse(readFileSync(fixture, 'utf8'));

function assertInvalidPacket(mutator, hint) {
  return async () => {
    const value = await packet();
    mutator(value);
    assert.throws(() => validateReviewPacket(value), ReviewValidationError, hint);
  };
}

test('Python-created packet validates in the browser schema', () => {
  const value = validateReviewPacket(readFixture());
  assert.equal(value.cases.length, 5);
  assert.equal(value.authority_verified, false);
  assert.equal(value.human_review_only, true);
  assert.equal(value.cases[0].case_id.startsWith('case-'), true);
});

test('runtime validation does not expose machine status fields', async () => {
  const value = validateReviewPacket(await packet());
  const text = JSON.stringify(value);
  assert.equal(text.includes('machine_status'), false);
  assert.equal(text.includes('semantic_proposal'), false);
});

test('canonical SHA-256 and quote SHA-256 of Python fixture import are checked', async () => {
  const contents = new Uint8Array(readFileSync(fixture));
  const result = await loadReviewPacket(fileFromBytes(contents));
  assert.equal(result.packet.cases.length, 5);
  assert.equal(result.packetSha256.length, 64);
  assert.equal(result.canonicalBytes, contents.length);
  assert.equal(result.source, 'imported_packet');
});

test('quote tampering does not pass browser import even if JSON remains valid', async () => {
  const raw = readFixture();
  raw.cases[0].source_references[0].quote = 'FAKE DEADLINE';
  await assert.rejects(() => loadReviewPacket(fileFromBytes(JSON.stringify(raw))),
    /fingerprint/i);
});

for (const [description, mutate] of [
  ['new unknown root property', p => p.untrusted = true],
  ['missing root case field', p => delete p.cases],
  ['wrong root version', p => p.schema_version = 2],
  ['boolean root version', p => p.schema_version = true],
  ['made-up issuer authority', p => p.authority_verified = true],
  ['incorrect human-only marker', p => p.human_review_only = false],
  ['unverified source kind', p => p.kind = 'trusted-official'],
  ['source fingerprint changes', p => p.source_fingerprints.original = 'xyz'],
  ['missing fingerprint role', p => delete p.source_fingerprints.revised],
  ['unknown fingerprint role', p => p.source_fingerprints.third = 'x'.repeat(64)],
  ['source filename path', p => p.source_roles.original.filename = '../private.pdf'],
  ['source filename non PDF', p => p.source_roles.original.filename = 'original.txt'],
  ['boolean source page count', p => p.source_roles.original.page_count = true],
  ['unbounded source page count', p => p.source_roles.revised.page_count = 99],
  ['duplicate case IDs', p => p.cases[1].case_id = p.cases[0].case_id],
  ['invalid case ID syntax', p => p.cases[0].case_id = 'f1'],
  ['missing source array', p => delete p.cases[0].source_references],
  ['empty source array', p => p.cases[0].source_references = []],
  ['bad PDF role', p => p.cases[0].source_references[0].role = 'both'],
  ['bad evidence filename', p => p.cases[0].source_references[0].filename = 'other.pdf'],
  ['out of range source page', p => p.cases[0].source_references[0].page = 999],
  ['zero source page', p => p.cases[0].source_references[0].page = 0],
  ['boolean source page', p => p.cases[0].source_references[0].page = true],
  ['nonfinite source bbox', p => p.cases[0].source_references[0].bbox[0] = Infinity],
  ['reversed source bbox', p => p.cases[0].source_references[0].bbox = [20,20,10,10]],
  ['empty source quote', p => p.cases[0].source_references[0].quote = ''],
  ['oversized source quote', p => p.cases[0].source_references[0].quote = 'a'.repeat(5001)],
  ['invalid quote checksum', p => p.cases[0].source_references[0].quote_sha256 = 'zzz'],
  ['unknown extraction method', p => p.cases[0].source_references[0].extraction = 'AI-generated'],
  ['invalid limitation type', p => p.limitations = [1]],
  ['empty limitations', p => p.limitations = []],
  ['invalid scope', p => p.scope = 'trusted'],
  ['negative excluded count', p => p.excluded_findings = -1],
  ['empty batch key', p => p.batch_key = ''],
]) {
  test(`invalid packet rejects ${description}`, assertInvalidPacket(mutate, description));
}

test('valid reviewer pseudonyms accept stable limited character set', () => {
  for (const value of ['Reviewer_001', 'user.name', 'Reviewer-AB', 'ABC', 'x'.repeat(64)]) {
    assert.equal(reviewerPseudonym(value), value);
  }
});

test('invalid reviewer pseudonyms cannot escape paths or masquerade as markup', () => {
  for (const value of ['a', '', 'a b', '../file', '<script>', 'z'.repeat(65),
    'Reviewer\u202ebad', null, false]) {
    assert.throws(() => reviewerPseudonym(value), ReviewValidationError);
  }
});

test('review notes accept multiline text without arbitrary HTML execution', () => {
  assert.equal(noteText('  Reviewed <script> as PDF text.\n  '),
    'Reviewed <script> as PDF text.');
});

test('review notes reject bidi controls, hidden escapes and oversized values', () => {
  for (const value of ['A\u202eB', 'A\x00B', 'X'.repeat(1001), 12, null]) {
    assert.throws(() => noteText(value), ReviewValidationError);
  }
});

test('unanswered review form validates as a draft only', async () => {
  const sourcePacket = validateReviewPacket(await packet());
  const form = blankForm(sourcePacket, 'a'.repeat(64), 'Reviewer_001');
  assert.equal(validateReviewSubmission(form, sourcePacket, 'a'.repeat(64), false).decisions.length, 4);
  assert.throws(() => validateReviewSubmission(form, sourcePacket, 'a'.repeat(64), true),
    ReviewValidationError);
});

test('all paired source cases can be labeled as manually confirmed changes', async () => {
  const sourcePacket = validateReviewPacket(await packet());
  const form = blankForm(sourcePacket, 'a'.repeat(64), 'Reviewer_001');
  form.independence_attested = true;
  for (const row of form.decisions) {
    row.relation = 'material_change';
    row.change_kind = 'deadline';
    row.inspection = 'both_pages_checked';
  }
  assert.equal(validateReviewSubmission(form, sourcePacket, 'a'.repeat(64), true).decisions.length, 4);
});

test('single-sided quote cannot certify a material change even with attestation', async () => {
  const sourcePacket = validateReviewPacket(await packet({single: true}));
  const last = sourcePacket.cases.at(-1);
  const decision = {
    case_id: last.case_id, relation: 'material_change',
    change_kind: 'deadline', inspection: 'both_pages_checked', note: '',
  };
  assert.throws(() => validateDecision(decision, last), /Single-sided/i);
  const normalized = normalizeDecision(decision, last);
  assert.equal(normalized.relation, 'insufficient_context');
  assert.equal(normalized.change_kind, 'unknown');
});

for (const [relation, kind, inspection, acceptable] of [
  ['material_change', 'deadline', 'both_pages_checked', true],
  ['material_change', 'exam_date', 'both_pages_checked', true],
  ['material_change', 'unknown', 'both_pages_checked', false],
  ['material_change', 'none', 'both_pages_checked', false],
  ['material_change', 'fee', 'partially_checked', false],
  ['same_requirement', 'none', 'both_pages_checked', true],
  ['same_requirement', 'unknown', 'both_pages_checked', true],
  ['same_requirement', 'deadline', 'both_pages_checked', false],
  ['unrelated_passages', 'none', 'both_pages_checked', true],
  ['unrelated_passages', 'deadline', 'both_pages_checked', false],
  ['insufficient_context', 'unknown', 'partially_checked', true],
  ['insufficient_context', 'deadline', 'partially_checked', false],
  ['unreadable_source', 'unknown', 'not_checked', true],
  ['unreadable_source', 'none', 'not_checked', false],
  ['unanswered', 'unknown', 'not_checked', true],
  ['unanswered', 'unknown', 'both_pages_checked', false],
]) {
  test(`decision contract ${relation}/${kind}/${inspection} => ${acceptable}`, async () => {
    const packetValue = validateReviewPacket(await packet());
    const result = {
      case_id: packetValue.cases[0].case_id, relation,
      change_kind: kind, inspection, note: '',
    };
    if (acceptable) assert.equal(validateDecision(result, packetValue.cases[0]).relation, relation);
    else assert.throws(() => validateDecision(result, packetValue.cases[0]), ReviewValidationError);
  });
}

test('draft restoration never accepts other source fingerprints', async () => {
  const sourcePacket = validateReviewPacket(await packet());
  const form = blankForm(sourcePacket, 'a'.repeat(64), 'Reviewer_001');
  form.source_fingerprints.revised = 'c'.repeat(64);
  assert.throws(() => validateReviewSubmission(form, sourcePacket, 'a'.repeat(64)),
    ReviewValidationError);
});

test('drafts reject an unknown case despite a syntactically valid case ID', async () => {
  const sourcePacket = validateReviewPacket(await packet());
  const form = blankForm(sourcePacket, 'a'.repeat(64), 'Reviewer_001');
  form.decisions[0].case_id = 'case-' + 'f'.repeat(24);
  assert.throws(() => validateReviewSubmission(form, sourcePacket, 'a'.repeat(64)),
    ReviewValidationError);
});

test('drafts reject duplicates rather than taking the last answer', async () => {
  const sourcePacket = validateReviewPacket(await packet());
  const form = blankForm(sourcePacket, 'a'.repeat(64), 'Reviewer_001');
  form.decisions.push(clone(form.decisions[0]));
  assert.throws(() => validateReviewSubmission(form, sourcePacket, 'a'.repeat(64)),
    ReviewValidationError);
});

test('drafts reject an AI-borne authority flag even when source hashes match', async () => {
  const sourcePacket = validateReviewPacket(await packet());
  const form = blankForm(sourcePacket, 'a'.repeat(64), 'Reviewer_001');
  form.authority_verified = true;
  assert.throws(() => validateReviewSubmission(form, sourcePacket, 'a'.repeat(64)),
    ReviewValidationError);
});
