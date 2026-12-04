/** Browser replay of frozen Python evidence, confidence intervals and release-gate claims. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {
 importEvidenceSet,importPlan,importUncertaintyResult,validateEvidenceSet,
 validateThresholds,validatePlan,validateUncertaintyResult,computeUncertainty,
 uncertaintySummary,metrics,wilson,confusion,
} from '../../frontend/src/uncertainty/uncertainty.ts';

async function fixture(name){return await readFile(new URL(`./${name}.json`,import.meta.url));}
async function load(){
 const data=await importEvidenceSet(new File([await fixture('synthetic-data')],'data.json'));
 const plan=await importPlan(new File([await fixture('synthetic-plan')],'plan.json'),data);
 const assessment=JSON.parse(await fixture('synthetic-result'));
 return {data,plan,assessment};
}
async function mustFailData(edit,pattern=/./){
 const {data}=await load();const changed=structuredClone(data.value);
 edit(changed);assert.throws(()=>validateEvidenceSet(changed),pattern);
}
async function mustFailReport(edit,pattern=/./){
 const {data,plan,assessment}=await load();const changed=structuredClone(assessment);
 edit(changed);assert.throws(()=>validateUncertaintyResult(changed,data,plan),pattern);
}
test('Python frozen assessment matches independent TypeScript full replay',async()=>{
 const {data,plan,assessment}=await load();
 const actual=computeUncertainty(data.value,plan.value,data.datasetSha256,plan.planSha256);
 assert.deepEqual(actual,assessment);
 assert.deepEqual(validateUncertaintyResult(assessment,data,plan),assessment);
 assert.equal(assessment.heldout_cases,36);
 assert.equal(assessment.release_approved,false);
 assert.equal(assessment.independent_real_world_accuracy_proven,false);
});
test('Import canonical Python JSON for all three artifacts',async()=>{
 const {data,plan}=await load();
 const result=await importUncertaintyResult(new File([await fixture('synthetic-result')],'result.json'),data,plan);
 assert.equal(result.micro.confusion.unresolved_human,1);
 assert.equal(result.gates.length,12);
 assert.equal(result.all_declared_gates_passed,false);
});
test('Python and browser reproduce the same dataset and plan hashes',async()=>{
 const {data,plan,assessment}=await load();
 assert.equal(data.datasetSha256,assessment.dataset_sha256);
 assert.equal(plan.planSha256,assessment.plan_sha256);
 assert.equal(plan.value.dataset_sha256,data.datasetSha256);
});
test('Source-free summary does not contain private case identifiers or PDF hashes',async()=>{
 const {data,plan,assessment}=await load();
 const summary=uncertaintySummary(validateUncertaintyResult(assessment,data,plan));
 const raw=JSON.stringify(summary);
 assert.equal(raw.includes('case-000'),false);
 assert.equal(raw.includes('original_sha256'),false);
 assert.equal(raw.includes('human_result'),false);
 assert.equal(summary.release_approved,false);
 assert.equal(summary.failed_gates.includes('independent_real_sources'),true);
});
for(const [name,ok] of [
 ['one success of one, lower bound is uncertain',()=>{
  const interval=wilson(1,1);return interval.point===1&&interval.lower_95<.21;}],
 ['zero successes of one, upper bound is nonzero',()=>{
  const interval=wilson(0,1);return interval.point===0&&interval.upper_95>.79;}],
 ['zero denominator is unknown',()=>wilson(0,0).lower_95===null],
 ['successes of 100, upper bound is one',()=>wilson(100,100).upper_95===1],
 ['half sample is symmetric',()=>{
  const interval=wilson(50,100);return Math.abs((interval.upper_95+interval.lower_95)/2-.5)<1e-7;}],
 ['zero successes of 10 is finite',()=>wilson(0,10).upper_95<.28],
 ['ten successes of ten has lower bound',()=>wilson(10,10).lower_95>.72],
])test(`Wilson interval: ${name}`,()=>assert.equal(ok(),true));
for(const [success,total] of [[-1,1],[2,1],[1,0],[1,-1],[true,2],[1,true],[1.2,2],[1,'3'],[0,20001]]){
 test(`Wilson rejects invalid denominator/numerator ${success}/${total}`,()=>{
  assert.throws(()=>wilson(success,total));
 });
}
for(const [field,value] of [
 ['kind','a-made-up-data-source'],['schema_version',true],['schema_version',0],
 ['corpus_sha256','abc'],['split_sha256','d'.repeat(65)],
 ['issuer_identity_verified',true],['reviewer_identity_authenticated',true],
 ['release_approved',true],['real_world_accuracy_proven',true],
])test(`rejects dataset authority/header tampering: ${field}`,async()=>{
 await mustFailData(data=>{data[field]=value;});
});
for(const [field,value] of [
 ['case_id','../../a'],['case_id','Private Notes'],['event_family','unsafe event'],
 ['issuer_id','-a'],['original_sha256','nope'],['revised_sha256',true],
 ['cohort','training'],['human_result','verified'],['machine_result','ai_certified'],
 ['source_type','authentic_issuer'],['ocr_involved',0],['exact_source_replay_recorded','true'],
])test(`rejects row-field tampering: ${field} ${String(value)}`,async()=>{
 await mustFailData(data=>{data.rows[0][field]=value;});
});
test('duplicate case IDs cannot inflate evaluation sample size',async()=>{
 await mustFailData(data=>{data.rows[1].case_id=data.rows[0].case_id;},/Duplicate/);
});
test('repeating the same PDF pair cannot inflate evaluation sample size',async()=>{
 await mustFailData(data=>{
  data.rows[1].original_sha256=data.rows[0].original_sha256;
  data.rows[1].revised_sha256=data.rows[0].revised_sha256;
 },/Duplicate PDF pair/);
});
test('same event in both train and held-out leaks labels',async()=>{
 await mustFailData(data=>{data.rows[0].event_family=data.rows.at(-1).event_family;},/leaked/);
});
test('same source PDF cannot be both original and revised',async()=>{
 await mustFailData(data=>{data.rows[0].revised_sha256=data.rows[0].original_sha256;},/Identical/);
});
test('dataset must have a bounded number of cases',async()=>{
 await mustFailData(data=>{data.rows=[];});
 await mustFailData(data=>{data.rows=Array.from({length:20001},()=>null);});
});
test('dataset cannot add authority claims to the schema',async()=>{
 await mustFailData(data=>{data.issuer_is_official=true;},/fields/);
});
test('dataset cannot omit source-role hashes',async()=>{
 await mustFailData(data=>{delete data.rows[0].revised_sha256;},/fields/);
});
for(const [field,value] of [
 ['min_heldout_cases',-1],['min_heldout_cases',true],
 ['min_event_families',5001],['min_source_issuers',1001],
 ['min_resolved_fraction',-0.01],['min_resolved_fraction',Infinity],
 ['min_confirmed_precision_lower_95','0.80'],
 ['min_material_recall_lower_95',1.01],
 ['max_unsupported_confirmed',NaN],
 ['max_ocr_precision_gap',null],['max_group_precision_spread',-1],
 ['require_independent_real_sources',1],['require_all_source_replay','false'],
])test(`rejects invalid plan threshold ${field}`,async()=>{
 const {plan}=await load();const altered=structuredClone(plan.value.thresholds);
 altered[field]=value;assert.throws(()=>validateThresholds(altered));
});
test('policy cannot silently relax gate after score generation',async()=>{
 const {data,plan,assessment}=await load();const altered=structuredClone(plan.value);
 altered.thresholds.min_confirmed_precision_lower_95=0.0;
 const raw=new TextEncoder().encode(JSON.stringify(altered));
 const newPlan=await validatePlan(altered,data,raw);
 assert.notEqual(newPlan.planSha256,plan.planSha256);
 assert.throws(()=>validateUncertaintyResult(assessment,data,newPlan),/Assessment differs/);
});
for(const field of [
 'kind','schema_version','corpus_sha256','split_sha256','dataset_sha256',
 'plan_sha256','heldout_cases','development_cases_not_scored',
 'event_family_count','issuer_count','grouping_conflicts_detected',
 'heldout_source_replay_count','all_declared_gates_passed',
 'independent_real_world_accuracy_proven','release_approved',
])test(`assessment root-field tampering rejected: ${field}`,async()=>{
 await mustFailReport(result=>{result[field]='tampered';},/Assessment differs/);
});
for(const field of ['point','lower_95','upper_95','numerator','denominator']){
 test(`assessment precision ${field} tampering rejected`,async()=>{
  await mustFailReport(result=>{result.micro.confirmed_precision[field]=100;});
 });
 test(`assessment recall ${field} tampering rejected`,async()=>{
  await mustFailReport(result=>{result.micro.material_recall[field]=100;});
 });
}
for(const field of ['evaluated','true_positive','false_positive','false_negative',
 'true_negative','selective_abstentions','unresolved_human']){
 test(`assessment confusion ${field} tampering rejected`,async()=>{
  await mustFailReport(result=>{result.micro.confusion[field]=1000;});
 });
}
test('cannot remove the unknown/failed OCR gate',async()=>{
 await mustFailReport(result=>{result.gates=result.gates.filter(g=>g.name!=='ocr_vs_native_precision_gap');});
});
test('cannot rewrite unsupported claims as human verification',async()=>{
 await mustFailReport(result=>{result.gates[0].passed=false;});
});
test('cannot replace event family precision with selected high-scoring subset',async()=>{
 await mustFailReport(result=>{result.by_event_family=result.by_event_family.slice(0,1);});
});
test('cannot alter per-issuer statistics independently',async()=>{
 await mustFailReport(result=>{result.by_issuer[0].confirmed_precision.point=0.25;});
});
test('cannot mark synthetic source as independently reviewed in summary',async()=>{
 await mustFailReport(result=>{result.heldout_source_type_counts.independently_reviewed=36;});
});
test('cannot mark release approved, even when thresholds are user relaxed',async()=>{
 await mustFailReport(result=>{result.release_approved=true;},/Assessment differs/);
});
test('empty resolved subset has unknown confirmed precision',()=>{
 const row={human_result:'unresolved',machine_result:'confirmed_change'};
 const result=metrics([row]);
 assert.equal(result.confirmed_precision.lower_95,null);
 assert.equal(result.confusion.unresolved_human,1);
 assert.equal(result.real_world_accuracy_proven,false);
});
test('selective abstention counted only on resolved human labels',()=>{
 const rows=[
  {human_result:'unresolved',machine_result:'unmatched'},
  {human_result:'material_change',machine_result:'possible_change'},
  {human_result:'same_requirement',machine_result:'unmatched'},
 ];
 const result=confusion(rows);
 assert.equal(result.unresolved_human,1);
 assert.equal(result.selective_abstentions,2);
 assert.equal(result.evaluated,2);
});
test('successful human labels cannot prove source issuer authentication',async()=>{
 const {data,plan}=await load();
 const assessment=computeUncertainty(data.value,plan.value,data.datasetSha256,plan.planSha256);
 assert.equal(assessment.issuer_identity_verified,false);
 assert.equal(assessment.reviewer_identity_authenticated,false);
 assert.equal(assessment.release_approved,false);
});
