import test from 'node:test';
import assert from 'node:assert/strict';
import { aggregate, EMPTY_QUERY, filterScopes, formatDelta,
  insights, safeNarrative, stageSummary } from '../../frontend/src/revision-chain/metrics.ts';
import { PATTERNS } from '../../frontend/src/revision-chain/types.ts';
import { audit, index } from './fixtures.mjs';

const q = () => structuredClone(EMPTY_QUERY);

test('filtering all shows the one human mapped synthetic scope', () => {
  assert.deepEqual(filterScopes(audit(), q()).map(s => s.scope_id), ['registration.deadline']);
});
test('filter search uses names and no source content', () => {
  const source = audit();
  assert.equal(filterScopes(source, { ...q(), search: 'REGISTRATION' }).length, 1);
  assert.equal(filterScopes(source, { ...q(), search: 'f1' }).length, 1);
  assert.equal(filterScopes(source, { ...q(), search: 'revERSal' }).length, 1);
  assert.equal(filterScopes(source, { ...q(), search: 'secret source PDF quote' }).length, 0);
});
test('filter search uses NFKC Unicode normalization', () => {
  assert.equal(filterScopes(audit(), { ...q(), search: 'ｒｅｇｉｓｔｒａｔｉｏｎ' }).length, 1);
});
test('only uncertain does not mislabel a parsed reversal as an uncertain transition', () => {
  assert.equal(filterScopes(audit(), { ...q(), onlyUncertain: true }).length, 0);
});
test('exact type and pattern can be combined', () => {
  const source = audit();
  assert.equal(filterScopes(source, { ...q(), kind: 'date',
    pattern: 'printed_value_reversion_candidate' }).length, 1);
  assert.equal(filterScopes(source, { ...q(), kind: 'time' }).length, 0);
  assert.equal(filterScopes(source, { ...q(), kind: 'amount' }).length, 0);
  assert.equal(filterScopes(source, { ...q(), pattern: 'changed_printed_value' }).length, 0);
});
test('unresolved scopes show up under risk-first filter', () => {
  const source = audit();
  source.scopes[0].pattern = 'unresolved';
  source.scopes[0].uncertainty_reasons = ['Source continuity is uncertain'];
  assert.equal(filterScopes(source, { ...q(), onlyUncertain: true }).length, 1);
});
test('filter results are references and do not change input', () => {
  const source = audit();
  const before = JSON.stringify(source);
  filterScopes(source, { ...q(), search: 'registration' });
  assert.equal(JSON.stringify(source), before);
});

test('basic aggregate cannot certify authority or release', () => {
  const source = audit();
  const result = aggregate(source);
  assert.equal(result.stages, 2);
  assert.equal(result.mappedScopes, 1);
  assert.equal(result.mappedFields, 2);
  assert.equal(result.kinds.date, 1);
  assert.equal(result.kinds.amount, 0);
  assert.equal(result.unmappedFields, 0);
  assert.equal(result.authorityVerified, false);
  assert.equal(result.releaseApproved, false);
  assert.equal(result.humanReviewRequired, true);
});
test('all pattern totals match counts in the source', () => {
  const source = audit();
  const data = aggregate(source);
  for (const pattern of PATTERNS) {
    assert.equal(data.patterns[pattern], source.pattern_counts[pattern]);
  }
});
test('metrics count different field kinds without proposing a new requirement match', () => {
  const source = audit();
  source.scopes.push({ ...source.scopes[0], scope_id: 'fees.scope', value_kind: 'amount' });
  source.scopes.push({ ...source.scopes[0], scope_id: 'clock.scope', value_kind: 'time' });
  const value = aggregate(source);
  assert.equal(value.kinds.date, 1);
  assert.equal(value.kinds.amount, 1);
  assert.equal(value.kinds.time, 1);
});
test('aggregate tracks every structured field kind independently', () => {
  const source = audit();
  for (const kind of ['percentage','age','count','qualification','experience','modality']) {
    source.scopes.push({ ...structuredClone(source.scopes[0]),
      scope_id: `scope.${kind}`, value_kind: kind });
  }
  const value = aggregate(source);
  assert.equal(value.kinds.date, 1);
  for (const kind of ['percentage','age','count','qualification','experience','modality']) {
    assert.equal(value.kinds[kind], 1);
  }
});
test('structured eligibility, vacancy and modality deltas stay review-only text', () => {
  const source = audit();
  const scope = source.scopes[0];
  const examples = [
    [{kind:'percentage',printed_percentage_point_delta:'5'}, /5 percentage point/],
    [{kind:'age',printed_age_year_delta:2}, /2 year/],
    [{kind:'count',printed_position_delta:30}, /30 position/],
    [{kind:'experience',printed_experience_month_delta:12}, /12 month/],
    [{kind:'qualification',first_printed:'btech',last_printed:'mtech'}, /equivalence unverified/],
    [{kind:'modality',first_printed:'required',last_printed:'permitted'}, /policy effect unverified/],
  ];
  for (const [delta, pattern] of examples) {
    scope.net_printed_delta = delta;
    assert.match(formatDelta(scope), pattern);
  }
});

