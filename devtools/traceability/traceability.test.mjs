/** Source-bound and privacy-preserving coordinator traceability compatibility. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import {
  validateTraceability, summarizeTraceability, compareTraceability,
  importTraceability, TraceabilityError,
} from '../../frontend/src/traceability/index.ts';

async function fixture(name) {
  return JSON.parse(await readFile(new URL(`./${name}.json`, import.meta.url), 'utf8'));
}
function broken(value, edit) {
  const next = structuredClone(value);
  edit(next);
  return next;
}
const invalid = async (name, edit, expression = /./) => {
  const data = await fixture(name);
  assert.throws(() => validateTraceability(broken(data, edit)), expression);
};

for (const name of ['empty', 'partial', 'complete', 'human-only']) {
  test(`Python-produced ${name} audit meets the exact browser contract`, async () => {
    const value = validateTraceability(await fixture(name));
    const summary = summarizeTraceability(value);
    assert.equal(summary.case_count, 5);
    assert.equal(summary.round_count, 3);
    assert.equal(summary.source_authority_verified, false);
    assert.equal(summary.human_identity_authenticated, false);
    assert.equal(summary.real_world_accuracy_proven, false);
    assert.equal(summary.release_approved, false);
    assert.equal(summary.browser_structural_check_only, true);
    assert.equal(summary.coordinator_machine_labels_included, name !== 'human-only');
    assert.equal(summary.complete_pairs, name === 'complete' || name === 'human-only' ? 3 :
      name === 'partial' ? 1 : 0);
  });
}

test('the independent review progresses without declaring an authorized result', async () => {
  const a = await fixture('empty'), b = await fixture('partial'), c = await fixture('complete');
  const first = compareTraceability(a, b);
  assert.equal(first.identical, false);
  assert.equal(first.advanced_case_ids.length, 2);
  assert.equal(first.regressed_case_ids.length, 0);
  const second = compareTraceability(b, c);
  assert.equal(second.advanced_case_ids.length, 3);
  assert.equal(second.release_approved, false);
  assert.deepEqual(compareTraceability(a,a).changed_case_ids, []);
  assert.equal(compareTraceability(c,b).regressed_case_ids.length,3);
});

test('different coordinator visibility prevents snapshot comparison', async () => {
  const a = await fixture('complete'), b = await fixture('human-only');
  assert.throws(() => compareTraceability(a,b), /different source PDFs/);
});

test('PDF source fingerprints cannot be swapped between snapshots', async () => {
  const a = await fixture('partial'), b = await fixture('complete');
  b.source_fingerprints.original = 'e'.repeat(64);
  assert.throws(()=>compareTraceability(a,b),/different source PDFs/);
});

for (const [name,edit,match] of [
  ['wrong kind', v => {v.kind='noticebridge-fake-trace';},/protocol/],
  ['incorrect schema', v => {v.schema_version=2;},/protocol/],
  ['additional top-level field', v=>{v.authoritative=true;},/fields/],
  ['missing top-level field', v=>{delete v.rounds;},/fields/],
  ['wrong root hash', v=>{v.root_packet_sha256='x'.repeat(64);},/source/],
  ['wrong plan hash', v=>{v.review_plan_sha256='bad';},/source/],
  ['wrong original PDF hash', v=>{v.source_fingerprints.original='invalid';},/hash/],
  ['wrong revised PDF hash', v=>{v.source_fingerprints.revised='invalid';},/hash/],
  ['missing PDF fingerprint', v=>{delete v.source_fingerprints.revised;},/fields/],
  ['unverified authority claim', v=>{v.source_authority_verified=true;},/authority/],
  ['authenticated reviewer claim', v=>{v.human_identity_authenticated=true;},/authority/],
  ['unsupported accuracy claim', v=>{v.real_world_accuracy_proven=true;},/authority/],
  ['automatic approval claim', v=>{v.release_approved=true;},/authority/],
  ['machine visibility without key', v=>{v.coordinator_key_sha256=null;},/disclosure/],
  ['unexpected case count', v=>{v.source_case_count=4;},/source cases/],
  ['unexpected round count', v=>{v.round_count=4;},/rounds/],
  ['unexpected pair count', v=>{v.completed_review_pair_count=4;},/completed human pair/],
  ['unexpected adjudication count', v=>{v.completed_adjudication_count=4;},/adjudication/],
  ['duplicated case', v=>{v.cases[1].case_id=v.cases[0].case_id;},/Duplicate/],
  ['unknown case', v=>{v.cases[1].case_id='unsupported';},/source case/],
  ['unknown round', v=>{v.cases[0].round_id='round-9999';},/unknown round|Round case count/],
  ['extra case field', v=>{v.cases[0].extra='fake';},/fields/],
  ['bad human resolution', v=>{v.cases[0].human_resolution='confirmed_by_bot';},/resolution/],
  ['invalid evidence source role', v=>{v.cases[0].source_references[0].role='any';},/role/],
  ['invalid quote hash', v=>{v.cases[0].source_references[0].quote_sha256='garbage';},/fingerprint/],
  ['invalid quote coordinates', v=>{v.cases[0].source_references[0].bbox=[1,2,0,4];},/coordinates/],
  ['NaN evidence bbox', v=>{v.cases[0].source_references[0].bbox[0]=NaN;},/coordinates/],
  ['missing OCR warning', v=>{let item=v.cases.find(x=>x.source_references.some(r=>r.extraction==='ocr'));
    if(!item){item=v.cases[0]; item.source_references[0].extraction='ocr';}
    item.review_priority_signals=item.review_priority_signals.filter(x=>x!=='ocr_transcription_must_be_checked');
  },/OCR evidence|risk signals/],
  ['duplicated risk signal', v=>{v.cases[0].review_priority_signals.push(
    v.cases[0].review_priority_signals[0]);},/priority signal/],
  ['invalid risk signal', v=>{v.cases[0].review_priority_signals.push('not-a-risk');},/signal/],
  ['changed human count', v=>{v.human_resolution_counts.unreviewed=42;},/counter/],
  ['changed manual risk count', v=>{v.review_priority_counts.awaiting_two_human_reviews=42;},/counter/],
  ['unknown machine-status value type', v=>{v.cases[0].machine_status=42;},/Machine label/],
  ['disguised public coordinator item', v=>{v.private_coordinator_only=false;},/disclosure/],
  ['invalid round fingerprint', v=>{v.rounds[0].source_packet_sha256='x';},/fingerprint/],
  ['missing round case', v=>{v.rounds[0].case_count+=1;},/Round case count/],
  ['falsified round reviewed', v=>{v.rounds[0].human_pair_recorded=true;},/completion/],
  ['falsified round adjudicated', v=>{v.rounds[0].adjudication_recorded=true;},/adjudicate/],
  ['falsified round manual count', v=>{v.rounds[0].needs_manual_review_count+=1;},/counter/],
  ['incorrect source limitations', v=>{v.limitations=[];},/limitations/],
  ['unsafe schema version boolean', v=>{v.schema_version=true;},/protocol/],
  ['unsafe counter boolean', v=>{v.source_case_count=true;},/source case/],
  ['unsafe negative count', v=>{v.source_case_count=-1;},/source case/],
  ['unbounded source count', v=>{v.source_case_count=999999;},/source case/],
  ['nonfinite source count', v=>{v.source_case_count=Infinity;},/source case/],
  ['mismatched machine-source case ID', v=>{v.cases[0].coordinator_finding_id={};},/finding ID/],
]) {
  test(`reject ${name}`, async () => {
    await invalid('empty', edit, match);
  });
}

for (const [name,edit] of [
  ['human-only restored machine label', v=>{v.cases[0].machine_status='confirmed_change';}],
  ['human-only machine finding ID', v=>{v.cases[0].coordinator_finding_id='f1';}],
  ['human-only machine category', v=>{v.cases[0].machine_category='deadline';}],
  ['human-only incorrect privacy marker', v=>{v.private_coordinator_only=true;}],
]) {
  test(`reject ${name}`, async () => await invalid('human-only',edit));
}

test('unreviewed human finding cannot be assigned a consensus', async () => {
  await invalid('empty',v=>{v.cases[0].human_resolution='recorded_consensus';},/human conclusion/);
});

test('unreviewed finding cannot have adjudicator decision', async () => {
  await invalid('empty',v=>{v.cases[0].independent_adjudication_recorded=true;},/adjudication/);
});

test('reviewed case cannot be on unreviewed round', async () => {
  await invalid('partial',v=>{v.rounds[0].reconciliation_sha256=null;},/completion/);
});

test('snapshot cannot mutate PDF evidence while preserving case IDs', async () => {
  const a=await fixture('partial'),b=await fixture('complete');
  b.cases[0].source_references[0].quote_sha256='e'.repeat(64);
  assert.throws(()=>compareTraceability(a,b),/alter source case identity/);
});

test('coordinator inspector accepts locally loaded canonical fixture', async () => {
  const raw=await readFile(new URL('./complete.json',import.meta.url));
  const value=await importTraceability(new File([raw],'traceability.json'));
  assert.equal(value.sha256.length,64);
  assert.equal(value.value.source_case_count,5);
  assert.equal(value.import_size,raw.length);
  assert.equal(value.value.release_approved,false);
});

test('reject manipulated JSON member duplication at import', async () => {
  const raw=await readFile(new URL('./complete.json',import.meta.url),'utf8');
  const duplicated=raw.replace('"release_approved":false','"release_approved":true,"release_approved":false');
  await assert.rejects(() => importTraceability(new File([duplicated],'invalid.json')), /ambiguous|Invalid|Duplicate/);
});

test('a coordinator-key-bearing record must not omit the engine mapping',async()=>{
  for(const field of ['coordinator_finding_id','machine_status','machine_category',
    'machine_match_method']){
    await invalid('complete',v=>{v.cases[0][field]=null;},/engine/);
  }
});

for(const [label,field,value,message] of [
  ['unknown status','machine_status','announced',/engine/],
  ['unknown category','machine_category','official',/engine/],
  ['unknown method','machine_match_method','trust_me',/engine/],
  ['invalid human source relation','resolved_relation','authenticated',/relation/],
  ['invalid human category','resolved_change_kind','verified',/category/],
  ['wrong risk count','review_priority_signals',[],/risk signals/],
]) {
  test(`reject ${label}`,async()=>await invalid('complete',v=>{
    v.cases[0][field]=value;
    if(field==='review_priority_signals'){
      v.review_priority_counts={};
    }
  },message));
}

test('changing coordinator engine category invalidates otherwise matching snapshots',async()=>{
  const earlier=await fixture('empty'),later=await fixture('partial');
  later.cases[0].machine_category='eligibility';
  // Category is valid in isolation, but changes the frozen engine mapping.
  validateTraceability(later);
  assert.throws(()=>compareTraceability(earlier,later),/alter source case identity/);
});

test('changing coordinator match method invalidates source-matched snapshots',async()=>{
  const earlier=await fixture('empty'),later=await fixture('partial');
  later.cases[0].machine_match_method='explicit_amendment';
  validateTraceability(later);
  assert.throws(()=>compareTraceability(earlier,later),/alter source case identity/);
});

test('an altered model method must acquire its manual AI suggestion risk tag',async()=>{
  await invalid('complete',v=>{
    v.cases[0].machine_match_method='semantic_proposal';
  },/risk signals/);
});

test('a resolved human row cannot omit its source relation',async()=>{
  await invalid('complete',v=>{v.cases[0].resolved_relation=null;},/assessment/);
});

test('a resolved human row cannot omit change category',async()=>{
  await invalid('complete',v=>{v.cases[0].resolved_change_kind=null;},/assessment/);
});
