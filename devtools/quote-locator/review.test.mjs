/** Human source inspection notes are independent of immutable locator output. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {
 blankHumanLog,validateHumanLog,updateHumanEntry,loadHumanLog,
 fingerprintLocatorFile,humanInspectionSummary,
} from '../../frontend/src/quote-locator/review.ts';
import {validateLocatorExport} from '../../frontend/src/quote-locator/locator.ts';
const PATH=new URL('./location-review.json',import.meta.url);
const START='2026-11-30T00:00:00.000Z';
const NEXT='2026-11-30T00:05:00.000Z';
const LATER='2026-11-30T00:08:00.000Z';
async function fixture(){const raw=await readFile(PATH);
 const source=validateLocatorExport(JSON.parse(raw));
 const fingerprint=await fingerprintLocatorFile(new File([raw],'locator.json'));
 return {source,fingerprint,log:blankHumanLog(source,fingerprint,START)};
}
async function reject(mutate){const {source,fingerprint,log}=await fixture();
 mutate(log,source);assert.throws(()=>validateHumanLog(log,source,fingerprint));}

test('creates a valid blank source-bound review log',async()=>{
 const {source,fingerprint,log}=await fixture();
 assert.deepEqual(validateHumanLog(log,source,fingerprint),log);
 assert.equal(log.entries.length,12);
 assert.equal(log.entries.every(row=>row.state==='uninspected'),true);
 assert.equal(log.issuer_authenticated,false);
 assert.equal(log.human_identity_authenticated,false);
 assert.equal(log.source_evidence_modified,false);
 assert.equal(log.release_approved,false);
});
test('human review cannot be marked done without explicit PDF inspection',async()=>{
 const {source,fingerprint,log}=await fixture();
 const row=log.entries[0];
 assert.throws(()=>updateHumanEntry(log,source,fingerprint,row.reference_id,
  {state:'page_inspected'},NEXT),/requires the source/);
});
test('human may explicitly attest that a local source page was opened',async()=>{
 const {source,fingerprint,log}=await fixture();
 const row=log.entries[0];
 const later=updateHumanEntry(log,source,fingerprint,row.reference_id,
  {state:'page_inspected',sourceViewed:true},NEXT);
 assert.equal(later.entries[0].inspected_at,NEXT);
 assert.equal(later.entries[0].source_viewed,true);
 assert.equal(later.entries[0].state,'page_inspected');
 assert.equal(log.entries[0].state,'uninspected');
 assert.deepEqual(validateHumanLog(later,source,fingerprint),later);
});
test('human may attach and later edit a bounded private note',async()=>{
 const {source,fingerprint,log}=await fixture();
 const refId=log.entries[0].reference_id;
 const first=updateHumanEntry(log,source,fingerprint,refId,
  {state:'page_inspected',sourceViewed:true,note:'Checked first page.'},NEXT);
 const second=updateHumanEntry(first,source,fingerprint,refId,
  {note:'Printed table needs closer inspection.'},LATER);
 assert.equal(second.entries[0].note,'Printed table needs closer inspection.');
 assert.equal(first.entries[0].note,'Checked first page.');
 assert.equal(second.entries[0].inspected_at,NEXT);
});
test('a candidate may only be rejected after a human opened source',async()=>{
 const {source,fingerprint,log}=await fixture();
 const row=source.proposals[0];
 const inspected=updateHumanEntry(log,source,fingerprint,row.reference_id,
  {state:'page_inspected',sourceViewed:true},NEXT);
 const chosen=row.potential_locations[0];
 const rejected=updateHumanEntry(inspected,source,fingerprint,row.reference_id,
  {state:'candidate_rejected',selectedCandidate:chosen,note:'Unrelated table row.'},LATER);
 assert.equal(rejected.entries[0].state,'candidate_rejected');
 assert.equal(rejected.entries[0].selected_candidate_sha256,
  chosen.candidate_quote_sha256);
 assert.equal(rejected.entries[0].selected_candidate_page,chosen.suggested_page);
 assert.deepEqual(validateHumanLog(rejected,source,fingerprint),rejected);
});
test('a different candidate cannot be injected into this source report',async()=>{
 const {source,fingerprint,log}=await fixture();
 const row=source.proposals[0];
 const forged={...row.potential_locations[0],candidate_quote_sha256:'f'.repeat(64)};
 assert.throws(()=>updateHumanEntry(log,source,fingerprint,row.reference_id,
  {state:'page_inspected',sourceViewed:true,selectedCandidate:forged},NEXT));
});
test('private aggregate summary has no reviewer quotes or note contents',async()=>{
 const {source,fingerprint,log}=await fixture();
 const chosen=source.proposals[0];
 const updated=updateHumanEntry(log,source,fingerprint,chosen.reference_id,
  {state:'page_inspected',sourceViewed:true,note:'PRIVATE HUMAN NOTE'},NEXT);
 const summary=humanInspectionSummary(updated);
 assert.equal(summary.counts.page_inspected,1);
 assert.equal(summary.counts.uninspected,11);
 assert.equal(JSON.stringify(summary).includes('PRIVATE HUMAN NOTE'),false);
 assert.equal(JSON.stringify(summary).includes('reference_id'),false);
 assert.equal(summary.release_approved,false);
});
test('full private log restores only when its source bytes match',async()=>{
 const {source,fingerprint,log}=await fixture();
 const file=new File([JSON.stringify(log)],'human-notes.json');
 const restored=await loadHumanLog(file,source,fingerprint);
 assert.deepEqual(restored,log);
});
test('cannot import a log from another locator JSON',async()=>{
 const {source,fingerprint,log}=await fixture();
 await assert.rejects(()=>loadHumanLog(new File([JSON.stringify(log)],'record.json'),
  source,'0'.repeat(64)));
});
test('cannot import a duplicate-key JSON log',async()=>{
 const {source,fingerprint}=await fixture();
 await assert.rejects(()=>loadHumanLog(new File(['{"x":1,"x":2}'],'record.json'),
  source,fingerprint));
});
test('empty, oversized or noncanonical source digest rejected',async()=>{
 const {source,log}=await fixture();
 assert.throws(()=>blankHumanLog(source,'bad',START));
 assert.throws(()=>blankHumanLog(source,'a'.repeat(64),'tomorrow'));
 assert.throws(()=>validateHumanLog(log,source,'bad'));
});
for(const [field,bad] of [
 ['kind','a-made-up-event'],['schema_version',true],['schema_version',9],
 ['locator_sha256','a'.repeat(64)],['source_fingerprints',{}],
 ['created_at','not a timestamp'],['updated_at','2020-01-01T00:00:00.000Z'],
 ['entries',null],['entries',[]],['source_evidence_modified',true],
 ['issuer_authenticated',true],['human_identity_authenticated',true],
 ['release_approved',true],
])test(`root human inspection log tampering rejected ${field}: ${String(bad).slice(0,8)}`,async()=>{
 await reject(root=>{root[field]=bad;});
});
for(const [field,bad] of [
 ['reference_id','incorrect'],['quote_sha256','a'.repeat(64)],
 ['source_role','revised'],['original_page',3],['state','source_verified'],
 ['selected_candidate_sha256','z'.repeat(64)],['selected_candidate_page',10],
 ['note','\u202e'],['note','x'.repeat(901)],
 ['inspected_at','bad'],['source_viewed','true'],['source_viewed',true],
])test(`individual human inspection claim tampering rejected: ${field}`,async()=>{
 await reject(root=>{root.entries[0][field]=bad;});
});
for(const [field,bad] of [
 ['source_role','other'],['reference_id','not-a-reference'],
 ['original_page',false],['quote_sha256',null],
])test(`original source metadata cannot be rewritten ${field}`,async()=>{
 await reject(root=>{root.entries[0][field]=bad;});
});
test('cannot list one source entry twice',async()=>{
 await reject(root=>{root.entries[1]=structuredClone(root.entries[0]);});
});
test('cannot append unsupported reviewer identity fields',async()=>{
 await reject(root=>{root.reviewer='verified university officer';});
});
test('cannot declare that a visual inspection happened after update timestamp',async()=>{
 await reject(root=>{root.entries[0].state='page_inspected';
  root.entries[0].source_viewed=true;
  root.entries[0].inspected_at='2027-01-01T00:00:00.000Z';});
});
test('cannot declare that the PDF was inspected before this log began',async()=>{
 await reject(root=>{root.entries[0].state='page_inspected';
  root.entries[0].source_viewed=true;
  root.entries[0].inspected_at='2026-01-01T00:00:00.000Z';});
});
test('human inspection timestamps must be monotonic',async()=>{
 const {source,fingerprint,log}=await fixture();
 assert.throws(()=>updateHumanEntry(log,source,fingerprint,log.entries[0].reference_id,
  {sourceViewed:true,state:'page_inspected'},'2026-01-01T00:00:00.000Z'));
});
test('human cannot record a candidate rejection without choosing candidate',async()=>{
 const {source,fingerprint,log}=await fixture();
 assert.throws(()=>updateHumanEntry(log,source,fingerprint,log.entries[0].reference_id,
  {state:'candidate_rejected',sourceViewed:true},NEXT));
});
test('source inspection records are immutable snapshots when updated',async()=>{
 const {source,fingerprint,log}=await fixture();
 const original=JSON.stringify(log);
 const updated=updateHumanEntry(log,source,fingerprint,log.entries[2].reference_id,
  {state:'page_inspected',sourceViewed:true},NEXT);
 assert.equal(JSON.stringify(log),original);
 assert.notDeepEqual(updated,log);
});
