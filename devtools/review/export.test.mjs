import assert from 'node:assert/strict';
import test from 'node:test';
import { packet, clone, fileFromBytes } from './fixtures.mjs';
import { validateReviewPacket } from '../../frontend/src/independent-review/validate.ts';
import { blankForm } from '../../frontend/src/independent-review/forms.ts';
import { loadReviewDraft, serializeReview, reviewPublicSummary } from '../../frontend/src/independent-review/export.ts';

const HASH='a'.repeat(64);
async function setup(){
  const p=validateReviewPacket(await packet());
  return {p,f:blankForm(p,HASH,'Reviewer_001')};
}

test('private draft export is valid JSON and contains no PDF source quotations',async()=>{
  const {p,f}=await setup();
  const exportItem=serializeReview(f,p,HASH,{complete:false});
  assert.equal(exportItem.filename,'noticebridge-review-Reviewer_001-draft.json');
  assert.equal(exportItem.mediaType,'application/json');
  assert.equal(exportItem.complete,false);
  assert.equal(exportItem.caseCount,4);
  assert.equal(JSON.parse(exportItem.contents).decisions.length,4);
  assert.equal(exportItem.contents.includes('registration deadline'),false);
});

test('draft imported from a file matches packet and reviewer identity',async()=>{
  const {p,f}=await setup();
  const exported=serializeReview(f,p,HASH,{complete:false});
  const loaded=await loadReviewDraft(fileFromBytes(exported.contents),
    {packet:p,packetSha256:HASH,source:'imported_packet',canonicalBytes:0}, 'Reviewer_001');
  assert.deepEqual(loaded,f);
});

test('completed review requires explicit attestation and decisions',async()=>{
  const {p,f}=await setup();
  assert.throws(()=>serializeReview(f,p,HASH,{complete:true}));
  f.independence_attested=true;
  for(const decision of f.decisions){
    decision.relation='material_change';
    decision.change_kind='deadline';
    decision.inspection='both_pages_checked';
  }
  const item=serializeReview(f,p,HASH,{complete:true});
  assert.equal(item.complete,true);
  assert.ok(item.filename.endsWith('-submitted.json'));
});

test('a draft from another reviewer is never silently imported',async()=>{
  const {p,f}=await setup();
  const exported=serializeReview(f,p,HASH,{complete:false});
  await assert.rejects(()=>loadReviewDraft(fileFromBytes(exported.contents),
    {packet:p,packetSha256:HASH,source:'imported_packet',canonicalBytes:0},'Reviewer_002'),
    /another reviewer/i);
});

test('a draft with a different packet hash is rejected',async()=>{
  const {p,f}=await setup();
  const exported=serializeReview(f,p,HASH,{complete:false});
  await assert.rejects(()=>loadReviewDraft(fileFromBytes(exported.contents),
    {packet:p,packetSha256:'b'.repeat(64),source:'imported_packet',canonicalBytes:0},'Reviewer_001'),
    /packet/i);
});

test('exported JSON does not claim issuer authenticity or human identity verification',async()=>{
  const {p,f}=await setup();
  const item=serializeReview(f,p,HASH,{complete:false});
  const record=JSON.parse(item.contents);
  assert.equal(record.authority_verified,false);
  assert.equal(record.method,'independent_manual_pdf_inspection');
  assert.equal('issuer_verified' in record,false);
});

test('public summary excludes notes and reviewer identity',async()=>{
  const {f}=await setup();
  f.decisions[0].note='PRIVATE EVIDENCE NOTE';
  const summary=reviewPublicSummary(f);
  assert.equal(summary.caseCount,4);
  assert.equal(summary.answeredCount,0);
  assert.equal(summary.authorityVerified,false);
  assert.equal(summary.sourceContentIncluded,false);
  assert.equal(JSON.stringify(summary).includes('PRIVATE'),false);
  assert.equal(JSON.stringify(summary).includes('Reviewer_001'),false);
});

test('incomplete answers do not count as completed cases',async()=>{
  const {f}=await setup();
  f.decisions[0].relation='material_change';
  f.decisions[0].change_kind='unknown';
  assert.equal(reviewPublicSummary(f).answeredCount,0);
});

test('serialized draft can be valid even when only some cases are present',async()=>{
  const {p,f}=await setup();
  f.decisions=f.decisions.slice(0,2);
  const item=serializeReview(f,p,HASH,{complete:false});
  assert.equal(item.caseCount,2);
  assert.equal(JSON.parse(item.contents).decisions.length,2);
});

test('unrecognized fields cannot be smuggled through export',async()=>{
  const {p,f}=await setup();
  f.unexpected='new field';
  assert.throws(()=>serializeReview(f,p,HASH,{complete:false}));
});

test('unknown decision fields are rejected before a file is generated',async()=>{
  const {p,f}=await setup();
  f.decisions[0].audit_by_ai=true;
  assert.throws(()=>serializeReview(f,p,HASH,{complete:false}));
});
