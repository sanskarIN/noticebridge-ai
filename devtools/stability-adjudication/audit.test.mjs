/** Browser replica of the offline coordinator adjudication protocol. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {
 replayAdjudication,validateIndex,validateFirstRound,validateResult,
 quoteFreeSummary,importAdjudicationFiles,AdjudicationAuditError,canonicalReviewDigest,
} from '../../frontend/src/stability-adjudication/audit.ts';
import {canonicalDigest} from '../../frontend/src/comparison-drift/drift.ts';
const read=async name=>JSON.parse(await readFile(new URL(`../stability-inspection/adjudicator-${name}.json`,import.meta.url)));
const clone=x=>structuredClone(x);
const all=async()=>Promise.all(['index','first-round','blank','done','result'].map(read));
const replay=async()=>replayAdjudication(...await all());
const change=async(index,mutate)=>{
 const values=await all();mutate(values[index]);
 await assert.rejects(replayAdjudication(...values),
  error=>error instanceof Error&&error.message.length>0);
};
const HEX='0'.repeat(64);

test('Python-generated third round replays in an independent browser verifier',async()=>{
 const result=await replay();
 assert.equal(result.index.case_count,2);
 assert.equal(result.completed.reviewer_slot,'adjudicator');
 assert.equal(result.reviewed,result.result.case_count);
 assert.equal(result.result.counts.adjudicated_source_match,2);
 assert.equal(result.human_review_required,false);
 assert.equal(result.result.official_authority_verified,false);
 assert.equal(result.result.release_approved,false);
});

test('canonical source hashes match independent Python JSON hashing',async()=>{
 const [index,first,packet]=await all();
 assert.equal(await canonicalDigest(first),index.first_round_sha256);
 assert.equal(await canonicalReviewDigest(packet),index.blinded_packet_sha256);
 assert.equal(await canonicalDigest(index.cases),index.case_map_sha256);
});

test('replaying the same saved review is deterministic',async()=>{
 const result=await replay();const second=await replay();
 assert.deepEqual(result.result,second.result);
});

test('quote-free summary does not contain PDF quotes or case-level reviewer notes',async()=>{
 const result=await replay();
 const summary=quoteFreeSummary(result);
 assert.equal(summary.case_count,2);
 assert.equal(summary.release_approved,false);
 assert.equal(summary.official_authority_verified,false);
 const blob=JSON.stringify(summary);
 for(const quote of result.blank.cases.flatMap(c=>c.source_references.map(r=>r.quote))){
  assert.equal(blob.includes(quote),false);
 }
 assert.equal(blob.includes('source_references'),false);
 assert.equal(blob.includes('case_id'),false);
 assert.equal(blob.includes('note'),false);
});

test('file importer rejects selecting an incomplete set of coordinator files',async()=>{
 await assert.rejects(importAdjudicationFiles([]),AdjudicationAuditError);
});

test('file importer parses exactly five canonical local review files',async()=>{
 const names=['index','first-round','blank','done','result'];
 const files=[];
 for(const name of names){
  const bytes=await readFile(new URL(`../stability-inspection/adjudicator-${name}.json`,import.meta.url));
  files.push(new File([bytes],`${name}.json`,{type:'application/json'}));
 }
 const result=await importAdjudicationFiles(files);
 assert.equal(result.reviewed,2);
});

test('source packets cannot be swapped between two separate reviewer slots',async()=>{
 const values=await all();const second=await read('blank');
 second.reviewer_slot='reviewer-b';values[2]=second;
 await assert.rejects(replayAdjudication(...values));
});

test('blank and completed packets remain independently validated',async()=>{
 const result=await replay();
 assert.equal(result.blank.completed,false);
 assert.equal(result.completed.completed,true);
 assert.ok(result.completed.answers.every(answer=>answer.source_visually_inspected));
 assert.ok(result.blank.answers.every(answer=>!answer.source_visually_inspected));
});

for(const [name,changeField] of [
 ['index kind',item=>item.kind='made-up-index'],
 ['index version',item=>item.schema_version=2],
 ['index source hash',item=>item.source_fingerprints.original=HEX],
 ['index first result hash',item=>item.first_round_sha256=HEX],
 ['index source map hash',item=>item.case_map_sha256=HEX],
 ['index blinded packet hash',item=>item.blinded_packet_sha256=HEX],
 ['index changed cohort',item=>item.analysis_series_sha256=HEX],
 ['index authority claim',item=>item.authority_verified=true],
 ['index release approval',item=>item.release_approved=true],
 ['index unrecognized field',item=>item.admin_verified=true],
 ['index duplicated case',item=>item.cases.push(clone(item.cases[0]))],
 ['index repeated case id',item=>item.cases[1].case_id=item.cases[0].case_id],
 ['index missing case',item=>item.cases.pop()],
 ['index case mapping changed',item=>item.cases[0].evidence_sha256=HEX],
 ['index case count wrong',item=>item.case_count=999],
 ['index first outcome changed',item=>item.cases[0].first_round_outcome='agreement'],
 ['index noninteger count',item=>item.case_count=1.5],
 ['index nonfinite count',item=>item.case_count=Infinity],
 ['index wrong source role',item=>item.source_fingerprints.extra=HEX],
 ['index missing source role',item=>delete item.source_fingerprints.revised],
]){
 test(`reject modified coordinator ${name}`,async()=>change(0,changeField));
}
for(const [name,changeField] of [
 ['first-round kind',row=>row.kind='untrusted'],
 ['first-round changed cohort',row=>row.analysis_series_sha256=HEX],
 ['first-round fabricated review count',row=>row.counts.agreement=100],
 ['first-round altered conclusion',row=>row.outcomes[0].outcome='agreement'],
 ['first-round duplicated ID',row=>row.outcomes[0].case_id=row.outcomes[1].case_id],
 ['first-round altered identity',row=>row.outcomes[0].evidence_sha256=HEX],
 ['first-round source fingerprint',row=>row.source_fingerprints.original=HEX],
 ['first-round authority claim',row=>row.official_authority_verified=true],
 ['first-round release claim',row=>row.release_approved=true],
 ['first-round missing case',row=>row.outcomes.pop()],
 ['first-round inflated count',row=>row.case_count=500],
 ['first-round unsupported outcome',row=>row.outcomes[0].outcome='not_reviewed'],
 ['first-round added field',row=>row.source_verified=true],
]){
 test(`reject modified earlier human review: ${name}`,async()=>change(1,changeField));
}
for(const [name,changeField] of [
 ['blinded packet source quote',row=>row.cases[0].source_references[0].quote='fabricated'],
 ['blinded packet quote digest',row=>row.cases[0].source_references[0].quote_sha256=HEX],
 ['blinded packet role',row=>row.reviewer_slot='reviewer-a'],
 ['blinded packet completed',row=>row.completed=true],
 ['blinded packet prefilled answer',row=>row.answers[0].quotation_check='present'],
 ['blinded packet invalid page',row=>row.cases[0].source_references[0].page=0],
 ['blinded packet missing answer',row=>row.answers.pop()],
 ['blinded packet counterfeit source',row=>row.source_fingerprints.original=HEX],
 ['blinded packet authority claim',row=>row.authority_verified=true],
 ['blinded packet exposes reanalysis',row=>row.reanalysis_claims_disclosed=true],
]){
 test(`reject modified blind source questionnaire: ${name}`,async()=>change(2,changeField));
}
for(const [name,changeField] of [
 ['third review incomplete',row=>row.completed=false],
 ['third review unanswered quote',row=>row.answers[0].quotation_check='unanswered'],
 ['third review unanswered meaning',row=>row.answers[0].meaning_check='unanswered'],
 ['third review uninspected source',row=>row.answers[0].source_visually_inspected=false],
 ['third review changed quote',row=>row.cases[0].source_references[0].quote='fabrication'],
 ['third review added source',row=>row.cases.push(clone(row.cases[0]))],
 ['third review source fingerprint',row=>row.source_fingerprints.revised=HEX],
 ['third review bad role',row=>row.reviewer_slot='reviewer-b'],
 ['third review reordered answers',row=>row.answers.reverse()],
 ['third review duplicated answer',row=>row.answers[1].case_id=row.answers[0].case_id],
 ['third review fake authority',row=>row.authority_verified=true],
 ['third review fake release',row=>row.release_approved=true],
 ['third review invalid quote enum',row=>row.answers[0].quotation_check='verified'],
 ['third review invalid meaning enum',row=>row.answers[0].meaning_check='official'],
 ['third review unreasonable note',row=>row.answers[0].note='x'.repeat(1201)],
 ['third review unexpected field',row=>row.officer='somebody'],
]){
 test(`reject modified adjudicator submission: ${name}`,async()=>change(3,changeField));
}
for(const [name,changeField] of [
 ['result fake authority',row=>row.official_authority_verified=true],
 ['result fake release',row=>row.release_approved=true],
 ['result changed series',row=>row.analysis_series_sha256=HEX],
 ['result changed first-round digest',row=>row.first_round_sha256=HEX],
 ['result substituted PDF',row=>row.source_fingerprints.original=HEX],
 ['result source authority',row=>row.outcomes[0].source_authority_verified=true],
 ['result wrong status',row=>row.outcomes[0].outcome='adjudicator_uncertain'],
 ['result wrong correction flag',row=>row.outcomes[0].needs_source_correction=true],
 ['result hidden need for review',row=>row.human_review_required=true],
 ['result wrong count',row=>row.counts.adjudicated_source_match=0],
 ['result inserted duplicate',row=>row.outcomes.push(clone(row.outcomes[0]))],
 ['result reordered cases',row=>row.outcomes.reverse()],
 ['result mismatched evidence',row=>row.outcomes[0].evidence_sha256=HEX],
 ['result modified case ID',row=>row.outcomes[0].case_id='inspection-'+('e'.repeat(24))],
 ['result unsupported outcome',row=>row.outcomes[0].outcome='issuer_verified'],
 ['result extra field',row=>row.human_approved=true],
 ['result missing limitations',row=>row.limitations=[]],
]){
 test(`reject modified adjudication result: ${name}`,async()=>change(4,changeField));
}
for(const [status,quote,meaning] of [
 ['adjudicated_source_issue','absent','same_requirement'],
 ['adjudicated_source_issue','present','different_requirement'],
 ['adjudicator_uncertain','uncertain','same_requirement'],
 ['adjudicator_uncertain','present','uncertain'],
]){
 test(`recomputed ${status} cannot silently reuse earlier match`,async()=>{
  const values=await all();
  values[3].answers[0].quotation_check=quote;
  values[3].answers[0].meaning_check=meaning;
  await assert.rejects(replayAdjudication(...values));
 });
}
