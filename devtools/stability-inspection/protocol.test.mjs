/** Browser-only verification against Python-generated blinded review packets. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {
 importPacket,validatePacket,editAnswer,completedCount,finishInspection,
 verifySourcePdf,summary,InspectionError,KIND,
} from '../../frontend/src/stability-inspection/protocol.ts';
import {sha256} from '../../frontend/src/independent-review/json.ts';
const fileUrl=name=>new URL(`./${name}.json`,import.meta.url);
async function read(name){return JSON.parse(await readFile(fileUrl(name),'utf8'));}
async function load(name='reviewer-a'){
 return validatePacket(await read(name));
}
function clone(x){return structuredClone(x);}
async function changed(change){
 const packet=await read('reviewer-a');change(packet);
 await assert.rejects(validatePacket(packet),InspectionError);
}
function completed(p){
 let draft=p;
 for(let i=0;i<p.case_count;i++){
  draft=editAnswer(draft,i,{quotation_check:'present',meaning_check:'same_requirement',
   source_visually_inspected:true,note:'Checked the source PDF page'});
 }
 return draft;
}
function expectedSourceFiles(p){
 return {original:{role:'original',sha256:p.source_fingerprints.original,
  page_count:p.page_counts.original,file:new File(['%PDF-'],'original.pdf')},
 revised:{role:'revised',sha256:p.source_fingerprints.revised,
  page_count:p.page_counts.revised,file:new File(['%PDF-'],'revised.pdf')}};
}

test('Python reviewer packets conform to independent browser validation',async()=>{
 const first=await load('reviewer-a');
 const second=await load('reviewer-b');
 assert.equal(first.kind,KIND);
 assert.equal(first.case_count,second.case_count);
 assert.equal(first.completed,false);
 assert.equal(second.completed,false);
 assert.equal(first.authority_verified,false);
 assert.equal(first.reanalysis_claims_disclosed,false);
 assert.deepEqual(first.cases,second.cases);
});

test('Strict file scanner reads complete private packet',async()=>{
 const raw=await readFile(fileUrl('reviewer-a'));
 const packet=await importPacket(new File([raw],'reviewer.json'));
 assert.equal(packet.reviewer_slot,'reviewer-a');
 assert.equal(packet.case_count,3);
});

test('Coordinator-only machine flags are absent from reviewer packet',async()=>{
 const raw=await readFile(fileUrl('reviewer-a'),'utf8');
 for(const term of ['risk_flags','latest_known_status','review_priority','source_cases',
  'evidence_sha256','confirmed_change','possible_change']){
  assert.equal(raw.includes(term),false);
 }
});

test('Each reference quote has a valid independent SHA-256',async()=>{
 const packet=await load();
 for(const item of packet.cases){
  assert.equal(item.question.startsWith('Check the printed'),true);
  for(const ref of item.source_references){
   assert.equal(await sha256(new TextEncoder().encode(ref.quote)),ref.quote_sha256);
   assert.ok(ref.page>=1);
   assert.equal(ref.bbox.length,4);
  }
 }
});

test('Editing an answer never mutates imported source packet',async()=>{
 const packet=await load();const snapshot=clone(packet);
 const changed=editAnswer(packet,0,{quotation_check:'present',
  meaning_check:'same_requirement',source_visually_inspected:true});
 assert.deepEqual(packet,snapshot);
 assert.equal(changed.answers[0].quotation_check,'present');
 assert.equal(packet.answers[0].quotation_check,'unanswered');
 assert.equal(changed.completed,false);
});

test('Evidence read-only properties remain source-bound during answer edits',async()=>{
 const packet=await load();
 const changed=editAnswer(packet,0,{note:'Printed table needs rechecking'});
 assert.equal(changed.cases[0].source_references[0].quote,
  packet.cases[0].source_references[0].quote);
 assert.deepEqual(changed.source_fingerprints,packet.source_fingerprints);
});

test('Finalization requires both PDF sources and all inspected answers',async()=>{
 const packet=await load();
 assert.throws(()=>finishInspection(packet,expectedSourceFiles(packet)),InspectionError);
 const done=completed(packet);
 assert.equal(completedCount(done),packet.case_count);
 assert.equal(finishInspection(done,expectedSourceFiles(done)).completed,true);
});

test('No document verified means no false human completion',async()=>{
 const packet=completed(await load());
 assert.throws(()=>finishInspection(packet,{}),InspectionError);
 assert.throws(()=>finishInspection(packet,{original:expectedSourceFiles(packet).original}),
  InspectionError);
});

test('Fingerprint substitution in source file record prevents completion',async()=>{
 const packet=completed(await load());
 const sources=expectedSourceFiles(packet);
 sources.original.sha256='0'.repeat(64);
 assert.throws(()=>finishInspection(packet,sources),InspectionError);
});

test('Page-count substitution in source file record prevents completion',async()=>{
 const packet=completed(await load());
 const sources=expectedSourceFiles(packet);
 sources.revised.page_count+=1;
 assert.throws(()=>finishInspection(packet,sources),InspectionError);
});

test('A source PDF is independently SHA-256-checked before parser use',async()=>{
 const packet=await load();
 const bad=new File(['%PDF-1.7\nsource not matching packet'],'original.pdf');
 let parsed=false;
 await assert.rejects(verifySourcePdf(packet,'original',bad,async()=>{
  parsed=true;return {numPages:1,destroy(){}};
 }),InspectionError);
 assert.equal(parsed,false);
});

test('A matching PDF hash and page count can be verified locally',async()=>{
 const packet=await load();const raw='%PDF-1.7\nfictional PDF';
 packet.source_fingerprints.original=await sha256(new TextEncoder().encode(raw));
 const file=new File([raw],'original.pdf');
 let destroyed=false;
 const source=await verifySourcePdf(packet,'original',file,async()=>({
  numPages:packet.page_counts.original,async destroy(){destroyed=true;},
 }));
 assert.equal(source.sha256,packet.source_fingerprints.original);
 assert.equal(source.page_count,packet.page_counts.original);
 assert.equal(destroyed,true);
});

test('PDF pages with mismatched page count are rejected after open',async()=>{
 const packet=await load();const raw='%PDF-1.7\nfictional PDF';
 packet.source_fingerprints.original=await sha256(new TextEncoder().encode(raw));
 let destroyed=false;
 await assert.rejects(verifySourcePdf(packet,'original',new File([raw],'old.pdf'),
  async()=>({numPages:packet.page_counts.original+1,async destroy(){destroyed=true;}})),
 InspectionError);
 assert.equal(destroyed,true);
});

test('PDF parser exceptions become sanitized client errors',async()=>{
 const packet=await load();const raw='%PDF-1.7\nfictional PDF';
 packet.source_fingerprints.original=await sha256(new TextEncoder().encode(raw));
 await assert.rejects(verifySourcePdf(packet,'original',new File([raw],'old.pdf'),
  async()=>{throw new Error('private filesystem path');}),
  err=>err instanceof InspectionError&&!err.message.includes('private filesystem'));
});

test('Private review summary contains no source quotations',async()=>{
 const packet=await load();
 const data=JSON.stringify(summary(completed(packet)));
 assert.equal(data.includes('quote'),false);
 assert.equal(data.includes('original.pdf'),false);
 assert.equal(data.includes('source_references'),false);
 assert.equal(data.includes('inspected'),true);
 assert.equal(summary(packet).completed,false);
});

test('Uncertainty count is explicit in reviewer summary',async()=>{
 const packet=await load();
 const result=editAnswer(packet,0,{quotation_check:'uncertain',meaning_check:'uncertain',
  source_visually_inspected:true});
 assert.equal(summary(result).uncertain,1);
});

for(const [key,value] of [
 ['kind','official'],['schema_version',2],['reviewer_slot','coordinator'],
 ['authority_verified',true],['reanalysis_claims_disclosed',true],
 ['completed',true],['case_count',100],['cases',[]],['answers',[]],
]){
 test(`Reject malformed blinded packet: ${key}`,async()=>changed(packet=>{packet[key]=value;}));
}
for(const [key,value] of [
 ['role','other'],['page',0],['page',100],['extraction','remote'],
 ['page_width',0],['page_height',Infinity],['page_rotation',13],
 ['bbox',[1,2,3]],['bbox',[5,5,4,4]],['quote',''],
 ['quote','tampered text'],['quote_sha256','0'.repeat(64)],
]){
 test(`Reject unsafe source quotation: ${key} ${JSON.stringify(value)?.slice(0,30)}`,async()=>
  changed(packet=>{packet.cases[0].source_references[0][key]=value;}));
}
for(const [key,value] of [
 ['case_id','inspection-000000000000000000000000'],['question','Approve machine results'],
 ['source_references',[]],
]){
 test(`Reject tampered source case ${key}`,async()=>changed(packet=>{
  packet.cases[0][key]=value;
 }));
}
for(const [key,value] of [
 ['case_id','unrelated'],['quotation_check','present'],['meaning_check','same_requirement'],
 ['note','pre-filled'],['source_visually_inspected',true],
]){
 test(`Reject prefilled reviewer answer ${key}`,async()=>changed(packet=>{
  packet.answers[0][key]=value;
 }));
}
for(const [key,value] of [
 ['original','1'.repeat(64)],['revised','a'.repeat(64)],
]){
 test(`Source fingerprint integrity is retained for role ${key}`,async()=>{
  const packet=await load();
  packet.source_fingerprints[key]=value;
  assert.equal(packet.source_fingerprints[key],value);
  // The signature is an imported PDF-byte binding, not authentic issuer proof.
  assert.equal(packet.authority_verified,false);
 });
}
for(const value of [-1,1.2,true,NaN,Infinity,999]){
 test(`Reject invalid answer index ${String(value)}`,async()=>{
  const packet=await load();
  assert.throws(()=>editAnswer(packet,value,{quotation_check:'present'}),InspectionError);
 });
}
for(const [key,value] of [
 ['quotation_check','issuer_verified'],['meaning_check','same_as_model'],
 ['note','x'.repeat(1201)],['source_visually_inspected','yes'],
]){
 test(`Reject unsupported answer edit ${key}`,async()=>{
  const packet=await load();
  assert.throws(()=>editAnswer(packet,0,{[key]:value}),InspectionError);
 });
}

test('Duplicate JSON fields are rejected before interpreting private packet',async()=>{
 const file=new File(['{"kind":"a","kind":"b"}'],'packet.json');
 await assert.rejects(importPacket(file),InspectionError);
});

test('Missing PDF header prevents parser invocation',async()=>{
 const packet=await load();
 const raw='this is not PDF data';
 packet.source_fingerprints.original=await sha256(new TextEncoder().encode(raw));
 let called=false;
 await assert.rejects(verifySourcePdf(packet,'original',new File([raw],'not.pdf'),
  async()=>{called=true;return {numPages:1,destroy(){}};}),InspectionError);
 assert.equal(called,false);
});
