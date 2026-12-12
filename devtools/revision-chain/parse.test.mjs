import test from 'node:test';
import assert from 'node:assert/strict';
import { importRevisionAudit, importRevisionIndex, reconcileIndex,
  RevisionImportError, strictParse } from '../../frontend/src/revision-chain/parse.ts';
import { audit, index, body, randomHash } from './fixtures.mjs';

function reject(mutator, pattern) {
  const candidate = audit();
  mutator(candidate);
  assert.throws(() => importRevisionAudit(body(candidate)), pattern ?? RevisionImportError);
}
function rejectIndex(mutator, pattern) {
  const candidate = index();
  mutator(candidate);
  assert.throws(() => importRevisionIndex(body(candidate)), pattern ?? RevisionImportError);
}

test('real synthetic Python audit imports and stays unverified', () => {
  const parsed = importRevisionAudit(body(audit()));
  assert.equal(parsed.scope_count, 1);
  assert.equal(parsed.mapped_source_fields, 2);
  assert.equal(parsed.pattern_counts.printed_value_reversion_candidate, 1);
  assert.equal(parsed.authority_verified, false);
  assert.equal(parsed.latest_pdf_is_current, false);
  assert.equal(parsed.scopes[0].net_printed_delta?.calendar_day_delta, 0);
});

test('independent index imports and verifies adjacent fingerprint continuity', () => {
  const parsed = importRevisionIndex(body(index()));
  assert.equal(parsed.stages.length, 2);
  assert.equal(parsed.stages[0].revised_sha256, parsed.stages[1].original_sha256);
  assert.equal(parsed.authority_verified, false);
});

test('full Python-generated audit reconciles to index', () => {
  const parsed = importRevisionAudit(body(audit()));
  const expected = importRevisionIndex(body(index()));
  assert.doesNotThrow(() => reconcileIndex(parsed, expected));
});

function auditAsValueKind(kind) {
  const source = audit();
  const scope = source.scopes[0];
  const values = {
    time: ['09:00', '10:00'],
    amount: ['INR 100.00', 'INR 125.00'],
    percentage: ['60', '65'],
    age: ['18', '21'],
    count: ['120', '150'],
    qualification: ['btech', 'mtech'],
    experience: ['24', '36'],
    modality: ['required', 'permitted'],
  }[kind];
  scope.value_kind = kind;
  for (const occurrence of scope.source_occurrences) occurrence.value_kind = kind;
  scope.printed_transitions[0].original_canonical = values[0];
  scope.printed_transitions[0].revised_canonical = values[1];
  scope.printed_transitions[1].original_canonical = values[1];
  scope.printed_transitions[1].revised_canonical = values[0];
  const common = {
    kind,
    first_printed: values[0],
    last_printed: values[0],
    same_syntactic_value: true,
    manually_mapped_and_verified: false,
  };
  if (kind === 'time') scope.net_printed_delta = {
    ...common, calendar_day_delta: null, clock_time_zone_known: false,
  };
  else if (kind === 'amount') scope.net_printed_delta = {
    ...common, printed_inr_delta: '0.00',
  };
  else if (kind === 'percentage') scope.net_printed_delta = {
    ...common, printed_percentage_point_delta: '0',
  };
  else if (kind === 'age') scope.net_printed_delta = {
    ...common, printed_age_year_delta: 0,
  };
  else if (kind === 'count') scope.net_printed_delta = {
    ...common, printed_position_delta: 0,
  };
  else if (kind === 'experience') scope.net_printed_delta = {
    ...common, printed_experience_month_delta: 0,
  };
  else if (kind === 'qualification') scope.net_printed_delta = {
    ...common, qualification_equivalence_inferred: false,
  };
  else if (kind === 'modality') scope.net_printed_delta = {
    ...common, policy_effect_inferred: false,
  };
  return source;
}

for (const kind of [
  'time', 'amount', 'percentage', 'age', 'count', 'qualification', 'experience', 'modality',
]) {
  test(`structured revision kind ${kind} imports without authority claims`, () => {
    const parsed = importRevisionAudit(body(auditAsValueKind(kind)));
    assert.equal(parsed.scopes[0].value_kind, kind);
    assert.equal(parsed.scopes[0].net_printed_delta?.kind, kind);
    assert.equal(parsed.authority_verified, false);
  });
}

