/** Browser journal protocol should match Python's offline review journal. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import { packet, clone } from '../review/fixtures.mjs';
import { validateReviewPacket } from '../../frontend/src/independent-review/validate.ts';
import { sha256 } from '../../frontend/src/independent-review/json.ts';
import {
  JournalError, newJournal, appendJournalEvent, restoreJournal,
  journalGenesis, mergeJournalForks, completedJournalSubmission, journalSummary,
} from '../../frontend/src/review-journal/journal.ts';

async function setup(count = 4, single = false) {
  const p = validateReviewPacket(await packet({count, single}));
  const ctx = {packet:p, packetSha256:'f'.repeat(64)};
  return {ctx, journal:await newJournal(ctx,'Reviewer_001')};
}

function decision(kind = 'deadline') {
  return {relation:'material_change',change_kind:kind,
    inspection:'both_pages_checked',note:'Human inspected both source pages'};
}

test('starts with a blinded, unattested, source-bound genesis', async () => {
  const {ctx,journal} = await setup();
  assert.equal(journal.genesis_sha256, await journalGenesis(ctx,'Reviewer_001'));
  assert.equal(journal.head_sha256,journal.genesis_sha256);
  assert.equal(journal.authority_verified,false);
  assert.equal(journal.reviewer_identity_authenticated,false);
  assert.equal(journal.journal_chain_is_a_signature,false);
  const state = await restoreJournal(journal,ctx);
  assert.equal(state.submission.decisions.length,4);
  assert.equal(state.submission.independence_attested,false);
});

test('immutable decision history can be replayed from source packet', async () => {
  const {ctx,journal} = await setup();
  const caseId = ctx.packet.cases[0].case_id;
  const updated = await appendJournalEvent(journal,ctx,'decide',caseId,decision());
  const state = await restoreJournal(updated,ctx);
  assert.equal(state.submission.decisions[0].relation,'material_change');
  assert.equal(state.submission.decisions[0].inspection,'both_pages_checked');
  assert.equal(state.submission.independence_attested,false);
  assert.equal(journal.events.length,0);
  assert.notEqual(journal.head_sha256,updated.head_sha256);
});

test('journal head is stable after complete JSON roundtrip', async () => {
  const {ctx,journal} = await setup();
  const changed = await appendJournalEvent(journal,ctx,'decide',ctx.packet.cases[0].case_id,
    decision());
  const revived = JSON.parse(JSON.stringify(changed));
  assert.deepEqual((await restoreJournal(revived,ctx)).journal,changed);
});

test('clear resets an old case but preserves append-only history', async () => {
  const {ctx,journal} = await setup();
  const id = ctx.packet.cases[0].case_id;
  let edited = await appendJournalEvent(journal,ctx,'decide',id,decision());
  edited = await appendJournalEvent(edited,ctx,'clear',id);
  assert.equal((await restoreJournal(edited,ctx)).submission.decisions[0].relation,'unanswered');
  assert.equal(edited.events.length,2);
});

test('reviewer note is trimmed and retains no AI answer', async () => {
  const {ctx,journal} = await setup();
  const id = ctx.packet.cases[0].case_id;
  const edited = await appendJournalEvent(journal,ctx,'note',id,
    {note:'  Checked source PDFs  '});
  assert.equal((await restoreJournal(edited,ctx)).submission.decisions[0].note,
    'Checked source PDFs');
  assert.equal((await journalSummary(edited,ctx)).answered_cases,0);
});

test('cannot attest to a partially filled review', async () => {
  const {ctx,journal} = await setup();
  await assert.rejects(() => appendJournalEvent(journal,ctx,'attest'),
    /review|unanswered|complete|attest/i);
});

test('complete human review requires a final explicit attestation', async () => {
  const {ctx,journal} = await setup(4);
  let current = journal;
  for (const row of ctx.packet.cases) {
    current = await appendJournalEvent(current,ctx,'decide',row.case_id,decision());
  }
  await assert.rejects(() => completedJournalSubmission(current,ctx),/attestation/);
  const signed = await appendJournalEvent(current,ctx,'attest');
  const submission = await completedJournalSubmission(signed,ctx);
  assert.equal(submission.decisions.length,ctx.packet.cases.length);
  assert.equal(submission.independence_attested,true);
  assert.equal((await journalSummary(signed,ctx)).independence_attested,true);
});

test('editing after attestation revokes previous assertion', async () => {
  const {ctx,journal} = await setup();
  let current = journal;
  for (const row of ctx.packet.cases) {
    current = await appendJournalEvent(current,ctx,'decide',row.case_id,decision());
  }
  current = await appendJournalEvent(current,ctx,'attest');
  current = await appendJournalEvent(current,ctx,'note',ctx.packet.cases[0].case_id,
    {note:'Rechecked PDF'});
  assert.equal((await restoreJournal(current,ctx)).submission.independence_attested,false);
  await assert.rejects(() => completedJournalSubmission(current,ctx),/attestation/);
});

test('concurrent stale head cannot append a silent overwrite', async () => {
  const {ctx,journal} = await setup();
  const next = await appendJournalEvent(journal,ctx,'decide',
    ctx.packet.cases[0].case_id,decision());
  await assert.rejects(() => appendJournalEvent(next,ctx,'clear',
    ctx.packet.cases[0].case_id,{},journal.head_sha256),/changed/);
});

test('disjoint offline edits merge without inheriting attestations', async () => {
  const {ctx,journal} = await setup();
  const a = await appendJournalEvent(journal,ctx,'decide',ctx.packet.cases[0].case_id,decision());
  const b = await appendJournalEvent(journal,ctx,'decide',ctx.packet.cases[1].case_id,decision());
  const merged = await mergeJournalForks(journal,a,b,ctx);
  assert.equal(merged.events.length,2);
  assert.equal((await journalSummary(merged,ctx)).answered_cases,2);
  assert.equal((await journalSummary(merged,ctx)).independence_attested,false);
});

test('colliding offline edits are blocked', async () => {
  const {ctx,journal} = await setup();
  const id = ctx.packet.cases[0].case_id;
  const first = await appendJournalEvent(journal,ctx,'decide',id,decision());
  const second = await appendJournalEvent(journal,ctx,'clear',id);
  await assert.rejects(() => mergeJournalForks(journal,first,second,ctx),/one case/);
});

test('single-sided source evidence cannot support a paired material change', async () => {
  const {ctx,journal} = await setup(4,true);
  const id = ctx.packet.cases.at(-1).case_id;
  await assert.rejects(() => appendJournalEvent(journal,ctx,'decide',id,decision()),
    /single|source|case|change/i);
});

test('bad action/field/role is rejected without mutating a journal', async () => {
  const {ctx,journal} = await setup();
  const id = ctx.packet.cases[0].case_id;
  await assert.rejects(() => appendJournalEvent(journal,ctx,'decide',id,{
    relation:'material_change',change_kind:'unknown',inspection:'both_pages_checked',note:''
  }),/change|category|review/i);
  await assert.rejects(() => appendJournalEvent(journal,ctx,'clear',id,{extra:42}),
    /fields/);
  assert.equal(journal.events.length,0);
});

const tamper = [
  ['schema_version',true],['kind','other'],['packet_sha256','0'.repeat(64)],
  ['authority_verified',true],['reviewer_identity_authenticated',true],
  ['journal_chain_is_a_signature',true],['human_review_only',false],
  ['genesis_sha256','0'.repeat(64)],['head_sha256','0'.repeat(64)],
  ['source_fingerprints',{original:'0'.repeat(64),revised:'0'.repeat(64)}],
];
for (const [field,value] of tamper) {
  test(`tampered journal header ${field} rejected`,async () => {
    const {ctx,journal} = await setup();
    const altered = {...clone(journal),[field]:value};
    await assert.rejects(() => restoreJournal(altered,ctx),Error);
  });
}

const eventTamper = [
  ['sequence',3],['sequence',true],['previous_sha256','0'.repeat(64)],
  ['event_sha256','0'.repeat(64)],['action','confirm_official'],
  ['case_id','case-'+ '0'.repeat(24)],['payload',{note:'Changed'}],
];
for (const [field,value] of eventTamper) {
  test(`tampered event ${field}:${typeof value} rejected`,async () => {
    const {ctx,journal} = await setup();
    const changed = await appendJournalEvent(journal,ctx,'decide',
      ctx.packet.cases[0].case_id,decision());
    const modified = clone(changed);
    modified.events[0][field] = value;
    await assert.rejects(() => restoreJournal(modified,ctx),Error);
  });
}

test('corrupted hash chain does not pass by rewriting only the head', async () => {
  const {ctx,journal} = await setup();
  let changed = await appendJournalEvent(journal,ctx,'decide',
    ctx.packet.cases[0].case_id,decision());
  changed = clone(changed);
  changed.events[0].payload.note = 'Unverified injected claim';
  changed.head_sha256 = '0'.repeat(64);
  await assert.rejects(() => restoreJournal(changed,ctx),/digest|head/);
});

test('private journal metrics contain no quoted source text or reviewer notes', async () => {
  const {ctx,journal} = await setup();
  const changed = await appendJournalEvent(journal,ctx,'decide',
    ctx.packet.cases[0].case_id,decision());
  const summary = JSON.stringify(await journalSummary(changed,ctx));
  assert.equal(summary.includes('Case 0 registration'),false);
  assert.equal(summary.includes('Human inspected'),false);
});

test('Python-originated journal hashes verify in the browser',async () => {
  const data = JSON.parse(await readFile('devtools/journal/python-journal.json','utf8'));
  const p = JSON.parse(await readFile('devtools/review/synthetic-packet.json','utf8'));
  const ctx = {packet:validateReviewPacket(p), packetSha256:data.packet_sha256};
  const state = await restoreJournal(data,ctx);
  assert.equal(state.journal.events.length,2);
  assert.equal(state.submission.decisions.length,5);
});
