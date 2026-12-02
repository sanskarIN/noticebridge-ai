const test = require('node:test');
const assert = require('node:assert/strict');
const { webcrypto, createHash } = require('node:crypto');
const { mkdtempSync, readFileSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const { join, resolve } = require('node:path');
const { execFileSync } = require('node:child_process');
const C = require('./core.js');

const fixture = mkdtempSync(join(tmpdir(), 'noticebridge-relocation-'));
const root = resolve(__dirname, '../..');
execFileSync(process.env.PYTHON || 'python', [join(__dirname, 'test_fixture.py'), fixture], {
  cwd: root, env: { ...process.env, PYTHONPATH: join(root, 'backend') },
});
const files = Object.fromEntries(['left', 'right', 'plan', 'selection'].map(name =>
  [name, readFileSync(join(fixture, name + '.json'))]));
rmSync(fixture, { recursive: true, force: true });
const A = 'a'.repeat(64), B = 'b'.repeat(64), Cid = 'c'.repeat(64);
const at = (document_id, page, ordinal) => ({ document_id, page, ordinal });
const key = C.key;
const source = ordinal => key(at(A, 1, ordinal));
const encode = value => Buffer.from(JSON.stringify(value, null, 2) + '\n');
const decode = bytes => JSON.parse(Buffer.from(bytes).toString('utf8'));
const fingerprint = raw => createHash('sha256').update(raw).digest('hex');
const load = (plan = files.plan, left = files.left, right = files.right) => C.loadReview(plan, left, right, webcrypto);
const mutate = (file, fn) => { const data = decode(file); fn(data); return encode(data); };

test('Python-generated candidates independently match browser coordinates and totals', async () => {
  const result = await load();
  assert.deepEqual(result.counts, { same_coordinate: 1, unique_literal: 3, ambiguous: 2, not_found: 1, unmapped: 1 });
  assert.equal(result.rows.size, 8);
  assert.equal(result.collisionRows, 2);
  assert.equal(result.truncated, 1);
  assert.equal(result.planSha, fingerprint(files.plan));
  assert.equal(result.rows.get(source(40)).candidate_count, 41);
  assert.equal(result.rows.get(source(40)).candidates.length, 24);
  assert.equal(result.rows.get(source(40)).candidates.at(-1).ordinal, 40);
  assert.equal(result.rows.get(source(2)).same_coordinate_present, true);
  assert.equal(result.rows.get(source(2)).state, 'ambiguous');
  assert.equal(result.rows.get(source(3)).text, 'Moved 𐀀');
});

test('Python selection restores and round-trips to exactly the same bytes', async () => {
  const review = await load();
  const choices = C.decodeSelection(review, files.selection);
  assert.equal(choices.size, 3);
  assert.deepEqual(choices.get(source(1)), at(Cid, 1, 1));
  assert.deepEqual(choices.get(source(3)), at(Cid, 2, 1));
  assert.equal(choices.get(key(at(B, 1, 1))), null);
  assert.equal(Buffer.from(C.encodeSelection(review, choices)).compare(files.selection), 0);
});

test('queue and clear are explicit and never mutate prior decision map', async () => {
  const review = await load();
  const blank = new Map();
  const selected = C.setDecision(review, blank, source(2), at(Cid, 1, 3));
  assert.equal(blank.size, 0);
  assert.equal(selected.size, 1);
  assert.equal(C.setDecision(review, selected, source(2), undefined).size, 0);
  assert.equal(C.setDecision(review, selected, source(2), null).get(source(2)), null);
});

test('two distinct old coordinates cannot queue same unique target', async () => {
  const review = await load();
  const selected = C.setDecision(review, new Map(), source(5), at(Cid, 1, 4));
  assert.throws(() => C.setDecision(review, selected, source(6), at(Cid, 1, 4)));
  assert.equal(selected.size, 1);
});

test('filters use local source text and exact decisions', async () => {
  const review = await load();
  const choices = C.decodeSelection(review, files.selection);
  assert.equal(C.filteredRows(review, choices, { status: 'queued' }).length, 2);
  assert.equal(C.filteredRows(review, choices, { status: 'skipped' }).length, 1);
  assert.equal(C.filteredRows(review, choices, { status: 'pending' }).length, 5);
  assert.equal(C.filteredRows(review, choices, { state: 'ambiguous' }).length, 2);
  assert.equal(C.filteredRows(review, choices, { query: 'MOVED' }).length, 1);
  assert.equal(C.filteredRows(review, choices, { query: 'unmapped', status: 'queued' }).length, 0);
  assert.throws(() => C.filteredRows(review, choices, { state: 'invalid' }));
});

const mutations = {
  'authority claim': p => p.authority_verified = true,
  'accuracy claim': p => p.answer_accuracy_verified = true,
  'approval claim': p => p.previous_approval_transferred = true,
  'wrong version': p => p.version = true,
  'packet hash absent': p => p.packet_sha256 = null,
  'label hash malformed': p => p.labels_sha256 = 'invalid',
  'left hash changed': p => p.left_snapshot_sha256 = '0'.repeat(64),
  'right hash changed': p => p.right_snapshot_sha256 = '0'.repeat(64),
  'mapping repeated': p => p.pairs.push(p.pairs[0]),
  'unknown target': p => p.pairs[0].right = '0'.repeat(64),
  'count altered': p => p.counts.same_coordinate++,
  'count boolean': p => p.counts.unmapped = true,
  'total refs altered': p => p.reference_count++,
  'distinct count altered': p => p.distinct_references++,
  'collision count altered': p => p.collision_rows++,
  'truncation count altered': p => p.truncated_rows++,
  'row ordering': p => p.rows.reverse(),
  'duplicate row': p => p.rows.push(p.rows[0]),
  'changed text hash': p => p.rows[0].text_sha256 = '0'.repeat(64),
  'unknown old coordinate': p => p.rows[0].source.ordinal = 999,
  'changed reference count': p => p.rows[0].reference_counts.citation++,
  'negative refs': p => p.rows[0].reference_counts.annotation = -1,
  'no refs': p => p.rows[0].reference_counts = { annotation: 0, citation: 0, label: 0 },
  'false unlimited claim': p => p.rows[0].target_coverage_unlimited = true,
  'wrong candidate state': p => p.rows[0].state = 'unique_literal',
  'wrong candidate count': p => p.rows[0].candidate_count++,
  'wrong coordinate': p => p.rows[0].candidates[0].ordinal = 2,
  'candidate ordering': p => p.rows[1].candidates.reverse(),
  'candidate omitted': p => p.rows[1].candidates.pop(),
  'same coordinate flag': p => p.rows[0].same_coordinate_present = false,
  'collision flag': p => p.rows[0].unique_target_collision = true,
  'truncated flag': p => p.rows[0].candidates_truncated = true,
  'fresh review false': p => p.rows[0].fresh_review_required = false,
  'untrusted extra': p => p.extra = 'private',
};
for (const [name, change] of Object.entries(mutations)) test(`reject report mutation: ${name}`, async () => {
  await assert.rejects(load(mutate(files.plan, change)));
});

const snapshots = {
  'wrong version': s => s.version = true,
  'duplicate source': s => s.sources.push(s.sources[0]),
  'false authority': s => s.authority_verified = true,
  'wrong page metadata': s => s.sources[0].sources[0].page_count = 0,
  'unbounded page': s => s.sources[0].sources[0].processed_pages = 81,
  'missing page false': s => s.sources[0].sources[0].missing_pages = [1],
  'invalid fragment order': s => s.sources[0].sources[0].passages.reverse(),
  'duplicate fragment': s => s.sources[0].sources[0].passages.push(s.sources[0].sources[0].passages[0]),
  'empty text': s => s.sources[0].sources[0].passages[0].text = '',
  'oversized text': s => s.sources[0].sources[0].passages[0].text = '𐀀'.repeat(451),
  'isolated surrogate': s => s.sources[0].sources[0].passages[0].text = '\ud800',
  'bad geometry': s => s.sources[0].sources[0].passages[0].position = { x0: 3, x1: 2, y: 0, height: 1 },
};
for (const [name, change] of Object.entries(snapshots)) test(`reject snapshot mutation even if hash repinned: ${name}`, async () => {
  const raw = mutate(files.left, change);
  const plan = mutate(files.plan, p => p.left_snapshot_sha256 = fingerprint(raw));
  await assert.rejects(load(plan, raw));
});

const selections = {
  'wrong plan hash': s => s.plan_sha256 = '0'.repeat(64),
  'authority true': s => s.authority_verified = true,
  'reverse order': s => s.decisions.reverse(),
  'duplicate source': s => s.decisions.push(s.decisions[0]),
  'noncandidate target': s => s.decisions[0].target.ordinal = 3,
  'skip with target': s => s.decisions[0].action = 'skip',
  'queue missing target': s => s.decisions[0].target = null,
  'unknown action': s => s.decisions[0].action = 'approve',
  'new unknown old coordinate': s => s.decisions[0].source.ordinal = 99,
  'extra private note': s => s.decisions[0].note = 'hidden',
};
for (const [name, change] of Object.entries(selections)) test(`reject selection mutation: ${name}`, async () => {
  const review = await load();
  assert.throws(() => C.decodeSelection(review, mutate(files.selection, change)));
});

for (const raw of ['{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '[1,]', '{"x":1e999}',
  '{"x":"\\ud800"}', '['.repeat(65) + '0' + ']'.repeat(65), '01', 'true false']) {
  test(`strict JSON rejects ${raw.slice(0, 20)}`, () => assert.throws(() => C.strictJson(Buffer.from(raw), 4096)));
}

test('strict JSON accepts escaped strings and valid Unicode', () => {
  assert.deepEqual(C.strictJson(Buffer.from('{"text":"𐀀 \\"quoted\\""}'), 4096), { text: '𐀀 "quoted"' });
});

test('local PDF byte checks reject changed content and fake headers', async () => {
  const pdf = Buffer.from('%PDF-1.7\nFictional test bytes');
  const digest = fingerprint(pdf);
  assert.equal(await C.verifyPdf(pdf, digest, webcrypto), digest);
  await assert.rejects(C.verifyPdf(Buffer.concat([pdf, Buffer.from('changed')]), digest, webcrypto));
  const fake = Buffer.from('not a pdf');
  await assert.rejects(C.verifyPdf(fake, fingerprint(fake), webcrypto));
  await assert.rejects(C.verifyPdf(pdf, digest, {}));
});
