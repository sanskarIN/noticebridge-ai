/** Cross-language offline evidence triage: Python and browser must produce identical risk queues. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {loadReviewPacket} from '../../frontend/src/independent-review/crypto.ts';
import {canonicalReviewDigest} from '../../frontend/src/independent-review/json.ts';
import {restoreCorrectionLedger} from '../../frontend/src/source-corrections/ledger.ts';
import {
  computeSourceQuality,validateSourceQuality,importSourceQuality,
  qualitySummary,importSourceTraceability,PRIORITY_LABEL,RISK_LABEL,RISK_WEIGHT,
} from '../../frontend/src/source-quality/quality.ts';

async function packet(){
  const bytes=await readFile(new URL('../review/synthetic-packet.json',import.meta.url));
  return await loadReviewPacket(new File([bytes],'packet.json'));
}
async function correction(name){
  return JSON.parse(await readFile(new URL(`../corrections/${name}.json`,import.meta.url)));
}
async function quality(name){
  return JSON.parse(await readFile(new URL(`./${name}.json`,import.meta.url)));
}
async function trace(){
  const bytes=await readFile(new URL('../traceability/partial.json',import.meta.url));
  return importSourceTraceability(new File([bytes],'human-machine-private.json'));
}
function clone(value){return structuredClone(value);}
async function args(name='flagged'){
  const context=await packet();const state=await restoreCorrectionLedger(await correction(name),context);
  return {context,state};
}
async function mustReject(name,edit,pattern=/./){
  const {context,state}=await args('flagged');const candidate=clone(await quality(name));edit(candidate);
  await assert.rejects(()=>validateSourceQuality(candidate,context,state),pattern);
}
for(const [qualityName,correctionName] of [
  ['empty','empty'],['flagged','flagged'],['closed','closed'],
]){
  test(`Python ${qualityName} quality assessment matches JS independent replay`,async()=>{
    const {context,state}=await args(correctionName);
    const expected=await quality(qualityName);
    const current=await computeSourceQuality(context,state);
    assert.deepEqual(current,expected);
    assert.deepEqual(await validateSourceQuality(expected,context,state),expected);
    assert.equal(current.release_approved,false);
    assert.equal(current.source_authority_verified,false);
    assert.equal(current.all_source_issues_cleared,false);
  });
}
test('optional traceability digest and risk queue match Python',async()=>{
  const {context,state}=await args('flagged');const t=await trace();
  const expected=await quality('partial-trace');
  const current=await computeSourceQuality(context,state,t.value,t.sha256);
  assert.deepEqual(current,expected);
  assert.equal(current.traceability_sha256,t.sha256);
});
test('the PDF review packet fingerprint is retained, not replaced by a filename',async()=>{
  const {context,state}=await args();const q=await computeSourceQuality(context,state);
  assert.equal(q.packet_sha256,context.packetSha256);
  assert.deepEqual(q.source_fingerprints,context.packet.source_fingerprints);
  assert.equal(q.ledger_head_sha256,state.ledger.head_sha256);
});
test('quote-free source quality summary does not disclose reviewer notes or labels',async()=>{
  const {context,state}=await args();const value=await computeSourceQuality(context,state);
  const summary=qualitySummary(value);const raw=JSON.stringify(summary);
  assert.equal(summary.open_anomaly_count,1);
  assert.equal(summary.release_approved,false);
  assert.equal(raw.includes('Recheck source context'),false);
  assert.equal(raw.includes('source_quote_fingerprints'),false);
  assert.equal(raw.includes('case_id'),false);
  assert.equal(raw.includes('human_resolution'),false);
  assert.equal(raw.includes('machine_status'),false);
});
test('Python canonical source-correction digest equals browser recomputation',async()=>{
  const {context,state}=await args();const q=await quality('flagged');
  assert.equal(await canonicalReviewDigest(state.ledger),q.ledger_sha256);
  assert.equal(q.packet_sha256,context.packetSha256);
});
test('loading an assessment from canonical Python JSON gives exactly the same rows',async()=>{
  const {context,state}=await args();const bytes=await readFile(new URL('./flagged.json',import.meta.url));
  const result=await importSourceQuality(new File([bytes],'quality.json'),context,state);
  assert.equal(result.anomaly_count,1);
  assert.equal(result.priority_counts.blocked,1);
});
test('an older assessment cannot verify after the source correction history changes',async()=>{
  const {context,state}=await args('closed');const previous=await quality('flagged');
  await assert.rejects(()=>validateSourceQuality(previous,context,state),/differs/);
});
test('optional traceability cannot be attached with the wrong digest',async()=>{
  const {context,state}=await args();const t=await trace();
  await assert.rejects(()=>computeSourceQuality(context,state,t.value,'bad'),/digest/);
});
test('all risk priorities have human-readable explanations',()=>{
  assert.deepEqual(Object.keys(PRIORITY_LABEL).sort(),[
    'blocked','reinspection_required','source_review_pending','verify_source'].sort());
  assert.deepEqual(Object.keys(RISK_LABEL).sort(),Object.keys(RISK_WEIGHT).sort());
  assert.equal(Object.values(RISK_WEIGHT).every(x=>Number.isSafeInteger(x)&&x>0),true);
});
for(const [name,edit,pattern] of [
  ['unsupported record kind',q=>{q.kind='verified_notices';},/protocol/],
  ['schema with boolean version',q=>{q.schema_version=true;},/protocol/],
  ['source quote tampering',q=>{q.cases[0].source_quote_fingerprints[0]='0'.repeat(64);},/differs/],
  ['input source fingerprints tampered',q=>{q.source_fingerprints.revised='0'.repeat(64);},/differs/],
  ['ledger head tampered',q=>{q.ledger_head_sha256='0'.repeat(64);},/differs/],
  ['source packet hash tampered',q=>{q.packet_sha256='0'.repeat(64);},/packet/],
  ['anomaly total altered',q=>{q.anomaly_count=0;},/differs/],
  ['open source anomaly count altered',q=>{q.open_anomaly_count=0;},/differs/],
  ['extra status field',q=>{q.verified_by_issuer=true;},/fields/],
  ['missing risk counts',q=>{delete q.risk_flag_counts;},/fields/],
  ['missing case list',q=>{delete q.cases;},/fields/],
  ['falsified policy approval',q=>{q.release_approved=true;},/differs/],
  ['invented human verification',q=>{q.human_identity_authenticated=true;},/differs/],
  ['source issues marked cleared',q=>{q.all_source_issues_cleared=true;},/differs/],
  ['case reordered',q=>{q.cases.reverse();},/differs/],
  ['case source role altered',q=>{q.cases[0].source_roles=['original'];},/differs/],
  ['one case dropped',q=>{q.cases.pop();},/cases/],
  ['invalid source case ID',q=>{q.cases[0].case_id='../../secret';},/case identifier/],
  ['boolean source priority',q=>{q.cases[0].source_audit_status=true;},/priority/],
  ['unexpected risk flag',q=>{q.cases[0].risk_flags.push('issuer_authenticated');},/risk signal/],
  ['altered risk score',q=>{q.cases[0].risk_flags=[];},/differs/],
  ['confirmed authority on case',q=>{q.cases[0].source_authority_verified=true;},/differs/],
  ['PDF source page number modified',q=>{q.cases[0].source_pages.original=[123];},/differs/],
  ['malicious nonobject top-level value',q=>{q.cases[0]=42;},/case/],
]){
  test(`reject ${name}`,async()=>mustReject('flagged',edit,pattern));
}
for(const [name,edit,pattern] of [
  ['different traceability PDF role',t=>{t.source_fingerprints.original='0'.repeat(64);},/hash|fingerprint/],
  ['different traceability packet',t=>{t.root_packet_sha256='0'.repeat(64);},/different blinded packet/],
  ['traceability missing case',t=>{t.cases.pop();},/case count|case|round/i],
  ['traceability altered quote',t=>{t.cases[0].source_references[0].quote_sha256='0'.repeat(64);},/reference|quote/i],
  ['traceability self-certifies release',t=>{t.release_approved=true;},/authority/],
]){
  test(`reject ${name} during source quality merge`,async()=>{
    const {context,state}=await args();const t=await trace();edit(t.value);
    await assert.rejects(()=>computeSourceQuality(context,state,t.value,t.sha256),pattern);
  });
}
test('quality prioritization is stable and sorted by severity',async()=>{
  const {context,state}=await args();const q=await computeSourceQuality(context,state);
  const order={blocked:0,reinspection_required:1,verify_source:2,source_review_pending:3};
  assert.equal(q.cases.every((item,i)=>i===0||
    order[q.cases[i-1].source_audit_status]<=order[item.source_audit_status]),true);
});
