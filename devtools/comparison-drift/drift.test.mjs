/** Cross-language drift protocol regression tests over fictional PDF evidence. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {
 normalizeReport,compareReports,importComparisonDrift,verifyImportedDrift,
 safeSummary,DriftImportError,
} from '../../frontend/src/comparison-drift/drift.ts';

async function fixture(){
 const read=async name=>JSON.parse(await readFile(new URL(`./${name}.json`,import.meta.url)));
 return {before:await read('baseline'),after:await read('candidate'),
  selection:await read('selection'),expected:await read('expected')};
}
function clone(value){return structuredClone(value);}
function report(){return fixture().then(x=>clone(x.before));}
async function audit(before,after,selection){
 const a=await normalizeReport(before),b=await normalizeReport(after);
 return compareReports(a,b,selection);
}
function original(value,role='original'){
 return value.findings[0][role];
}
function invalidAsync(update){
 return async()=>{
  const {before,after}=await fixture();
  update(before,after);
  await assert.rejects(audit(before,after),DriftImportError);
 };
}
test('Python source-bound audit exactly equals independent browser replay',async()=>{
 const {before,after,selection,expected}=await fixture();
 const computed=await audit(before,after,selection);
 assert.deepEqual(computed,expected);
 assert.equal(computed.counts.changed_machine_conclusion,1);
 assert.equal(computed.counts.new_evidence,1);
 assert.equal(computed.counts.unchanged_evidence_and_conclusion,1);
 assert.deepEqual(computed.carry_forward_review_ids,['f42']);
 assert.equal(computed.candidate_review_tasks_pending,2);
 assert.equal(computed.official_authority_verified,false);
});
test('Can load local files with strict JSON scanner',async()=>{
 const load=async name=>new File([await readFile(new URL(`./${name}.json`,import.meta.url))],`${name}.json`);
 const result=await importComparisonDrift(await load('baseline'),await load('candidate'),await load('selection'));
 const {expected}=await fixture();
 assert.deepEqual(result.audit,expected);
 assert.equal(result.old.findings.length,2);
 assert.equal(result.next.findings.length,3);
});
test('First-class categories and structured value kinds replay in the browser',async()=>{
 const base=await report();
 const cases=[
  ['exam_date','date','2027-05-01','2027-05-03'],
  ['correction_window','date','2027-05-01','2027-05-03'],
  ['eligibility','percentage','60','65'],
  ['eligibility','age','18','21'],
  ['eligibility','qualification','btech','mtech'],
  ['eligibility','experience','24','36'],
  ['vacancy','count','120','150'],
  ['instruction','modality','required','permitted'],
 ];
 for(const [category,kind,oldValue,newValue] of cases){
  const candidate=clone(base);
  candidate.findings[0].category=category;
  candidate.findings[0].field_changes=[{
   kind,outcome:'changed',
   original:{kind,raw:oldValue,canonical:oldValue,confidence:'parsed'},
   revised:{kind,raw:newValue,canonical:newValue,confidence:'parsed'},
  }];
  const normalized=await normalizeReport(candidate);
  assert.equal(normalized.findings[0].category,category);
  assert.equal(normalized.findings[0].field_count,1);
 }
});
test('Browser drift replay rejects mismatched parsed token kinds',async()=>{
 const candidate=await report();
 candidate.findings[0].field_changes=[{
  kind:'percentage',outcome:'changed',
  original:{kind:'age',raw:'60%',canonical:'60',confidence:'parsed'},
  revised:{kind:'percentage',raw:'65%',canonical:'65',confidence:'parsed'},
 }];
 await assert.rejects(normalizeReport(candidate),/kind differs/);
});
test('Identical output and digest after repeated replay',async()=>{
 const {before,after}=await fixture();
 const a=await audit(before,after,['f1','f2']);
 const b=await audit(before,after,['f1','f2']);
 assert.deepEqual(a,b);
});
test('Safe summary contains no original quotations or filenames',async()=>{
 const {before,after}=await fixture();
 const value=safeSummary(await audit(before,after));
 const text=JSON.stringify(value);
 assert.equal(text.includes('Deadline 13 January'),false);
 assert.equal(text.includes('original.pdf'),false);
 assert.equal(text.includes('source_pages'),false);
 assert.equal(value.official_authority_verified,false);
});
test('Reviewed old ID survives finding renumbering only when content identical',async()=>{
 const before=await report();const after=clone(before);
 after.findings[0].id='f419';
 after.checklist[0].finding_id='f419';
 const output=await audit(before,after,['f1']);
 assert.deepEqual(output.carry_forward_review_ids,['f419']);
 assert.equal(output.counts.changed_machine_conclusion,0);
});
test('Changed machine conclusion blocks inherited review',async()=>{
 const before=await report(),after=clone(before);
 after.findings[0].status='possible_change';
 const output=await audit(before,after,['f1']);
 assert.equal(output.counts.changed_machine_conclusion,1);
 assert.deepEqual(output.carry_forward_review_ids,[]);
 assert.equal(output.review_marks_not_carried,1);
});
test('Review task cannot be carried if it no longer exists in candidate',async()=>{
 const before=await report(),after=clone(before);
 after.checklist=[];
 const output=await audit(before,after,['f1']);
 assert.deepEqual(output.carry_forward_review_ids,[]);
 assert.equal(output.candidate_review_tasks_pending,0);
});
test('Duplicated quotation cannot be paired by sort order',async()=>{
 const before=await report(),after=clone(before);
 before.findings.push({...clone(before.findings[0]),id:'f19'});
 before.checklist.push({finding_id:'f19',requires_human_verification:true});
 const output=await audit(before,after,['f1']);
 assert.equal(output.counts.ambiguous_duplicate_evidence,1);
 assert.equal(output.carry_forward_review_ids.includes('f1'),false);
});
test('Changed warning order is not meaningful drift',async()=>{
 const before=await report(),after=clone(before);
 before.warnings=['extract warning A','extract warning B'];
 after.warnings=['extract warning B','extract warning A'];
 const output=await audit(before,after,['f1','f2']);
 assert.equal(output.warnings_changed,false);
});
test('New extraction warning triggers human review even for exact sources',async()=>{
 const before=await report(),after=clone(before);
 after.warnings=['Some PDF text was not readable'];
 const output=await audit(before,after,['f1','f2']);
 assert.equal(output.warnings_changed,true);
 assert.equal(output.human_review_required,true);
 assert.equal(JSON.stringify(output).includes('Some PDF text'),false);
});
test('No PDF-byte authentication or issuer claims in serialized result',async()=>{
 const r=await report();const output=await audit(r,r,['f1','f2']);
 assert.equal(output.release_approved,false);
 assert.equal(output.official_authority_verified,false);
 assert.equal(output.limitations.some(line=>line.includes('not re-extracted')),true);
});
for(const [label,field,value] of [
 ['missing role','id','updated'],['changed SHA','sha256','0'.repeat(64)],
 ['non-hex SHA','sha256','XYZ'],['null SHA','sha256',null],
 ['short SHA','sha256','abc'],['zero pages','page_count',0],
 ['81 pages','page_count',81],['boolean page count','page_count',true],
 ['blank filename','filename',''],['oversized filename','filename','a'.repeat(201)],
]){
 test(`Reject invalid document metadata: ${label}`,invalidAsync((a)=>{a.documents[0][field]=value;}));
}
for(const [label,field,value] of [
 ['swapped quote role','document_id','revised'],
 ['spoofed filename','filename','other.pdf'],
 ['page zero','page',0],['page too high','page',9],
 ['fractional page','page',1.2],['boolean page','page',true],
 ['empty quotation','text',''],['hidden NUL','text','abc\0'],
 ['oversized quote','text','x'.repeat(8001)],
 ['unsupported OCR method','extraction_method','cloud-ai'],
 ['invalid geometry count','bbox',[1,2,3]],
 ['inverted bbox','bbox',[100,80,80,90]],
 ['out-of-page bbox','bbox',[0,0,6000,6000]],
 ['nonfinite bbox','bbox',[0,0,Infinity,120]],
 ['missing bbox','bbox',null],
 ['invalid rotation','page_rotation',45],
 ['boolean rotation','page_rotation',true],
 ['zero PDF width','page_width',0],
 ['nonfinite PDF height','page_height',NaN],
]){
 test(`Reject malicious PDF evidence: ${label}`,invalidAsync((a)=>{original(a)[field]=value;}));
}
for(const [label,field,value] of [
 ['unsupported finding status','status','verified'],
 ['unknown category','category','identity'],
 ['unverified claim','authority_verified',true],
 ['unknown match method','match_method','model-proof'],
 ['null source quote','original',null],
 ['unsupported field delta','field_changes',[{}]],
 ['field delta object','field_changes',{}],
 ['oversized evidence','supporting_evidence',Array(13).fill({})],
]){
 test(`Reject unverifiable finding: ${label}`,invalidAsync((a)=>{a.findings[0][field]=value;}));
}
test('AI suggestion cannot become a machine confirmed change',invalidAsync((a)=>{
 a.findings[0].match_method='semantic_proposal';
}));
test('Duplicate finding identity is rejected before review mapping',invalidAsync((a)=>{
 a.findings[1].id='f1';
}));
test('Missing checklist finding ID rejected',invalidAsync((a)=>{
 a.checklist[0].finding_id='f9999';
}));
test('Duplicate checklist row rejected',invalidAsync((a)=>{
 a.checklist.push(clone(a.checklist[0]));
}));
test('Machine cannot pre-mark review complete',invalidAsync((a)=>{
 a.checklist[0].requires_human_verification=false;
}));
test('Counterfeit saved drift cannot be imported even with same source hashes',async()=>{
 const {before,after,expected,selection}=await fixture();
 const computed=await audit(before,after,selection);
 const forged=clone(expected);
 forged.counts.new_evidence=0;
 assert.throws(()=>verifyImportedDrift(forged,computed),DriftImportError);
});
for(const [field,value] of [
 ['kind','noticebridge-official-certified'],['schema_version',2],
 ['official_authority_verified',true],['release_approved',true],
 ['comparison_sha256','0'.repeat(64)],['baseline_findings',20],
 ['candidate_findings',0],['candidate_review_tasks_pending',0],
 ['review_marks_not_carried',0],['human_review_required',false],
 ['warnings_changed',false],
]){
 test(`Reject forged saved audit property ${field}`,async()=>{
  const {before,after,expected,selection}=await fixture();
  const computed=await audit(before,after,selection);
  const forged=clone(expected);forged[field]=value;
  assert.throws(()=>verifyImportedDrift(forged,computed),DriftImportError);
 });
}
test('Detect forged source role in a stored audit row',async()=>{
 const {before,after,expected,selection}=await fixture();
 const forged=clone(expected);
 forged.changes[0].source_pages[0].role='original';
 const computed=await audit(before,after,selection);
 assert.throws(()=>verifyImportedDrift(forged,computed),DriftImportError);
});
test('Changed cited quote is new evidence not a stable finding',async()=>{
 const before=await report(),after=clone(before);
 after.findings[0].original.text='Entirely different source line';
 const result=await audit(before,after,['f1']);
 assert.equal(result.counts.new_evidence,1);
 assert.equal(result.counts.removed_evidence,1);
 assert.equal(result.carry_forward_review_ids.includes('f1'),false);
});
test('OCR extraction mode is part of stable source identity',async()=>{
 const before=await report(),after=clone(before);
 after.findings[0].original.extraction_method='ocr';
 const result=await audit(before,after,['f1']);
 assert.equal(result.counts.new_evidence,1);
 assert.equal(result.counts.removed_evidence,1);
});
test('Comparison of distinct PDF bytes fails before finding similarity',async()=>{
 const before=await report(),after=clone(before);
 after.documents[0].sha256='f'.repeat(64);
 await assert.rejects(audit(before,after),DriftImportError);
});
for(const choice of [null,{},true,'f1',['f1','f1'],['f9999'],['invalid'],['f1',null]]){
 test(`Reject malformed previous review selection ${JSON.stringify(choice)}`,async()=>{
  const r=await report();
  if(choice===null){assert.deepEqual((await audit(r,r,choice)).carry_forward_review_ids,[]);return;}
  await assert.rejects(audit(r,r,choice),DriftImportError);
 });
}
test('Unexpected extra key in saved drift is rejected',async()=>{
 const {before,after,expected,selection}=await fixture();
 const forged={...clone(expected),selfCertified:true};
 const computed=await audit(before,after,selection);
 assert.throws(()=>verifyImportedDrift(forged,computed),DriftImportError);
});
test('Failed JSON import never produces a partial audit',async()=>{
 const before=new File(['{"documents":'], 'broken.json');
 const after=new File(['{}'],'other.json');
 await assert.rejects(importComparisonDrift(before,after),DriftImportError);
});
test('Duplicate JSON keys cannot override PDF hash metadata',async()=>{
 const before=new File(['{"documents":[],"documents":[],"findings":[]}'], 'before.json');
 const after=new File(['{}'],'after.json');
 await assert.rejects(importComparisonDrift(before,after),DriftImportError);
});
