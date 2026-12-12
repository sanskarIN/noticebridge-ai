/** Cross-language PDF-source correction event protocol and import checks. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {loadReviewPacket} from '../../frontend/src/independent-review/crypto.ts';
import {canonicalReviewData,parseStrictJson} from '../../frontend/src/independent-review/json.ts';
import {
  ISSUE_KINDS, RESOLUTIONS, newCorrectionLedger,restoreCorrectionLedger,
  appendCorrectionLedger,importCorrectionLedger,correctionSummary,
} from '../../frontend/src/source-corrections/ledger.ts';

async function context(){
  const raw=await readFile(new URL('../review/synthetic-packet.json',import.meta.url));
  return await loadReviewPacket(new File([raw],'source-packet.json'));
}
async function fixture(name){
  return JSON.parse(await readFile(new URL(`./${name}.json`,import.meta.url),'utf8'));
}
function clone(value){return structuredClone(value);}
async function fail(name,edit,message=/./){
  const ctx=await context();const data=clone(await fixture(name));
  edit(data);
  await assert.rejects(()=>restoreCorrectionLedger(data,ctx),message);
}

for (const name of ['empty','flagged','noted','closed','reopened']){
  test(`Python-produced ${name} correction history validates in browser`,async()=>{
    const ctx=await context();const record=await fixture(name);
    const state=await restoreCorrectionLedger(record,ctx);
    assert.equal(state.ledger.events.length,record.events.length);
    assert.equal(state.source_authority_verified,false);
    assert.equal(state.source_pdf_modified,false);
    assert.equal(state.machine_findings_modified,false);
    assert.equal(state.release_approved,false);
  });
}

test('browser genesis digest equals independent Python hash',async()=>{
  const ctx=await context();const a=await newCorrectionLedger(ctx),b=await fixture('empty');
  assert.equal(a.genesis_sha256,b.genesis_sha256);
  assert.equal(a.packet_sha256,b.packet_sha256);
  assert.equal(a.head_sha256,b.head_sha256);
  assert.deepEqual(a.source_fingerprints,b.source_fingerprints);
});

test('browser flag event matches Python payload and fingerprint exactly',async()=>{
  const ctx=await context();const a=await newCorrectionLedger(ctx);
  const b=await appendCorrectionLedger(ctx,a,{action:'flag',
    case_id:ctx.packet.cases[0].case_id,reference_index:0,
    issue_kind:'ocr_transcription_uncertain',note:'Inspect this page before deciding'});
  const python=await fixture('flagged');
  assert.deepEqual(b.events,python.events);
  assert.equal(b.head_sha256,python.head_sha256);
  assert.equal((await restoreCorrectionLedger(b,ctx)).open,1);
});

test('browser note, close, reopen hashes match Python exactly',async()=>{
  const ctx=await context();let state=await fixture('flagged');
  state=await appendCorrectionLedger(ctx,state,{action:'note',
    correction_id:'source-issue-000001',note:'The surrounding table heading may matter'});
  assert.deepEqual(state.events,(await fixture('noted')).events);
  state=await appendCorrectionLedger(ctx,state,{action:'close_after_manual_check',
    correction_id:'source-issue-000001',resolution:'requires_new_extraction',
    note:'Page inspected; source needs another extraction',source_manually_inspected:true});
  assert.deepEqual(state.events,(await fixture('closed')).events);
  state=await appendCorrectionLedger(ctx,state,{action:'reopen',
    correction_id:'source-issue-000001',note:'A further unresolved source question was found'});
  assert.deepEqual(state.events,(await fixture('reopened')).events);
});

test('source anomaly summary never exports notes, PDF quotes or machine statuses',async()=>{
  const state=await restoreCorrectionLedger(await fixture('noted'),await context());
  const summary=correctionSummary(state);
  const text=JSON.stringify(summary);
  assert.equal(summary.open_anomalies,1);
  assert.equal(summary.event_count,2);
  assert.equal(summary.issuer_authority_verified,false);
  assert.equal(summary.release_approved,false);
  assert.equal(text.includes('The surrounding table heading'),false);
  assert.equal(text.includes('quote_sha256'),false);
  assert.equal(text.includes('machine_status'),false);
  assert.equal(text.includes('source_references'),false);
});

test('importing Python canonical JSON does not need reserialization',async()=>{
  const ctx=await context();const bytes=await readFile(new URL('./closed.json',import.meta.url));
  const state=await importCorrectionLedger(new File([bytes],'ledger.json'),ctx);
  assert.equal(state.closed,1);
});

test('after close the same issue can be reopened without changing source case',async()=>{
  const ctx=await context();const closed=await fixture('closed');
  const reopened=await appendCorrectionLedger(ctx,closed,{action:'reopen',
    correction_id:'source-issue-000001',note:'Need to recheck visible image'});
  assert.equal((await restoreCorrectionLedger(reopened,ctx)).open,1);
  assert.deepEqual(reopened.events[0].anchor,closed.events[0].anchor);
});

for(const [label,edit,pattern] of [
  ['an unknown kind',v=>{v.kind='malicious';},/protocol/],
  ['a bool schema version',v=>{v.schema_version=true;},/protocol/],
  ['different packet SHA',v=>{v.packet_sha256='f'.repeat(64);},/packet/],
  ['altered original PDF identity',v=>{v.source_fingerprints.original='f'.repeat(64);},/PDF bytes/],
  ['altered revised PDF identity',v=>{v.source_fingerprints.revised='f'.repeat(64);},/PDF bytes/],
  ['an issuer authority claim',v=>{v.source_authority_verified=true;},/authority/],
  ['a PDF mutation claim',v=>{v.source_pdf_modified=true;},/authority/],
  ['a machine finding mutation',v=>{v.machine_findings_modified=true;},/authority/],
  ['an authenticated identity claim',v=>{v.reviewer_identity_authenticated=true;},/authority/],
  ['a release approval claim',v=>{v.release_approved=true;},/authority/],
  ['a manipulated genesis',v=>{v.genesis_sha256='0'.repeat(64);},/genesis/],
  ['a manipulated chain head',v=>{v.head_sha256='0'.repeat(64);},/final head/],
  ['extra top-level source content',v=>{v.extra_source_text='sensitive';},/fields/],
  ['missing event array',v=>{delete v.events;},/fields/],
  ['events of wrong type',v=>{v.events={};},/budget/],
  ['invalid source quote anchor',v=>{v.events[0].anchor.page=99;},/quote source|PDF quote source/],
  ['different case ID',v=>{v.events[0].anchor.case_id='case-'+'0'.repeat(24);},/quote/],
  ['different PDF role',v=>{v.events[0].anchor.role='original'===v.events[0].anchor.role?'revised':'original';},/quote/],
  ['changed source extraction',v=>{v.events[0].anchor.extraction='ocr';},/quote/],
  ['changed source quote hash',v=>{v.events[0].anchor.quote_sha256='f'.repeat(64);},/quote/],
  ['negative source index',v=>{v.events[0].anchor.reference_index=-1;},/index/],
  ['non-integer source index',v=>{v.events[0].anchor.reference_index=0.5;},/index/],
  ['out-of-range source index',v=>{v.events[0].anchor.reference_index=999;},/quoted/],
  ['altered event number',v=>{v.events[0].sequence=2;},/sequence/],
  ['unsafe event bool number',v=>{v.events[0].sequence=true;},/sequence/],
  ['changed predecessor',v=>{v.events[0].previous_sha256='f'.repeat(64);},/predecessor/],
  ['replaced event hash',v=>{v.events[0].event_sha256='f'.repeat(64);},/event hash/],
  ['event action changed without rehash',v=>{v.events[0].action='note';},/hash|fields/],
  ['unrecognized event action',v=>{v.events[0].action='authenticate_issuer';},/unknown action/],
  ['change issue kind to invalid',v=>{v.events[0].data.issue_kind='official';},/category/],
  ['change initial note',v=>{v.events[0].data.note='modified';},/event hash/],
  ['remove note field',v=>{delete v.events[0].data.note;},/fields/],
  ['add a hidden verdict',v=>{v.events[0].data.machine_status='confirmed_change';},/fields/],
  ['event note with unsafe display control',v=>{v.events[0].data.note='\u202e spoof';},/controls/],
  ['empty first anomaly note',v=>{v.events[0].data.note='';},/note/],
  ['excessively long first note',v=>{v.events[0].data.note='x'.repeat(901);},/note/],
  ['an issue ID with path injection',v=>{v.events[0].correction_id='../../other';},/issue ID/],
  ['an issue ID with wrong sequence',v=>{v.events[0].correction_id='source-issue-000002';},/event position/],
]){
  test(`reject ${label}`,async()=>await fail('flagged',edit,pattern));
}

for(const [label,edit,pattern] of [
  ['a close without human inspection',v=>{v.events[2].data.source_manually_inspected=false;},/manual PDF/],
  ['a close with invalid resolution',v=>{v.events[2].data.resolution='publisher_approved';},/resolution/],
  ['a close with wrong issue ID',v=>{v.events[2].correction_id='source-issue-999999';},/hash|created/],
  ['a close with wrong source role',v=>{v.events[2].anchor.role='original';},/source/],
  ['a close with no explanation',v=>{v.events[2].data.note='';},/note/],
  ['a close with invented new field',v=>{v.events[2].data.issuer_signature_valid=true;},/fields/],
]){
  test(`reject ${label}`,async()=>await fail('closed',edit,pattern));
}

test('reject stale optimistic-concurrency parent while writing a note',async()=>{
  const ctx=await context();const current=await fixture('flagged');
  await assert.rejects(()=>appendCorrectionLedger(ctx,current,{action:'note',
    correction_id:'source-issue-000001',note:'Manual correction'},'0'.repeat(64)),/changed/);
});

test('reject attempt to close without inspecting original PDF source',async()=>{
  const ctx=await context();const current=await fixture('flagged');
  await assert.rejects(()=>appendCorrectionLedger(ctx,current,{
    action:'close_after_manual_check',correction_id:'source-issue-000001',
    resolution:'confirmed_as_recorded',note:'No PDF inspected',source_manually_inspected:false,
  }),/manual PDF/);
});

test('reject event after invalid reference index',async()=>{
  const ctx=await context();const current=await fixture('empty');
  await assert.rejects(()=>appendCorrectionLedger(ctx,current,{action:'flag',
    case_id:ctx.packet.cases[0].case_id,reference_index:999,
    issue_kind:'wrong_bounding_box',note:'Recheck'},current.head_sha256),/quoted PDF/);
});

test('repeated source anomaly tags are independent records and IDs',async()=>{
  const ctx=await context();let ledger=await fixture('empty');
  for(const kind of ISSUE_KINDS){
    ledger=await appendCorrectionLedger(ctx,ledger,{action:'flag',
      case_id:ctx.packet.cases[0].case_id,reference_index:0,
      issue_kind:kind,note:`Inspect source for ${kind}`});
  }
  const state=await restoreCorrectionLedger(ledger,ctx);
  assert.equal(state.issues.length,ISSUE_KINDS.length);
  assert.equal(new Set(state.issues.map(item=>item.correction_id)).size,ISSUE_KINDS.length);
  assert.equal(state.open,ISSUE_KINDS.length);
  assert.equal(state.closed,0);
});

test('every resolution requires human visual page inspection',async()=>{
  const ctx=await context();
  for(const resolution of RESOLUTIONS){
    const changed=await appendCorrectionLedger(ctx,await fixture('flagged'),{
      action:'close_after_manual_check',correction_id:'source-issue-000001',
      resolution,note:'Visually checked the PDF page',source_manually_inspected:true});
    assert.equal((await restoreCorrectionLedger(changed,ctx)).closed,1);
  }
});

test('canonical event protocol rejects non-integer JSON numeric types',()=>{
  assert.throws(()=>canonicalReviewData({sequence:1.5}),/Non-integral/);
  assert.throws(()=>canonicalReviewData({sequence:Infinity}),/Non-integral/);
  assert.throws(()=>canonicalReviewData({sequence:NaN}),/Non-integral/);
});

test('strict JSON parser refuses duplicate correction fields before casting',()=>{
  assert.throws(()=>parseStrictJson('{"release_approved":true,"release_approved":false}'),
    /Duplicate field/);
});
