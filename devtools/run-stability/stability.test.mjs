/** Independent browser replay against synthetic Python-generated fixtures. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {
  compareStability,importStability,stabilitySummary,verifySavedStability,
  StabilityImportError,STABILITY_KIND,RISK_FLAGS,
} from '../../frontend/src/comparison-drift/stability.ts';
import {normalizeReport} from '../../frontend/src/comparison-drift/drift.ts';

async function read(name){
 return JSON.parse(await readFile(new URL(`./${name}.json`,import.meta.url),'utf8'));
}
async function fixture(){
 return {first:await read('first'),second:await read('second'),
  third:await read('third'),expected:await read('expected')};
}
function clone(value){return structuredClone(value);}
async function normalized(...rows){return Promise.all(rows.map(normalizeReport));}
async function compare(inputs,selection){
 return compareStability(await normalized(...inputs),selection);
}
function expectedFailure(edit){
 return async()=>{
  const {first,second,third}=await fixture();
  edit(first,second,third);
  await assert.rejects(compare([first,second,third]),error=>/ImportError$/u.test(error?.name));
 };
}

test('Python-generated three-run audit equals independent browser replay',async()=>{
 const {first,second,third,expected}=await fixture();
 const result=await compare([first,second,third],['f1']);
 assert.deepEqual(result,expected);
 assert.equal(result.kind,STABILITY_KIND);
 assert.equal(result.run_count,3);
 assert.equal(result.unstable_evidence_count,2);
 assert.equal(result.official_authority_verified,false);
 assert.equal(result.release_approved,false);
});

test('Strict file parser imports ordered JSON files with independent replay',async()=>{
 const files=await Promise.all(['first','second','third'].map(async name=>
  new File([await readFile(new URL(`./${name}.json`,import.meta.url))],`${name}.json`)));
 const result=await importStability(files);
 assert.equal(result.audit.run_count,3);
 assert.deepEqual(result.reports.map(r=>r.findings.length),[2,3,2]);
});

test('Imported Python audit is verified field-for-field',async()=>{
 const {first,second,third,expected}=await fixture();
 const actual=await compare([first,second,third],['f1']);
 assert.doesNotThrow(()=>verifySavedStability(expected,actual));
});

test('Earlier finding IDs may be renumbered without losing source identity',async()=>{
 const first=await read('first');const second=clone(first);
 second.findings[0].id='f80';second.checklist[0].finding_id='f80';
 const third=clone(second);
 third.findings[0].id='f99';third.checklist[0].finding_id='f99';
 const result=await compare([first,second,third],['f1']);
 assert.equal(result.stable_evidence_count,2);
 assert.equal(result.unstable_evidence_count,0);
 assert.deepEqual(result.carry_forward_review_ids,['f99']);
});

test('Changed middle conclusion invalidates previously recorded review',async()=>{
 const first=await read('first');const middle=clone(first);const third=clone(first);
 middle.findings[0].status='possible_change';
 const result=await compare([first,middle,third],['f1']);
 assert.deepEqual(result.carry_forward_review_ids,[]);
 assert.equal(result.review_marks_not_carried,1);
 assert.equal(result.risk_counts.changed_machine_conclusion,1);
 assert.equal(result.risk_counts.status_changed,1);
});

test('One missing middle finding is intermittent, not proof of a notice amendment',async()=>{
 const first=await read('first');const second=clone(first);const third=clone(first);
 second.findings.splice(0,1);second.checklist.splice(0,1);
 const result=await compare([first,second,third],['f1']);
 assert.equal(result.risk_counts.intermittent_evidence,1);
 assert.equal(result.stable_evidence_count,1);
 assert.equal(result.human_review_required,true);
});

test('Repeated evidence within one run blocks unsafe matching',async()=>{
 const first=await read('first');const second=clone(first);
 second.findings.push({...clone(second.findings[0]),id:'f100'});
 second.checklist.push({finding_id:'f100',requires_human_verification:true});
 const result=await compare([first,second],['f1']);
 assert.equal(result.risk_counts.duplicate_evidence,1);
 assert.deepEqual(result.carry_forward_review_ids,[]);
});

test('OCR extraction never silently inherits an earlier review',async()=>{
 const first=await read('first');
 first.findings[0].original.extraction_method='ocr';
 const result=await compare([first,clone(first)],['f1']);
 assert.equal(result.risk_counts.ocr_needs_review,1);
 assert.equal(result.review_marks_not_carried,1);
});

test('Checklists moved between runs cannot carry marks',async()=>{
 const first=await read('first');const later=clone(first);
 later.checklist= later.checklist.slice(1);
 const result=await compare([first,later],['f1']);
 assert.equal(result.risk_counts.checklist_membership_changed,1);
 assert.deepEqual(result.carry_forward_review_ids,[]);
});

test('Changed source hash blocks series comparison, even if quotations match',async()=>{
 const {first,second}=await fixture();
 second.documents[1].sha256='a'.repeat(64);
 await assert.rejects(compare([first,second]),StabilityImportError);
});

test('Reordered machine findings do not invent source changes',async()=>{
 const first=await read('first'),second=clone(first);
 second.findings.reverse();
 const result=await compare([first,second],['f1']);
 assert.equal(result.unstable_evidence_count,0);
 assert.deepEqual(result.carry_forward_review_ids,['f1']);
});

test('Source text change is a new source identity',async()=>{
 const first=await read('first'),later=clone(first);
 later.findings[0].original.text+=' extra text';
 const result=await compare([first,later],['f1']);
 assert.equal(result.risk_counts.intermittent_evidence,2);
 assert.equal(result.review_marks_not_carried,1);
});

test('Source page rollup has bounded page references and prioritized changes',async()=>{
 const {first,second,third}=await fixture();
 const result=await compare([first,second,third]);
 assert.ok(result.review_page_queue.length>0);
 assert.deepEqual(result.review_page_queue,[...result.review_page_queue].sort((a,b)=>
  b.max_severity-a.max_severity||b.affected_distinct_evidence-a.affected_distinct_evidence||
  a.role.localeCompare(b.role)||a.page-b.page));
 assert.ok(result.review_page_queue.every(p=>p.page>=1&&p.page<=80));
 assert.ok(result.review_page_queue.every(p=>p.source_authority_verified===false));
});

test('Safe summary never includes quotations, filenames, source-page details',async()=>{
 const {first,second}=await fixture();const result=await compare([first,second]);
 const summary=stabilitySummary(result);
 const serialized=JSON.stringify(summary);
 assert.equal(summary.official_authority_verified,false);
 assert.equal(summary.release_approved,false);
 assert.equal(serialized.includes('original.pdf'),false);
 assert.equal(serialized.includes('Deadline 13'),false);
 assert.equal('rows' in summary,false);
 assert.equal('source_documents' in summary,false);
});

test('Replayed result never leaks source quotes, even in full private JSON',async()=>{
 const {first,second,third}=await fixture();const result=await compare([first,second,third]);
 const serialized=JSON.stringify(result);
 for(const record of [first,second,third]){
  for(const finding of record.findings){
   for(const role of ['original','revised']){
    if(finding[role])assert.equal(serialized.includes(finding[role].text),false);
   }
  }
 }
 assert.equal(serialized.includes('original.pdf'),false);
});

test('Different report order changes series identity',async()=>{
 const {first,second,third}=await fixture();
 const early=await compare([first,second,third]);
 const late=await compare([third,second,first]);
 assert.notEqual(early.series_sha256,late.series_sha256);
});

test('Record counts remain internally consistent',async()=>{
 const {first,second,third}=await fixture();const result=await compare([first,second,third]);
 assert.equal(result.evidence_count,result.stable_evidence_count+result.unstable_evidence_count);
 assert.deepEqual(Object.keys(result.risk_counts),[...RISK_FLAGS]);
 for(const [flag,count] of Object.entries(result.risk_counts)){
  assert.equal(count,result.rows.filter(row=>row.flags.includes(flag)).length);
 }
 assert.equal(result.run_metrics.length,3);
 assert.equal(result.run_fingerprints.length,3);
});

test('No false release approval is derived from identical inputs',async()=>{
 const first=await read('first');
 const result=await compare([first,clone(first)],[]);
 assert.equal(result.official_authority_verified,false);
 assert.equal(result.release_approved,false);
 assert.equal(result.human_review_required,true);
});

for(const value of [null,undefined,{},[],['f1'],true,33]){
 test(`Reject unsupported series shape ${JSON.stringify(value)}`,async()=>{
  await assert.rejects(compareStability(value),StabilityImportError);
 });
}
for(const invalid of [['f1','f1'],['f99'],[3],['bad'],true,{},['f1',null]]){
 test(`Reject invalid previous review selection ${JSON.stringify(invalid)}`,async()=>{
  const first=await read('first');
  await assert.rejects(compare([first,clone(first)],invalid),StabilityImportError);
 });
}
for(const [name,field,value] of [
 ['nonexistent source','page_count',0],['role spoof','id','candidate'],
 ['bad sha','sha256','xyz'],['bool count','page_count',true],
 ['page count oversize','page_count',81],
]){
 test(`Reject malicious source metadata: ${name}`,
  expectedFailure((before,second)=>{second.documents[0][field]=value;}));
}
for(const [name,field,value] of [
 ['nonexistent quoted role','document_id','third'],['PDF filename mismatch','filename','spoof.pdf'],
 ['invalid quote page','page',99],['nonfinite coordinates','bbox',[0,0,Infinity,9]],
 ['missing quotation','text',null],['OCR masquerading as cloud method','extraction_method','remote'],
 ['authority claim','authority_verified',true],['unrecognized finding category','category','proof'],
 ['unrecognized status','status','issuer-approved'],
]){
 test(`Reject invalid source evidence: ${name}`,
  expectedFailure((before,second)=>{if(field==='authority_verified'||field==='category'||field==='status'){
   second.findings[0][field]=value;
  }else second.findings[0].original[field]=value;}));
}
for(const mutation of [
 value=>{value.official_authority_verified=true;},
 value=>{value.release_approved=true;},
 value=>{value.run_count=20;},
 value=>{value.series_sha256='0'.repeat(64);},
 value=>{value.rows[0].review_priority=0;},
 value=>{value.rows[0].source_pages[0].page=99;},
 value=>{value.review_page_queue[0].max_severity=0;},
 value=>{value.risk_counts.status_changed=99;},
 value=>{value.run_metrics[1].findings=0;},
 value=>{value.latest_review_tasks_pending=0;},
 value=>{value.carry_forward_review_ids=['f1'];},
 value=>{value.reviewer_name='forged';},
]){
 test(`Reject tampered saved assessment #${mutation.toString().slice(0,35)}`,async()=>{
  const {first,second,third,expected}=await fixture();
  const actual=await compare([first,second,third],['f1']);
  const tampered=clone(expected);mutation(tampered);
  assert.throws(()=>verifySavedStability(tampered,actual),StabilityImportError);
 });
}

test('Imported stability artifact cannot override an independent calculation',async()=>{
 const {first,second,third}=await fixture();
 const files=[first,second,third].map((item,i)=>new File([JSON.stringify(item)],`input-${i}.json`));
 const forged=await read('expected');forged.risk_counts.status_changed=100;
 const imported=new File([JSON.stringify(forged)],'false-result.json');
 await assert.rejects(importStability(files,undefined,imported),StabilityImportError);
});

test('Duplicate JSON properties in imported evidence report are rejected',async()=>{
 const before=new File(['{"documents":[],"documents":[],"findings":[]}'],'bad.json');
 const after=new File(['{}'],'other.json');
 await assert.rejects(importStability([before,after]),StabilityImportError);
});
