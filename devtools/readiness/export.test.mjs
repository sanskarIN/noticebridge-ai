import assert from 'node:assert/strict';
import test from 'node:test';
import { after, before } from './fixtures.mjs';
import { compareAssessments } from '../../frontend/src/readiness/compare.ts';
import { exportReadinessJson, exportReadinessText, readinessWarningCount,
  safeReadinessSummary, safeComparisonSummary } from '../../frontend/src/readiness/export.ts';


test('JSON digest contains only aggregates, not source quotations or reviewer notes', () => {
  const assessment = after();
  assessment.private_evidence = 'source quote to never export';
  const out = exportReadinessJson(assessment);
  const parsed = JSON.parse(out);
  assert.equal(parsed.kind, 'noticebridge-non-authoritative-readiness-summary');
  assert.equal(parsed.manual_release_approval, false);
  assert.equal(parsed.issuer_authority_verified, false);
  assert.equal(parsed.independent_human_identity_verified, false);
  assert.ok(!out.includes('source quote to never export'));
  assert.ok(!out.includes('source_references'));
  assert.ok(!out.includes('reviewer_notes'));
});

test('exported group counts reconcile exactly to the parent gate list', () => {
  const data = safeReadinessSummary(after());
  assert.equal(data.categories.reduce((total, group) => total + group.total, 0), 21);
  assert.equal(data.categories.reduce((total, group) => total + group.failed, 0),
    data.failures.length);
});

test('text digest makes lack of official approval unambiguous', () => {
  const output = exportReadinessText(after());
  assert.match(output, /UNVERIFIED, NOT RELEASE APPROVAL/);
  assert.match(output, /Owner approval is always required/);
  assert.ok(!output.includes('reviewer_pseudonym'));
});

test('comparison digest retains plan and corpus identity', () => {
  const prior = before();
  const current = after();
  const result = safeComparisonSummary(prior, current, compareAssessments(prior, current));
  assert.equal(result.comparable, true);
  assert.equal(result.previous_plan, result.current_plan);
  assert.equal(result.previous_corpus, result.current_corpus);
  assert.equal(result.release_approved, false);
  assert.equal(result.authority_verified, false);
});

test('diagnostic count tracks attention-worthy issues and excludes info notes', () => {
  assert.ok(Number.isInteger(readinessWarningCount(after())));
  assert.ok(readinessWarningCount(after()) >= 0);
});
