/** Cross-language blinded-round plan validation and evidence preservation. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {loadReviewPacket} from '../../frontend/src/independent-review/crypto.ts';
import {validateReviewPacket} from '../../frontend/src/independent-review/validate.ts';
import {
  RoundPlanError, validateRoundPlan, inspectRoundFile,
  loadRoundFile, roundProgress,
} from '../../frontend/src/review-rounds/plan.ts';

async function fixture(name) {
  return await readFile(new URL(`./${name}`, import.meta.url));
}
function clone(value) {return structuredClone(value);}
async function setup() {
  const rootBytes = await fixture('root.json');
  const root = await loadReviewPacket(new File([rootBytes],'root.json',{type:'application/json'}));
  const plan = JSON.parse(await fixture('plan.json'));
  const files = await Promise.all(['round-0001.json','round-0002.json','round-0003.json']
    .map(async name => loadRoundFile(new File([await fixture(name)],name))));
  return {root,plan,files};
}

test('Python-produced routing and round files are recognized without reserialization',async () => {
  const {root,plan,files} = await setup();
  const checked = validateRoundPlan(plan,root);
  assert.equal(checked.rounds.length,3);
  assert.equal(checked.original_case_count,root.packet.cases.length);
  assert.equal(checked.machine_predictions_used_for_assignment,false);
  files.forEach(file=>assert.ok(inspectRoundFile(file,root,checked)));
});

test('all source cases are covered exactly once',async () => {
  const {root,plan,files} = await setup();
  const progress = roundProgress(validateRoundPlan(plan,root),root,files);
  assert.equal(progress.all_assigned_cases_covered_once,true);
  assert.equal(progress.all_canonical_packet_hashes_verified,true);
  assert.equal(progress.loaded_case_count,root.packet.cases.length);
  assert.equal(progress.source_authority_verified,false);
  assert.equal(progress.release_approved,false);
  assert.equal(progress.exact_python_routing_replay_completed,false);
  assert.equal(progress.reviewer_workloads.length,3);
});

test('loaded one round leaves other round IDs uncovered',async () => {
  const {root,plan,files} = await setup();
  const progress = roundProgress(validateRoundPlan(plan,root),root,[files[0]]);
  assert.equal(progress.missing_round_ids.length,2);
  assert.equal(progress.all_assigned_cases_covered_once,false);
  assert.equal(progress.loaded_case_count,2);
});

test('one source packet cannot be imported twice and counted twice',async () => {
  const {root,plan,files} = await setup();
  const progress = roundProgress(validateRoundPlan(plan,root),root,[files[0],files[0],files[1],files[2]]);
  assert.equal(progress.all_assigned_cases_covered_once,false);
  assert.equal(progress.all_canonical_packet_hashes_verified,false);
});

test('plan digest is bound to the original blinded packet',async () => {
  const {root,plan} = await setup();
  const wrong = {...root,packetSha256:'0'.repeat(64)};
  assert.throws(()=>validateRoundPlan(plan,wrong), /different root packet/);
});

test('plan refuses swapped PDF role fingerprint',async () => {
  const {root,plan} = await setup();
  plan.source_fingerprints.original=plan.source_fingerprints.revised;
  assert.throws(()=>validateRoundPlan(plan,root), /different source PDF/);
});

test('plan rejects undocumented machine verdict field',async () => {
  const {root,plan} = await setup();
  plan.machine_verdict='confirmed_change';
  assert.throws(()=>validateRoundPlan(plan,root),/unexpected or missing/);
});

test('plan rejects attempted issuer authentication',async () => {
  const {root,plan} = await setup();
  plan.source_authority_verified=true;
  assert.throws(()=>validateRoundPlan(plan,root),/unverified/);
});

test('plan cannot self-approve release',async () => {
  const {root,plan} = await setup();
  plan.release_approved=true;
  assert.throws(()=>validateRoundPlan(plan,root),/unverified/);
});

test('cannot pretend reviewer identity is authenticated',async () => {
  const {root,plan} = await setup();
  plan.reviewer_identity_authenticated=true;
  assert.throws(()=>validateRoundPlan(plan,root),/unverified/);
});

test('cannot claim assignment was based on machine predictions',async () => {
  const {root,plan} = await setup();
  plan.machine_predictions_used_for_assignment=true;
  assert.throws(()=>validateRoundPlan(plan,root),/unverified/);
});

test('reviewer case-insensitive collisions are invalid',async () => {
  const {root,plan} = await setup();
  plan.reviewer_pseudonyms=['Reviewer_A','reviewer_a','Reviewer_C'];
  assert.throws(()=>validateRoundPlan(plan,root),/distinct/);
});

test('workload counters cannot be fabricated',async () => {
  const {root,plan} = await setup();
  plan.workload_case_counts.Reviewer_A += 1;
  assert.throws(()=>validateRoundPlan(plan,root),/workload/);
});

test('OCR workload ledger is verified',async () => {
  const {root,plan} = await setup();
  plan.workload_ocr_counts.Reviewer_A = 999;
  assert.throws(()=>validateRoundPlan(plan,root),/workload/);
});

test('source case may not be assigned to multiple rounds',async () => {
  const {root,plan} = await setup();
  plan.rounds[1].case_ids[0]=plan.rounds[0].case_ids[0];
  assert.throws(()=>validateRoundPlan(plan,root),/more than once/);
});

test('any missing case prevents full assignment',async () => {
  const {root,plan} = await setup();
  plan.rounds.pop();
  assert.throws(()=>validateRoundPlan(plan,root),/omitted/);
});

test('round may not declare duplicate reviewers',async () => {
  const {root,plan} = await setup();
  plan.rounds[0].assigned_reviewer_pseudonyms=['Reviewer_A','Reviewer_A'];
  assert.throws(()=>validateRoundPlan(plan,root),/distinct/);
});

test('round may not assert reviewer independence',async () => {
  const {root,plan} = await setup();
  plan.rounds[0].reviewer_independence_verified=true;
  assert.throws(()=>validateRoundPlan(plan,root),/identity/);
});

test('round source hash is checked against root',async () => {
  const {root,plan} = await setup();
  plan.rounds[0].packet_source_fingerprints.revised='a'.repeat(64);
  assert.throws(()=>validateRoundPlan(plan,root),/different source PDF/);
});

test('round must have a canonical SHA-256 digest',async () => {
  const {root,plan} = await setup();
  plan.rounds[0].derived_packet_sha256='not-a-real-hash';
  assert.throws(()=>validateRoundPlan(plan,root),/digest/);
});

test('round includes no extra unknown source cases',async () => {
  const {root,plan} = await setup();
  plan.rounds[0].case_ids[0]='case-'+'f'.repeat(24);
  assert.throws(()=>validateRoundPlan(plan,root),/unknown source cases/);
});

test('round case count cannot be forged',async () => {
  const {root,plan} = await setup();
  plan.rounds[0].case_count=99;
  assert.throws(()=>validateRoundPlan(plan,root),/counters/);
});

test('reordered round identities rejected',async () => {
  const {root,plan} = await setup();
  plan.rounds[0].round_id='round-0002';
  assert.throws(()=>validateRoundPlan(plan,root),/round ID/);
});

test('derived source quotes must equal root case quotes',async () => {
  const {root,plan,files} = await setup();
  const round = clone(files[0]);
  round.packet.cases[0].source_references[0].quote='not the original quote';
  assert.throws(()=>inspectRoundFile(round,root,validateRoundPlan(plan,root)),/fingerprint|quotation/);
});

test('round source metadata cannot be swapped',async () => {
  const {root,plan,files} = await setup();
  const round = clone(files[0]);
  round.packet.source_roles.original.page_count=999;
  assert.throws(()=>inspectRoundFile(round,root,validateRoundPlan(plan,root)),/source|Invalid/);
});

test('unknown packet hash is not in assignment index',async () => {
  const {root,plan,files} = await setup();
  const round = clone(files[0]);
  round.packetSha256='a'.repeat(64);
  assert.throws(()=>inspectRoundFile(round,root,validateRoundPlan(plan,root)),/absent/);
});

test('source role counts cannot be altered by imported packet',async () => {
  const {root,plan,files} = await setup();
  const round = clone(files[0]);
  round.packet.source_roles.revised.filename='different.pdf';
  assert.throws(()=>inspectRoundFile(round,root,validateRoundPlan(plan,root)),/source|Invalid/);
});

test('tampered round counts are rejected before file import',async () => {
  const {root,plan,files} = await setup();
  const round = clone(files[0]);
  round.packet.cases.pop();
  assert.throws(()=>inspectRoundFile(round,root,validateRoundPlan(plan,root)),/changed case/);
});

test('empty list reports all rounds as missing',async () => {
  const {root,plan} = await setup();
  const progress = roundProgress(validateRoundPlan(plan,root),root,[]);
  assert.equal(progress.loaded_count,0);
  assert.equal(progress.missing_round_ids.length,3);
  assert.equal(progress.all_assigned_cases_covered_once,false);
});

test('loads imported canonical round file without exposing coordinator keys',async () => {
  const {files} = await setup();
  assert.ok(files[0].packetSha256.match(/^[a-f0-9]{64}$/));
  assert.equal(files[0].packet.cases.some(c=>'machine_status' in c),false);
});

test('all 3 required browser files match source boundaries',async () => {
  const {root,plan,files} = await setup();
  assert.doesNotThrow(()=>validateRoundPlan(plan,root));
  assert.deepEqual(files.flatMap(file=>file.packet.cases.map(c=>c.case_id)).sort(),
    root.packet.cases.map(c=>c.case_id).sort());
});

for (const [key,invalid] of [
  ['reviewer_count',0],['reviews_required_per_case',1],
  ['max_cases_per_round',0], ['original_case_count',false],
  ['seed','bad path'],['schema_version',true],['limitations',[]],
]) {
  test(`malformed plan ${key} cannot be accepted`,async () => {
    const {root,plan} = await setup();
    plan[key]=invalid;
    assert.throws(()=>validateRoundPlan(plan,root),RoundPlanError);
  });
}
