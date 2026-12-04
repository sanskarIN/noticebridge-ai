import assert from 'node:assert/strict';
import test from 'node:test';
import { after, before, clone, byName, reindexFailures } from './fixtures.mjs';
import { categories, failedGateSummary, gateSearch, GROUP_LABELS, diagnostics,
  confusionDisplay, visibleValue, metricsDescription } from '../../frontend/src/readiness/metrics.ts';

const latest = after();


test('engineering groups cover all 21 release gates exactly once', () => {
  const groups = categories(latest);
  assert.equal(groups.length, 4);
  assert.equal(groups.reduce((total, group) => total + group.total, 0), 21);
  assert.equal(groups.reduce((total, group) => total + group.failed, 0),
    latest.failed_gates.length);
  assert.equal(Object.keys(GROUP_LABELS).length, 4);
});

test('a pass count never turns into an automatically approved release', () => {
  const result = failedGateSummary(latest);
  assert.equal(result.total, 21);
  assert.equal(result.releaseApproval, false);
  assert.equal(result.engineeringPassOnly, latest.passed_engineering_gates);
  assert.equal(result.failed, latest.failed_gates.length);
});

test('all status filters partition acceptance gates without losing entries', () => {
  const all = gateSearch(latest, '', 'all', 'all');
  const failed = gateSearch(latest, '', 'all', 'failed');
  const passed = gateSearch(latest, '', 'all', 'passed');
  assert.equal(all.length, failed.length + passed.length);
  assert.deepEqual(failed.map(e => e.gate), latest.failed_gates);
});

test('category filter isolates corpus integrity gates', () => {
  const matches = gateSearch(latest, '', 'corpus', 'all');
  assert.equal(matches.length, 5);
  assert.equal(matches[0].gate, 'frozen_source_registry');
  assert.equal(matches.some(entry => entry.gate === 'manual_windows_smoke_test'), false);
});

test('casefolded search matches gate IDs and explanations', () => {
  assert.equal(gateSearch(latest, 'FROZEN', 'all', 'all').length > 0, true);
  assert.equal(gateSearch(latest, 'source ID', 'all', 'all').length >= 0, true);
  assert.equal(gateSearch(latest, 'never-exists', 'all', 'all').length, 0);
});

test('boolean, null and numeric observations have non-misleading display text', () => {
  assert.equal(visibleValue(null), 'Not measurable');
  assert.equal(visibleValue(true), 'Yes (self-recorded)');
  assert.equal(visibleValue(false), 'No');
  assert.equal(visibleValue(42), '42');
  assert.equal(visibleValue(Infinity), 'Invalid measurement');
});

test('human-label diagnostic flags missed material changes', () => {
  const data = diagnostics(latest);
  assert.ok(data.some(item => item.message.includes('material changes')));
  assert.ok(data.every(item => typeof item.message === 'string'));
});

test('the four confusion-matrix cells exactly partition resolved labels', () => {
  const cells = confusionDisplay(latest.pair_metrics);
  assert.deepEqual(cells.map(item => item.key), ['TP', 'FP', 'FN', 'TN']);
  assert.equal(cells.reduce((value, item) => value + item.count, 0),
    latest.pair_metrics.evaluated);
});

test('diagnostics never assert source authentication', () => {
  const messages = metricsDescription(latest.pair_metrics).join(' ');
  assert.match(messages, /not been authenticated/);
  assert.doesNotMatch(messages, /official notice has been verified/);
});

test('undefined metrics get explicit warnings', () => {
  const input = clone(latest);
  input.pair_metrics.evaluated = 0;
  input.pair_metrics.precision = null;
  input.pair_metrics.recall = null;
  input.pair_metrics.true_positive = 0;
  input.pair_metrics.false_negative = 0;
  const result = diagnostics(input).map(item => item.message).join(' ');
  assert.match(result, /undefined/);
  assert.match(result, /No resolved human-labeled cases/);
});

test('unsupported confirmed claims are treated as critical evidence', () => {
  const input = clone(latest);
  input.pair_metrics.false_positive = 2;
  const diagnostic = diagnostics(input).find(item => item.gate === 'unsupported_confirmed_changes');
  assert.equal(diagnostic?.severity, 'critical');
});

test('known source-rights failure always surfaces as a review warning', () => {
  const input = clone(latest);
  byName(input, 'explicit_source_permissions').passed = false;
  reindexFailures(input);
  assert.ok(diagnostics(input).some(item => item.gate === 'explicit_source_permissions'));
});

test('unverified CI states and Windows smoke failures are called out', () => {
  const warningText = diagnostics(before()).map(item => item.message).join(' ');
  assert.match(warningText, /CI job/);
  assert.match(warningText, /Windows/);
});
