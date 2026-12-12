/** Python-generated source-location proposals replayed independently by Node. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {
 validateLocatorExport, importLocatorExport, verifyLocatorPdf,
 locatorSummary, matchingProposals,
} from '../../frontend/src/quote-locator/locator.ts';

const path=new URL('./location-review.json',import.meta.url);
const originalPdf=new URL('./original.pdf',import.meta.url);
const revisedPdf=new URL('./revised.pdf',import.meta.url);
const load=async()=>JSON.parse(await readFile(path,'utf-8'));
async function tamper(edit){const data=await load();edit(data);
 assert.throws(()=>validateLocatorExport(data));}
async function pdf(role){const raw=await readFile(role==='original'?originalPdf:revisedPdf);
 return new File([raw],`${role}.pdf`,{type:'application/pdf'});}

test('Python-generated 12-quote fixture passes independent schema audit',async()=>{
 const report=validateLocatorExport(await load());
 assert.equal(report.reference_count,12);
 assert.equal(report.proposals.length,12);
 assert.equal(report.release_approved,false);
 assert.equal(report.source_evidence_replaced,false);
 assert.equal(report.issuer_authenticated,false);
 assert.equal(report.source_roles.original.inspected_reference_count,6);
 assert.equal(report.source_roles.revised.inspected_reference_count,6);
});
test('imports file through strict JSON parser and checks duplicate keys',async()=>{
 const file=new File([await readFile(path)],'location-review.json');
 assert.equal((await importLocatorExport(file)).reference_count,12);
 await assert.rejects(()=>importLocatorExport(new File(['{"x":1,"x":2}'],'ambiguous.json')));
});
test('exact original and revised synthetic PDF byte hashes are checked',async()=>{
 const review=validateLocatorExport(await load());
 for(const role of ['original','revised']){
  const source=await verifyLocatorPdf(review,role,await pdf(role));
  assert.equal(source.role,role);
  assert.equal(source.sha256,review.source_fingerprints[role]);
  assert.equal(source.pageCountVerified,false);
 }
});
test('swapping original and revised PDF bytes is rejected',async()=>{
 const review=validateLocatorExport(await load());
 const swapped=await pdf('revised');
 await assert.rejects(()=>verifyLocatorPdf(review,'original',swapped),
  /fingerprint differs/);
});
test('editing otherwise valid PDF bytes invalidates its fingerprint',async()=>{
 const review=validateLocatorExport(await load());
 const before=await readFile(originalPdf);
 const changed=new File([before,'padding'],'original.pdf');
 await assert.rejects(()=>verifyLocatorPdf(review,'original',changed));
});
test('non-PDF files cannot be used as sources',async()=>{
 const review=validateLocatorExport(await load());
 await assert.rejects(()=>verifyLocatorPdf(review,'original',new File(['plain text'],'original.pdf')));
});
test('private summary omits original quote text, candidate text and local paths',async()=>{
 const summary=locatorSummary(validateLocatorExport(await load()));
 const text=JSON.stringify(summary);
 assert.equal(text.includes('Fictional original'),false);
 assert.equal(text.includes('reference_id'),false);
 assert.equal(text.includes('potential_locations'),false);
 assert.equal(summary.release_approved,false);
 assert.equal(summary.manual_source_review_required,true);
});
test('filter source role and status without source disclosure',async()=>{
 const report=validateLocatorExport(await load());
 assert.equal(matchingProposals(report,{role:'original'}).length,6);
 assert.equal(matchingProposals(report,{role:'revised'}).length,6);
 assert.equal(matchingProposals(report,{status:'native_candidate_locations'}).length,12);
 assert.equal(matchingProposals(report,{status:'no_native_candidate'}).length,0);
});
test('search exact reference prefix and candidate score',async()=>{
 const report=validateLocatorExport(await load());
 const row=report.proposals[0];
 assert.ok(matchingProposals(report,{query:row.reference_id}).some(p=>p.reference_id===row.reference_id));
 assert.equal(matchingProposals(report,{minScore:1.01}).length,0);
 assert.equal(matchingProposals(report,{page:2}).length,4);
});
for(const [field,value] of [
 ['kind','other'],['schema_version',true],['source_fingerprints',null],
 ['reference_count',1],['skipped_by_budget',-1],['candidate_count',1000],
 ['truncated_source_pages',-1],['issuer_authenticated',true],
 ['source_evidence_replaced',true],['release_approved',true],
 ['source_roles',null],['proposals',null],['limitations',[]],
])test(`rejects export envelope tampering: ${field}`,async()=>{
 await tamper(root=>{root[field]=value;});
});
for(const [field,value] of [
 ['kind','not-a-locator'],['schema_version',false],['source_role','revised'],
 ['source_sha256','bad'],['source_page_count',0],
 ['inspected_reference_count',20],['truncated_page_count',-1],
 ['native_source_authority_verified',true],['original_evidence_modified',true],
 ['release_approved',true],['proposals',[]],
])test(`rejects nested source verification tampering: ${field}`,async()=>{
 await tamper(root=>{root.source_roles.original[field]=value;});
});
for(const [field,value] of [
 ['reference_id','fake-id'],['quote_sha256','bad'],['document_role','revised'],
 ['reported_page',99],['reported_bbox',[2,1,1,2]],['original_extraction','ocr'],
 ['status','officially_verified'],['native_page_limit_reached',1],
 ['human_visual_verification_required',false],['authority_verified',true],
 ['potential_locations',[1]],
])test(`rejects quotation citation tampering: ${field}`,async()=>{
 await tamper(root=>{root.source_roles.original.proposals[0][field]=value;});
});
for(const [field,value] of [
 ['reference_id','wrong'],['original_source_role','revised'],['claimed_page',5],
 ['suggested_page',99],['suggested_bbox',[20,10,1,5]],
 ['candidate_quote_sha256','abc'],['token_overlap',NaN],
 ['token_order_score',-1],['combined_score',.2],['page_distance',3],
 ['candidate_extraction','ocr'],['human_visual_verification_required',false],
 ['issuer_authority_verified',true],['evidence_auto_corrected',true],
])test(`rejects candidate-location tampering: ${field}`,async()=>{
 await tamper(root=>{root.source_roles.original.proposals[0].potential_locations[0][field]=value;});
});
test('cannot change count of combined status without changing actual findings',async()=>{
 await tamper(root=>{root.proposal_status_counts.native_candidate_locations++;});
});
test('cannot omit any combined source quotation',async()=>{
 await tamper(root=>{root.proposals.pop();});
});
test('cannot add fake quote from another role to combined list',async()=>{
 await tamper(root=>{root.proposals[0]=structuredClone(root.proposals.at(-1));});
});
test('cannot duplicate quote ID inside one role',async()=>{
 await tamper(root=>{root.source_roles.original.proposals[1].reference_id=
  root.source_roles.original.proposals[0].reference_id;});
});
test('cannot change candidate ordering after source extraction',async()=>{
 const root=await load();
 const rows=root.source_roles.original.proposals[0].potential_locations;
 if(rows.length<2)return;
 const copy=structuredClone(root);copy.source_roles.original.proposals[0].potential_locations.reverse();
 assert.throws(()=>validateLocatorExport(copy));
});
test('rejects missing authority limitations even with valid digest',async()=>{
 await tamper(root=>{root.limitations=[];});
});
for(const [value,label] of [[-1,'negative'],[null,'null'],[1.5,'fractional'],
 [true,'boolean'],[1000,'oversized'],['2','string']]){
 test(`rejects invalid source page count ${label}`,async()=>{
  await tamper(root=>{root.source_roles.original.source_page_count=value;});
 });
}