for (const [name, raw] of [
  ['empty input', ''], ['unterminated map', '{'], ['trailing garbage', '{}undefined'],
  ['extra object', '{}{}'], ['missing value', '{"a":}'],
  ['duplicate root member', '{"a":1,"a":2}'],
  ['duplicate nested member', '{"a":{"a":1,"a":2}}'],
  ['escaped duplicate', '{"k":1,"\\u006b":2}'],
  ['duplicate in list', '[{"a":1,"a":3}]'],
  ['nonfinite value', '{"a":1e999}'], ['NaN constant', '{"a":NaN}'],
  ['Infinity constant', '{"a":Infinity}'], ['invalid leading zeros', '{"a":01}'],
  ['boolean text not JSON', '{"a":False}'],
  ['prototype poisoning', '{"__proto__":1,"__proto__":2}'],
  ['deep nesting', '['.repeat(43) + '0' + ']'.repeat(43)],
  ['trailing comma', '{"a":1,}'],
  ['missing comma', '{"a":1 "b":2}'],
  ['invalid array', '[1,,2]'],
  ['wrong quote style', "{'x': 1}"],
  ['oversized input', ' '.repeat(8 * 1024 * 1024 + 1)],
]) test(`strict JSON rejects ${name}`, () => {
  assert.throws(() => strictParse(raw), RevisionImportError);
});

for (const [name, mutator] of [
  ['wrong kind', p => p.kind = 'official-comparison'],
  ['missing kind', p => delete p.kind],
  ['extra key', p => p.published = true],
  ['schema number string', p => p.schema_version = '1'],
  ['new schema version', p => p.schema_version = 2],
  ['invalid chain digest', p => p.chain_sha256 = '0'],
  ['uppercase digest', p => p.chain_sha256 = 'A'.repeat(64)],
  ['empty stage count', p => p.stage_count = 0],
  ['boolean stage count', p => p.stage_count = true],
  ['fractional stage count', p => p.stage_count = 1.5],
  ['negative scope count', p => p.scope_count = -1],
  ['wrong total mapped', p => p.mapped_source_fields = 3],
  ['negative unmatched', p => p.unmapped_source_fields = -1],
  ['wrong scope count', p => p.scope_count = 10],
  ['non-array scopes', p => p.scopes = {}],
  ['wrong pattern total', p => p.pattern_counts.unresolved = 1],
  ['additional pattern', p => p.pattern_counts.official = 1],
  ['missing pattern', p => delete p.pattern_counts.unresolved],
  ['authority claim', p => p.authority_verified = true],
  ['independent reviewers claim', p => p.fully_independent_source_review_completed = true],
  ['current PDF claim', p => p.latest_pdf_is_current = true],
  ['complete source series claim', p => p.notice_sequence_complete = true],
  ['boolean flag string', p => p.authority_verified = 'false'],
  ['non-array limitations', p => p.limitations = false],
  ['unbounded limitation', p => p.limitations = ['x'.repeat(701)]],
]) test(`audit fails closed on ${name}`, () => reject(mutator));

