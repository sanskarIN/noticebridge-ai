import assert from 'node:assert/strict';
import test from 'node:test';
import { after, before, clone, reindexFailures } from './fixtures.mjs';
import { assessComparability, compareAssessments,
  changedGateDetails } from '../../frontend/src/readiness/compare.ts';


test('Python-generated snapshots have same plan/corpus/candidate and review sizes', () => {
  assert.equal(assessComparability(before(), after()), null);
});

test('recorded CI/manual gate changes are visible but never treated as release approval', () => {
  const result = compareAssessments(before(), after());
  assert.equal(result.comparable, true);
  assert.equal(result.regressed.length, 0);
  assert.ok(result.improved.includes('required_ci_jobs'));
  assert.ok(result.improved.includes('manual_windows_smoke_test'));
  assert.ok(result.improved.includes('demo_permissions'));
  assert.equal(result.deltas.length, 21);
});

for (const [description, change, reason] of [
  ['different plan', value => value.plan_sha256 = '1'.repeat(64), 'different predeclared'],
  ['different corpus', value => value.corpus_sha256 = '2'.repeat(64), 'different frozen'],
  ['different release candidate', value => value.candidate_reference = 'other-candidate', 'different release'],
  ['different review batch count', value => value.evaluated_review_batches++, 'different human-review'],
  ['different human case count', value => value.human_review_cases++, 'different human-review'],
  ['different scored cases', value => value.pair_metrics.evaluated++, 'scored human-review'],
  ['different ambiguous count', value => value.pair_metrics.ambiguous_excluded++, 'scored human-review'],
]) {
  test(`incompatible snapshots are not scored as improvements: ${description}`, () => {
    const changed = clone(after());
    change(changed);
    const output = compareAssessments(before(), changed);
    assert.equal(output.comparable, false);
    assert.match(output.reason, new RegExp(reason));
    assert.deepEqual(output.improved, []);
    assert.deepEqual(output.regressed, []);
    assert.deepEqual(output.deltas, []);
  });
}

test('regressions are labeled when a gate changes from recorded pass to failure', () => {
  const changed = clone(after());
  changed.gates[0].passed = false;
  reindexFailures(changed);
  const result = compareAssessments(after(), changed);
  assert.ok(result.regressed.includes('frozen_source_registry'));
});

test('changed values without changed status are not counted as improvements', () => {
  const changed = clone(after());
  changed.gates[0].observed = false;
  const results = changedGateDetails(after(), changed);
  assert.equal(results[0].kind, 'changed_value');
  assert.equal(compareAssessments(after(), changed).improved.length, 0);
});

test('unchanged snapshots have all gates stable', () => {
  const result = changedGateDetails(after(), after());
  assert.equal(result.length, 21);
  assert.ok(result.every(item => item.kind === 'stable'));
});
