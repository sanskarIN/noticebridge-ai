import test from 'node:test';
import assert from 'node:assert/strict';
import { exportSummary, exportSummaryJson, exportSummaryText } from '../../frontend/src/revision-chain/export.ts';
import { EMPTY_QUERY } from '../../frontend/src/revision-chain/metrics.ts';
import { audit, index } from './fixtures.mjs';

test('JSON summary has explicit nonauthority flags', () => {
  const result = exportSummary(audit(), EMPTY_QUERY, index());
  assert.equal(result.kind, 'noticebridge-local-revision-explorer-summary');
  assert.equal(result.authority_verified, false);
  assert.equal(result.latest_pdf_is_current, false);
  assert.equal(result.official_change_established, false);
  assert.equal(result.release_approved, false);
  assert.equal(result.index_cross_checked, true);
});
test('JSON summary excludes raw quotations and reviewer notes', () => {
  const source = audit();
  const output = exportSummaryJson(source, EMPTY_QUERY, index());
  assert.doesNotMatch(output, /Human reviewer manually aligned/);
  assert.doesNotMatch(output, /Prior original source quote/);
  assert.doesNotMatch(output, /private source text/);
  assert.ok(output.includes(source.chain_sha256));
});
test('filtered exports include only selected scope references', () => {
  const source = audit();
  const empty = exportSummary(source, { ...EMPTY_QUERY, search: 'unknown' }, null);
  assert.equal(empty.selected_scopes.length, 0);
  assert.equal(empty.index_cross_checked, false);
  const included = exportSummary(source, { ...EMPTY_QUERY, search: 'registration' }, null);
  assert.equal(included.selected_scopes.length, 1);
  assert.equal(included.selected_scopes[0].finding_ids[0], 'f1');
});
test('JSON export has stable formatting and trailing newline', () => {
  const first = exportSummaryJson(audit(), EMPTY_QUERY, null);
  const second = exportSummaryJson(audit(), EMPTY_QUERY, null);
  assert.equal(first, second);
  assert.ok(first.endsWith('\n'));
  assert.doesNotThrow(() => JSON.parse(first));
});
test('printed date delta exported as duration, not assumed obligation', () => {
  const item = exportSummary(audit(), EMPTY_QUERY, index()).selected_scopes[0];
  assert.deepEqual(item.printed_delta, { calendar_days: 0 });
  assert.equal(item.review_required, true);
  assert.equal(item.authority_verified, false);
});
test('structured printed deltas export without claiming policy meaning', () => {
  const source = audit();
  const scope = source.scopes[0];
  const cases = [
    [{kind:'percentage',printed_percentage_point_delta:'5'}, {percentage_points:'5'}],
    [{kind:'age',printed_age_year_delta:2}, {age_years:2}],
    [{kind:'count',printed_position_delta:30}, {positions:30}],
    [{kind:'experience',printed_experience_month_delta:12}, {experience_months:12}],
    [{kind:'qualification'}, {qualification_equivalence_inferred:false}],
    [{kind:'modality'}, {policy_effect_inferred:false}],
  ];
  for (const [delta, expected] of cases) {
    scope.net_printed_delta = delta;
    const exported = exportSummary(source, EMPTY_QUERY, null).selected_scopes[0];
    assert.deepEqual(exported.printed_delta, expected);
    assert.equal(exported.authority_verified, false);
  }
});

test('missing net source is not invented into a printed delta', () => {
  const data = audit();
  data.scopes[0].net_printed_delta = null;
  const outcome = exportSummary(data, EMPTY_QUERY, null);
  assert.equal(outcome.selected_scopes[0].printed_delta, null);
});
test('private mapped source SHA-256 values are not accidentally mass-exported', () => {
  const data = audit();
  const result = exportSummaryJson(data, EMPTY_QUERY, index());
  const item = data.scopes[0];
  assert.ok(!result.includes(item.source_hashes[0].original));
  assert.ok(!result.includes(item.source_hashes[1].revised));
  assert.ok(!result.includes(item.scope_note_sha256));
});
test('scope-specific finder identifiers are retained to support manual investigation', () => {
  const data = audit();
  const result = exportSummary(data, EMPTY_QUERY, null);
  assert.deepEqual(result.selected_scopes[0].finding_ids, ['f1', 'f1']);
  assert.deepEqual(result.selected_scopes[0].source_stages, [0, 1]);
});
test('text export includes evidence limitations and explicit nonapproval', () => {
  const content = exportSummaryText(audit(), EMPTY_QUERY, index());
  assert.match(content, /NON-AUTHORITATIVE/);
  assert.match(content, /No verified official deadline/);
  assert.match(content, /No.*release approval/);
  assert.match(content, /fingerprint/);
});
test('text export is independent of browser network features', () => {
  const content = exportSummaryText(audit(), EMPTY_QUERY, null);
  assert.ok(!content.includes('https://'));
  assert.ok(content.endsWith('\n'));
});
test('text export changes when filters select a different subset', () => {
  const all = exportSummaryText(audit(), EMPTY_QUERY, null);
  const filtered = exportSummaryText(audit(), { ...EMPTY_QUERY, onlyUncertain: true }, null);
  assert.notEqual(all, filtered);
  assert.ok(all.includes('registration.deadline'));
  assert.ok(!filtered.includes('registration.deadline'));
});
test('text output quotes no PDF source text', () => {
  const result = exportSummaryText(audit(), EMPTY_QUERY, null);
  assert.ok(!result.includes('Prior original source quote'));
  assert.ok(!result.includes('Human reviewer manually aligned'));
});