for (const [name, mutator] of [
  ['empty ID', p => p.scopes[0].scope_id = ''],
  ['invalid label', p => p.scopes[0].scope_id = 'Personal details'],
  ['wrong note hash', p => p.scopes[0].scope_note_sha256 = 'bad'],
  ['extra nested field', p => p.scopes[0].reviewer = 'official'],
  ['missing source list', p => delete p.scopes[0].source_occurrences],
  ['single occurrence', p => p.scopes[0].source_occurrences.pop()],
  ['duplicate stage', p => p.scopes[0].source_occurrences[1].stage = 0],
  ['reversed stages', p => p.scopes[0].source_occurrences.reverse()],
  ['stage beyond count', p => p.scopes[0].source_occurrences[1].stage = 3],
  ['stage boolean', p => p.scopes[0].source_occurrences[1].stage = true],
  ['invalid finding ID', p => p.scopes[0].source_occurrences[0].finding_id = 'f 1'],
  ['oversized field index', p => p.scopes[0].source_occurrences[0].value_index = 999],
  ['fractional value index', p => p.scopes[0].source_occurrences[0].value_index = 0.5],
  ['unsupported kind', p => p.scopes[0].value_kind = 'password'],
  ['mixed mapped field kinds', p => p.scopes[0].source_occurrences[1].value_kind = 'amount'],
  ['missing timeline ID', p => p.scopes[0].timeline_event_ids.pop()],
  ['long timeline ID', p => p.scopes[0].timeline_event_ids[1] = 'x'.repeat(129)],
  ['missing source hashes', p => p.scopes[0].source_hashes.pop()],
  ['unsupported SHA type', p => p.scopes[0].source_hashes[0].original = true],
  ['missing transition', p => p.scopes[0].printed_transitions.pop()],
  ['invalid transition', p => p.scopes[0].printed_transitions[0].outcome = 'official'],
  ['parsed with missing value', p => p.scopes[0].printed_transitions[0].original_canonical = null],
  ['missing delta', p => delete p.scopes[0].net_printed_delta],
  ['invalid delta kind', p => p.scopes[0].net_printed_delta.kind = 'time'],
  ['false equal-value claim', p => p.scopes[0].net_printed_delta.same_syntactic_value = false],
  ['false manual verification', p => p.scopes[0].net_printed_delta.manually_mapped_and_verified = true],
  ['invalid day delta', p => p.scopes[0].net_printed_delta.calendar_day_delta = '0'],
  ['fake printed INR value', p => p.scopes[0].net_printed_delta.printed_inr_delta = '100'],
  ['false issuer verification', p => p.scopes[0].issuer_verified = true],
  ['false human review flag', p => p.scopes[0].human_source_review_required = false],
  ['false completeness', p => p.scopes[0].source_series_complete = true],
  ['invalid pattern', p => p.scopes[0].pattern = 'official'],
  ['unresolved with confident delta', p => {
    p.scopes[0].pattern = 'unresolved';
    p.scopes[0].uncertainty_reasons = ['Unknown source'];
    p.pattern_counts.unresolved = 1;
    p.pattern_counts.printed_value_reversion_candidate = 0;
  }],
]) test(`scope schema refuses ${name}`, () => reject(mutator));

for (const [name, mutator] of [
  ['wrong kind', p => p.kind = 'issuer-certified-index'],
  ['extra root field', p => p.current = true],
  ['missing root field', p => delete p.stages],
  ['unsupported schema', p => p.schema_version = 2],
  ['empty stages', p => { p.stages = []; p.stage_count = 0; }],
  ['wrong stage count', p => p.stage_count = 3],
  ['tampered first stage index', p => p.stages[0].index = 1],
  ['boolean first index', p => p.stages[0].index = false],
  ['invalid original SHA', p => p.stages[0].original_sha256 = 'bad'],
  ['extra stage field', p => p.stages[0].issued_at = 'today'],
  ['missing page count', p => delete p.stages[0].original_pages],
  ['zero page count', p => p.stages[0].original_pages = 0],
  ['nonfinite page count', p => p.stages[0].original_pages = Number.POSITIVE_INFINITY],
  ['changed intermediate bytes', p => p.stages[1].original_sha256 = randomHash('a')],
  ['changed intermediate page count', p => p.stages[1].original_pages = 3],
  ['wrong timeline digest', p => p.stages[0].timeline_sha256 = false],
  ['false manual mapping requirement', p => p.manual_scope_mapping_required = false],
  ['false authority status', p => p.authority_verified = true],
  ['false completeness', p => p.series_completeness_verified = true],
  ['last notice currentness claim', p => p.last_notice_is_current = true],
]) test(`index parser refuses ${name}`, () => rejectIndex(mutator));

test('index and audit chain digest mismatch is rejected', () => {
  const a = importRevisionAudit(body(audit()));
  const i = index();
  i.chain_sha256 = randomHash('1');
  assert.throws(() => reconcileIndex(a, importRevisionIndex(body(i))), /chain digest/);
});

test('mapped source fingerprint mismatch rejects a reconciled import', () => {
  const a = importRevisionAudit(body(audit()));
  const i = index();
  i.stages[0].original_sha256 = randomHash('1');
  assert.throws(() => reconcileIndex(a, importRevisionIndex(body(i))), /mapped original/);
});

test('misleading unmatched count fails reconciliation even with valid object schema', () => {
  const a = audit();
  a.unmapped_source_fields += 1;
  assert.throws(() => reconcileIndex(importRevisionAudit(body(a)),
    importRevisionIndex(body(index()))), /unmatched/);
});

test('reconciler does not mutate source objects', () => {
  const a = importRevisionAudit(body(audit()));
  const i = importRevisionIndex(body(index()));
  const old = JSON.stringify({a, i});
  reconcileIndex(a, i);
  assert.equal(JSON.stringify({a, i}), old);
});
