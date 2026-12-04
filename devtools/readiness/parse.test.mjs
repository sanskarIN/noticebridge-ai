import assert from 'node:assert/strict';
import test from 'node:test';
import { after, before, alteredAssessment, fileLike, byName, clone, reindexFailures } from './fixtures.mjs';
import { importAssessment, ReadinessImportError, strictParse,
  validateAssessment } from '../../frontend/src/readiness/parse.ts';
import { GATE_NAMES } from '../../frontend/src/readiness/types.ts';

function rejected(mutator) {
  const value = after();
  mutator(value);
  assert.throws(() => validateAssessment(value), ReadinessImportError);
}

test('Python-generated fixtures are recognized as local engineering evidence, not approval', () => {
  for (const assessment of [before(), after()]) {
    const checked = validateAssessment(assessment);
    assert.equal(checked.gates.length, GATE_NAMES.length);
    assert.equal(checked.release_approved, false);
    assert.equal(checked.issuer_authority_verified, false);
    assert.equal(checked.real_world_accuracy_established, false);
    assert.equal(checked.ci_results_independently_verified, false);
  }
});

test('the browser correctly imports and fingerprints the synthetic Python output', async () => {
  const record = await importAssessment(fileLike(after()));
  assert.equal(record.name, 'assessment.json');
  assert.equal(record.digest.length, 64);
  assert.equal(record.assessment.gates.length, 21);
  assert.equal(record.assessment.release_approved, false);
  assert.equal(record.bytes > 1000, true);
});

test('imports of different file contents produce different SHA-256 digests', async () => {
  const initial = await importAssessment(fileLike(before()));
  const current = await importAssessment(fileLike(after()));
  assert.notEqual(initial.digest, current.digest);
  assert.equal(initial.assessment.plan_sha256, current.assessment.plan_sha256);
  assert.equal(initial.assessment.corpus_sha256, current.assessment.corpus_sha256);
});

test('strict JSON preserves harmless escaped punctuation and whitespace', () => {
  const value = strictParse(' { "ab\\u0063" : [1, true, "one\\\"two", null] } ');
  assert.deepEqual(value, { abc: [1, true, 'one"two', null] });
});

for (const token of [
  '{"a":1,"a":2}',
  '{"a":1,"\\u0061":2}',
  '{"a":{"b":1,"b":2}}',
  '{"a":1,"a":1}',
  '{"gates":[{"name":"x","name":"x"}]}',
]) {
  test('duplicate JSON property is not silently accepted', () => {
    assert.throws(() => strictParse(token), ReadinessImportError);
  });
}

for (const invalid of [
  '', '{}{}', 'null trailing', '{"a":Infinity}',
  '{"a":NaN}', '{"a":1e999}', '{"a":}',
  '{"a":[1,2}', '{"a":"unterminated}',
  '{"a":1,}', '{"a":[1,]}', '{"a":{}}[]',
]) {
  test('malformed or nonfinite JSON does not pass the strict import boundary', () => {
    assert.throws(() => strictParse(invalid), ReadinessImportError);
  });
}

test('JSON nesting is bounded before deep object allocation', () => {
  const deep = '['.repeat(41) + '0' + ']'.repeat(41);
  assert.throws(() => strictParse(deep), /nesting/);
});

test('local JSON files must have safe extensions and size', async () => {
  await assert.rejects(() => importAssessment(fileLike(after(), 'private.txt')));
  await assert.rejects(() => importAssessment({
    name: 'private.json', size: 0, text: async () => JSON.stringify(after()),
  }));
  await assert.rejects(() => importAssessment({
    name: 'private.json', size: 2 * 1024 * 1024 + 1,
    text: async () => JSON.stringify(after()),
  }));
});

for (const [description, transform] of [
  ['missing kind', a => delete a.kind],
  ['unknown kind', a => a.kind = 'issuer-authorized-release'],
  ['missing schema_version', a => delete a.schema_version],
  ['boolean schema_version', a => a.schema_version = true],
  ['future schema_version', a => a.schema_version = 8],
  ['unrecognized added claim', a => a.issuer_authenticated = true],
  ['invalid plan fingerprint', a => a.plan_sha256 = '0'.repeat(63)],
  ['uppercase corpus fingerprint', a => a.corpus_sha256 = 'F'.repeat(64)],
  ['candidate with path separators', a => a.candidate_reference = '../../secret'],
  ['negative review batches', a => a.evaluated_review_batches = -1],
  ['noninteger human cases', a => a.human_review_cases = 4.5],
  ['evaluated cases above total reviewed', a => a.human_review_cases = 1],
  ['missing confusion metric', a => delete a.pair_metrics.recall],
  ['added confusion metric', a => a.pair_metrics.true_confidence = 1],
  ['false human identity verification', a => a.pair_metrics.reviewer_identity_verified = true],
  ['false issuer verification', a => a.pair_metrics.official_source_authenticated = true],
  ['claim release approved', a => a.release_approved = true],
  ['claim issuer verified', a => a.issuer_authority_verified = true],
  ['claim humans independently identified', a => a.independent_human_identity_verified = true],
  ['claim real world accuracy', a => a.real_world_accuracy_established = true],
  ['claim CI was independently verified', a => a.ci_results_independently_verified = true],
  ['omitted restrictions', a => a.restrictions = []],
  ['numeric release restriction', a => a.restrictions[0] = 1],
  ['extra gate', a => a.gates.push(clone(a.gates[0]))],
  ['missing gate', a => a.gates.pop()],
  ['reordered gates', a => a.gates.reverse()],
  ['gate replacement', a => a.gates[0].gate = 'fake_check'],
  ['gate with extra member', a => a.gates[0].publisher_verified = true],
  ['gate without reason', a => delete a.gates[0].explanation],
  ['gate with numeric pass', a => a.gates[0].passed = 1],
  ['gate with numeric infinity', a => a.gates[0].observed = Infinity],
  ['gate with malformed required field', a => a.gates[0].required = 'yes'],
  ['bad failed gate list', a => a.failed_gates = []],
  ['false pass summary', a => a.passed_engineering_gates = !a.passed_engineering_gates],
]) {
  test(`import rejects ${description}`, () => rejected(transform));
}

test('confusion-matrix totals cannot be forged', () => rejected(a => {
  a.pair_metrics.true_positive++;
}));

test('human-positive counts must equal TP plus FN', () => rejected(a => {
  a.pair_metrics.human_material_changes++;
}));

test('machine-positive counts must equal TP plus FP', () => rejected(a => {
  a.pair_metrics.machine_confirmed_changes++;
}));

test('recorded pair precision cannot contradict counts', () => rejected(a => {
  a.pair_metrics.precision = 0.3;
}));

test('recorded pair recall cannot contradict counts', () => rejected(a => {
  a.pair_metrics.recall = 0.9;
}));

test('abstention count is bounded by scored examples', () => rejected(a => {
  a.pair_metrics.machine_abstentions = 100000;
}));

test('valid gate failure can be introduced only with consistent summary', () => {
  const value = alteredAssessment(a => {
    byName(a, 'manual_windows_smoke_test').passed = false;
    reindexFailures(a);
  });
  assert.equal(validateAssessment(value).failed_gates.includes('manual_windows_smoke_test'), true);
});