test('date delta never implies that a calendar event was scheduled', () => {
  const source = audit();
  const result = formatDelta(source.scopes[0]);
  assert.match(result, /0 calendar day/);
  assert.doesNotMatch(result, /scheduled|official|deadline/);
});
test('missing parsed net value explicitly asks for PDF inspection', () => {
  const source = audit();
  source.scopes[0].net_printed_delta = null;
  assert.match(formatDelta(source.scopes[0]), /Cannot compute/);
  assert.match(formatDelta(source.scopes[0]), /inspect the PDF/);
});
test('fees retain exact decimal string rather than floating point', () => {
  const source = audit();
  source.scopes[0].net_printed_delta = { kind: 'amount', printed_inr_delta: '-0.10' };
  assert.equal(formatDelta(source.scopes[0]), 'INR -0.10 between printed amounts');
});
test('time-of-day output calls out unverified time zone', () => {
  const source = audit();
  source.scopes[0].net_printed_delta = {
    kind: 'time', first_printed: '10:00', last_printed: '11:00',
  };
  assert.match(formatDelta(source.scopes[0]), /time zone unverified/);
});
test('conservative narrative keeps human mapping and official authority separate', () => {
  const source = audit();
  const story = safeNarrative(source, source.scopes[0]).join(' ');
  assert.match(story, /Human-mapped/);
  assert.match(story, /no issuing authority/);
  assert.match(story, /may omit other revisions/);
});
test('stage summary is only hash and count metadata', () => {
  const rows = stageSummary(index());
  assert.equal(rows.length, 2);
  assert.equal(rows[0].label, 'Stage 1');
  assert.equal(rows[0].revised, rows[1].original);
  assert.equal(rows[0].original.length, 64);
  assert.equal(typeof rows[0].findings, 'number');
});
test('insights include manual verification even when no problems found', () => {
  const source = audit();
  const list = insights(source, index());
  assert.ok(list.some(item => item.key === 'authority'));
  assert.ok(list.some(item => item.key === 'current'));
  assert.ok(list.every(item => item.text.length > 0));
});
test('insights call for index import if no index is available', () => {
  assert.ok(insights(audit(), null).some(item => item.key === 'index'));
  assert.ok(!insights(audit(), index()).some(item => item.key === 'index'));
});
test('insights include missing mapped requirements', () => {
  const source = audit();
  source.unmapped_source_fields = 5;
  assert.ok(insights(source, index()).some(item => item.key === 'unmapped'));
});
test('insights mention source reversals without declaring legal effect', () => {
  const message = insights(audit(), index()).find(item => item.key === 'reversals')?.text;
  assert.ok(message);
  assert.match(message, /not proof/);
});
test('insights report unresolved evidence continuity and extraction', () => {
  const source = audit();
  source.scopes[0].uncertainty_reasons = ['Unparsed source'];
  assert.ok(insights(source, index()).some(item => item.key === 'conflicts'));
});
test('empty human mapping is explicitly not interpreted', () => {
  const source = audit();
  source.scopes = [];
  source.scope_count = 0;
  assert.ok(insights(source, index()).some(item => item.key === 'none'));
});
test('input arrays are not changed by insight computation', () => {
  const source = audit();
  const before = JSON.stringify(source);
  insights(source, index());
  assert.equal(JSON.stringify(source), before);
});
