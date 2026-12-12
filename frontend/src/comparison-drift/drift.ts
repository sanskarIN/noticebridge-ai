/** Independent browser replay of source-bound comparison drift.
 *
 * Import two private comparison exports from the same exact PDF bytes. The
 * source fingerprint and source quotations, *not* ephemeral finding IDs,
 * decide whether earlier human checklist decisions can carry forward.
 *
 * Nothing is uploaded or written to localStorage. These are consistency
 * checks against saved JSON, NOT issuer authentication or PDF-byte replay.
 */
import {loadJsonFile,sha256,ReviewJsonError} from '../independent-review/json.ts';

export const KIND='noticebridge-private-comparison-drift';
const CATEGORIES=['deadline','exam_date','correction_window','eligibility','fee','vacancy','time','instruction','general'] as const;
const VALUE_KINDS=['date','amount','time','percentage','age','count','qualification','experience','modality'] as const;
const STATUSES=['confirmed_change','possible_change','contradiction','missing_information'] as const;
const METHODS=['deterministic','semantic_proposal','explicit_amendment'] as const;
const COVERAGES=['all_pages_have_text','partial','inconclusive'] as const;
const ASSISTANCE=['not_requested','no_candidates','unavailable','no_verified_pairs',
 'proposals_added'] as const;
export type Role='original'|'revised';
export type Status=typeof STATUSES[number];
export type Category=typeof CATEGORIES[number];
export type Method=typeof METHODS[number];
export type Disposition='new_evidence'|'removed_evidence'|'ambiguous_duplicate_evidence'|
 'changed_machine_conclusion'|'unchanged_evidence_and_conclusion';
export type SourceDocument={role:Role;sha256:string;page_count:number};
export type SourcePage={role:Role;page:number;extraction:'native'|'ocr'};
export type DriftRow={evidence_sha256:string;disposition:Disposition;
 baseline_ids:string[];candidate_ids:string[];baseline_statuses:Status[];
 candidate_statuses:Status[];baseline_methods:Method[];candidate_methods:Method[];
 source_pages:SourcePage[];human_review_required:true;source_authority_verified:false};
export type DriftAudit={kind:typeof KIND;schema_version:1;source_documents:SourceDocument[];
 comparison_sha256:string;baseline_findings:number;candidate_findings:number;
 counts:Record<Disposition,number>;
 coverage:{baseline:string;candidate:string;changed:boolean};
 semantic_assistance:{baseline:string;candidate:string;changed:boolean};
 warnings_changed:boolean;changes:DriftRow[];carry_forward_review_ids:string[];
 previously_reviewed_count:number;review_marks_not_carried:number;
 candidate_review_tasks_pending:number;human_review_required:boolean;
 official_authority_verified:false;release_approved:false;limitations:string[]};
export type SafeDriftSummary={kind:string;comparison_sha256:string;
 baseline_findings:number;candidate_findings:number;counts:Record<Disposition,number>;
 review_marks_not_carried:number;candidate_review_tasks_pending:number;
 human_review_required:boolean;official_authority_verified:false};
export class DriftImportError extends Error{
 constructor(message:string){super(message);this.name='DriftImportError';}
}
type RecordValue=Record<string,unknown>;
function fail(message:string):never{throw new DriftImportError(message);}
function obj(value:unknown,label:string):RecordValue{
 if(!value||typeof value!=='object'||Array.isArray(value))fail(`${label} must be an object`);
 return value as RecordValue;
}
function arr(value:unknown,label:string,max:number):unknown[]{
 if(!Array.isArray(value)||value.length>max)fail(`${label} exceeds its budget`);
 return value;
}
function text(value:unknown,label:string,max=8000):string{
 if(typeof value!=='string'||!value.length||value.length>max||
  /[\u0000-\u0008\u000B\u000C\u000E-\u001F]/u.test(value)){
  fail(`Unsupported ${label} text`);
 }
 return value;
}
function number(value:unknown,label:string,min=-100000):number{
 if(typeof value!=='number'||!Number.isFinite(value)||value<min||value>100000){
  fail(`Unsupported ${label} number`);
 }
 return value;
}
function integer(value:unknown,label:string,min:number,max:number):number{
 if(typeof value!=='number'||!Number.isSafeInteger(value)||value<min||value>max){
  fail(`${label} is outside the supported range`);
 }
 return value;
}
function known<T extends string>(value:unknown,allowed:readonly T[],label:string):T{
 if(typeof value!=='string'||!allowed.includes(value as T)){
  fail(`Unsupported ${label}`);
 }
 return value as T;
}
function fields(value:unknown,required:string[],label:string):RecordValue{
 const row=obj(value,label);
 if(Object.keys(row).length!==required.length||required.some(key=>!(key in row))){
  fail(`${label} has noncanonical fields`);
 }
 return row;
}
function literal(value:unknown,expected:unknown,label:string):void{
 if(value!==expected)fail(`${label} differs from supported protocol`);
}
function recordString(value:unknown):string{
 if(typeof value!=='string'||!/^([a-f0-9]{64})$/u.test(value)){
  fail('Invalid 64-character source fingerprint');
 }
 return value;
}
function bytes(value:string):Uint8Array{return new TextEncoder().encode(value);}
async function digest(value:string):Promise<string>{return sha256(bytes(value));}

/** Strict, minimal Python JSON serializer for selected source-linked objects.
 * The standalone drift protocol deliberately normalizes PDF numeric geometry
 * with Python's float(...) before hashing. An integral PDF coordinate becomes
 * `70.0` rather than JavaScript's `70`; page numbers remain JSON integers.
 * This function is not a general Python pickle/JSON compatibility shim.
 */
function pythonWire(value:unknown,key?:string):string{
 if(value===null)return 'null';
 if(typeof value==='string')return JSON.stringify(value);
 if(typeof value==='boolean')return value?'true':'false';
 if(typeof value==='number'){
  if(!Number.isFinite(value)||Object.is(value,-0)){
   if(Object.is(value,-0))return key==='bbox'||key==='page_width'||key==='page_height'?'-0.0':'0';
   fail('Unsupported nonfinite number in canonical evidence');
  }
  const repr=JSON.stringify(value);
  if((key==='bbox'||key==='page_width'||key==='page_height')&&Number.isInteger(value)){
   return `${repr}.0`;
  }
  return repr;
 }
 if(Array.isArray(value))return `[${value.map(item=>pythonWire(item,key)).join(',')}]`;
 if(typeof value==='object'&&value){
  const r=value as RecordValue;
  return `{${Object.keys(r).sort().map(k=>`${JSON.stringify(k)}:${pythonWire(r[k],k)}`).join(',')}}`;
 }
 return fail('Unsupported canonical source type');
}
export async function canonicalDigest(value:unknown):Promise<string>{return digest(pythonWire(value));}

function documents(report:RecordValue):SourceDocument[]{
 return arr(report.documents,'Document source roles',2).map((entry,index)=>{
  const r=obj(entry,'Source document');const role:Role=index===0?'original':'revised';
  literal(r.id,role,'Source document role');
  recordString(r.sha256);
  text(r.filename,'Filename',200);
  integer(r.page_count,'PDF page count',1,80);
  return {role,sha256:r.sha256 as string,page_count:r.page_count as number};
 });
}
function checkDocumentPair(report:RecordValue):SourceDocument[]{
 const d=documents(report);
 if(d.length!==2||d[0]?.role!=='original'||d[1]?.role!=='revised'){
  fail('Original and revised PDF source roles are required');
 }
 return d;
}
function evidence(raw:unknown,report:RecordValue,docs:SourceDocument[]):RecordValue{
 const r=obj(raw,'PDF quotation');
 const role=known(r.document_id,['original','revised'] as const,'evidence role');
 const doc=docs.find(item=>item.role===role);
 if(!doc)fail('PDF role not found');
 const rawDocs=arr(report.documents,'Document sources',2).map(x=>obj(x,'PDF source'));
 literal(r.filename,rawDocs[role==='original'?0:1].filename,'Evidence filename');
 const page=integer(r.page,'Evidence page',1,doc.page_count);
 const extraction=known(r.extraction_method,['native','ocr'] as const,'extraction method');
 const rotation=integer(r.page_rotation,'PDF rotation',0,270);
 if(![0,90,180,270].includes(rotation))fail('Unsupported PDF page rotation');
 const width=number(r.page_width,'PDF width',0.001),height=number(r.page_height,'PDF height',0.001);
 const box=arr(r.bbox,'PDF coordinates',4);
 if(box.length!==4)fail('PDF bounding box must have four coordinates');
 const coords=box.map(c=>number(c,'PDF bounding box point'));
 if(coords[0]>=coords[2]||coords[1]>=coords[3]){
  fail('Evidence rectangle is inverted');
 }
 const bx=rotation%180===0?width:height,by=rotation%180===0?height:width;
 if(coords[0]<-2||coords[1]<-2||coords[2]>bx+2||coords[3]>by+2){
  fail('PDF quotation coordinates are outside source page');
 }
 return {role,page,quote_sha256:null,bbox:coords,extraction,
  page_width:width,page_height:height,page_rotation:rotation,
  quote_text:text(r.text,'PDF quotation')};
}
function fieldChanges(value:unknown):RecordValue[]{
 return arr(value,'Parsed value deltas',8).map(change=>{
  const r=obj(change,'Parsed value delta');
  const kind=known(r.kind,VALUE_KINDS,'value kind');
  const outcome=known(r.outcome,['changed','same_value','uncertain'] as const,'value outcome');
  return {kind,outcome,original:r.original,revised:r.revised};
 });
}
async function normalizedFieldChanges(value:unknown):Promise<unknown[]>{
 const changes=fieldChanges(value);
 const result=[];
 for(const item of changes){
  const parts=[];
  for(const role of ['original','revised'] as const){
   const part=obj(item[role],'Parsed field value');
   const partKind=known(part.kind,VALUE_KINDS,'parsed token kind');
   if(partKind!==item.kind)fail('Parsed token kind differs from field comparison');
   const original=text(part.raw,'Raw parsed token',1000);
   const canonical=part.canonical;
   if(canonical!==null&&canonical!==undefined&&
       (typeof canonical!=='string'||canonical.length>1000)){
    fail('Invalid canonical value token');
   }
   const confidence=known(part.confidence,['parsed','ambiguous','invalid'] as const,
    'parsed value certainty');
   parts.push({raw_sha256:await digest(original),
    canonical:canonical===undefined?null:canonical,confidence});
  }
  result.push({kind:item.kind,outcome:item.outcome,original:parts[0],revised:parts[1]});
 }
 return result;
}
export type FindingRow={id:string;status:Status;category:Category;method:Method;
 evidence_sha256:string;conclusion_sha256:string;field_count:number;
 source_pages:SourcePage[];ocr_citation_count:number};
export type ReportView={documents:SourceDocument[];findings:FindingRow[];
 checklist_ids:string[];coverage:string;semantic_assistance:string;warning_digests:string[]};
export async function normalizeReport(value:unknown):Promise<ReportView>{
 const report=obj(value,'Comparison report');
 const docs=checkDocumentPair(report);
 const items=arr(report.findings,'Comparison findings',5000);
 const entries:FindingRow[]=[];
 const used=new Set<string>();
 for(const item of items){
  const row=obj(item,'Comparison finding');
  const id=text(row.id,'Finding ID',30);
  if(!/^(f|ai)[1-9][0-9]{0,6}$/u.test(id)||used.has(id)){
   fail('Invalid or duplicate finding identifier');
  }
  used.add(id);
  const status=known(row.status,STATUSES,'finding status');
  const category=known(row.category,CATEGORIES,'finding category');
  const method=known(row.match_method??'deterministic',METHODS,'match method');
  literal(row.authority_verified??false,false,'Issuer verification');
  const refs:RecordValue[]=[];
  for(const role of ['original','revised'] as const){
   if(row[role]!==null&&row[role]!==undefined){
    const source=evidence(row[role],report,docs);
    literal(source.role,role,'Source role');
    refs.push(source);
   }
  }
  for(const source of arr(row.supporting_evidence??[],'Supporting evidence',12)){
   refs.push(evidence(source,report,docs));
  }
  if(refs.length===0)fail('Finding must reference at least one PDF quotation');
  if(status==='confirmed_change'&&(!refs.some(r=>r.role==='original')||
    !refs.some(r=>r.role==='revised'))){
   fail('Confirmed change must quote both PDF roles');
  }
  if(method==='semantic_proposal'&&status!=='possible_change'){
   fail('AI proposal cannot certify a machine finding');
  }
  const sourceRefs:RecordValue[]=[];
  for(const source of refs){
   const {quote_text,...other}=source;
   sourceRefs.push({...other,quote_sha256:await digest(quote_text as string)});
  }
  const values=await normalizedFieldChanges(row.field_changes??[]);
  entries.push({id,status,category,method,
   evidence_sha256:await canonicalDigest({category,evidence:sourceRefs}),
   conclusion_sha256:await canonicalDigest({status,method,field_changes:values}),
   field_count:values.length,
   source_pages:sourceRefs.map(ref=>({role:ref.role as Role,page:ref.page as number,
    extraction:ref.extraction as 'native'|'ocr'})),
   ocr_citation_count:sourceRefs.filter(ref=>ref.extraction==='ocr').length});
 }
 const checklist=arr(report.checklist??[],'Review checklist',5000);
 const checklistIds=checklist.map(item=>{
  const row=obj(item,'Review task');
  const id=text(row.finding_id,'Checklist finding ID',30);
  if(!used.has(id))fail('Review task references a missing finding');
  literal(row.requires_human_verification??true,true,'Human review status');
  return id;
 });
 if(new Set(checklistIds).size!==checklistIds.length){
  fail('Duplicate checklist IDs in comparison');
 }
 const coverage=known(report.text_coverage??'inconclusive',COVERAGES,'text coverage');
 const semantic=known(report.semantic_assistance??'not_requested',ASSISTANCE,
  'semantic assistance mode');
 const warnings=arr(report.warnings??[],'Source warnings',2048);
 const digests=[];
 for(const warning of warnings){
  const message=text(warning,'Extraction warning',700);
  digests.push(await digest(message));
 }
 digests.sort();
 return {documents:docs,findings:entries,checklist_ids:checklistIds,
  coverage,semantic_assistance:semantic,warning_digests:digests};
}
function countKeys():Record<Disposition,number>{
 return {new_evidence:0,removed_evidence:0,ambiguous_duplicate_evidence:0,
  changed_machine_conclusion:0,unchanged_evidence_and_conclusion:0};
}
function sourceEqual(a:SourceDocument[],b:SourceDocument[]):boolean{
 return a.length===b.length&&a.every((item,i)=>item.role===b[i].role&&
  item.sha256===b[i].sha256&&item.page_count===b[i].page_count);
}
function reviewed(value:unknown,valid:Set<string>):Set<string>{
 if(value===undefined||value===null)return new Set();
 const items=arr(value,'Earlier review selections',5000);
 const ids=new Set<string>();
 for(const entry of items){
  const id=text(entry,'Review identity',30);
  if(!/^(f|ai)[1-9][0-9]{0,6}$/u.test(id)||ids.has(id)||!valid.has(id)){
   fail('Review mark contains duplicate or unknown evidence identity');
  }
  ids.add(id);
 }
 return ids;
}
function sameArray<T>(a:T[],b:T[]):boolean{
 return a.length===b.length&&a.every((value,index)=>value===b[index]);
}
/** Independent cross-language reconstruction rather than trust in an import. */
export async function compareReports(old:ReportView,next:ReportView,
 reviewedPrevious?:unknown):Promise<DriftAudit>{
 if(!sourceEqual(old.documents,next.documents)){
  fail('Comparison reports use different PDF bytes or page counts');
 }
 const reviewedIds=reviewed(reviewedPrevious,new Set(old.findings.map(f=>f.id)));
 const grouped=(items:FindingRow[])=>{
  const map=new Map<string,FindingRow[]>();
  for(const item of items){
   const bucket=map.get(item.evidence_sha256)??[];
   bucket.push(item);map.set(item.evidence_sha256,bucket);
  }
  return map;
 };
 const before=grouped(old.findings),after=grouped(next.findings);
 const hashes=[...new Set([...before.keys(),...after.keys()])].sort();
 if(hashes.length>10000)fail('Too many independent evidence identities');
 const counts=countKeys();const changes:DriftRow[]=[];
 const carry:string[]=[];
 for(const hash of hashes){
  const first=before.get(hash)??[],second=after.get(hash)??[];
  let disposition:Disposition;
  if(first.length>1||second.length>1)disposition='ambiguous_duplicate_evidence';
  else if(!first.length)disposition='new_evidence';
  else if(!second.length)disposition='removed_evidence';
  else if(first[0].conclusion_sha256===second[0].conclusion_sha256){
   disposition='unchanged_evidence_and_conclusion';
  }else disposition='changed_machine_conclusion';
  counts[disposition]+=1;
  if(disposition==='unchanged_evidence_and_conclusion'){
   if(reviewedIds.has(first[0].id)&&old.checklist_ids.includes(first[0].id)&&
      next.checklist_ids.includes(second[0].id))carry.push(second[0].id);
  }else{
   changes.push({evidence_sha256:hash,disposition,
    baseline_ids:first.map(item=>item.id),candidate_ids:second.map(item=>item.id),
    baseline_statuses:first.map(item=>item.status),
    candidate_statuses:second.map(item=>item.status),
    baseline_methods:first.map(item=>item.method),
    candidate_methods:second.map(item=>item.method),
    source_pages:[...(second[0]??first[0]).source_pages],
    human_review_required:true,source_authority_verified:false});
  }
 }
 carry.sort();
 const carryIds=[...new Set(carry)].sort();
 const coverageChanged=old.coverage!==next.coverage;
 const semanticChanged=old.semantic_assistance!==next.semantic_assistance;
 const warningChanged=!sameArray(old.warning_digests,next.warning_digests);
 const comparison_sha256=await canonicalDigest({
  source_documents:old.documents,baseline:old.findings,candidate:next.findings,
  old_coverage:old.coverage,new_coverage:next.coverage,
  old_warnings:old.warning_digests,new_warnings:next.warning_digests});
 const candidatePending=next.checklist_ids.filter(id=>!carryIds.includes(id)).length;
 const notCarried=reviewedIds.size-carryIds.length;
 return {kind:KIND,schema_version:1,source_documents:old.documents,
  comparison_sha256,baseline_findings:old.findings.length,
  candidate_findings:next.findings.length,counts,
  coverage:{baseline:old.coverage,candidate:next.coverage,changed:coverageChanged},
  semantic_assistance:{baseline:old.semantic_assistance,
   candidate:next.semantic_assistance,changed:semanticChanged},
  warnings_changed:warningChanged,changes,carry_forward_review_ids:carryIds,
  previously_reviewed_count:reviewedIds.size,review_marks_not_carried:notCarried,
  candidate_review_tasks_pending:candidatePending,
  human_review_required:Boolean(changes.length||candidatePending||
   coverageChanged||warningChanged||semanticChanged),
  official_authority_verified:false,release_approved:false,
  limitations:[
   'A stable evidence digest does not authenticate issuer identity.',
   'Only identical source bytes, quotations, positions and machine conclusions can retain a human review mark.',
   'A changed or omitted finding may reflect extraction or matcher behavior; it does not prove a real notice change.',
   'The input reports were not re-extracted from source PDF bytes here.',
  ]};
}
export function safeSummary(audit:DriftAudit):SafeDriftSummary{
 return {kind:audit.kind,comparison_sha256:audit.comparison_sha256,
  baseline_findings:audit.baseline_findings,candidate_findings:audit.candidate_findings,
  counts:{...audit.counts},review_marks_not_carried:audit.review_marks_not_carried,
  candidate_review_tasks_pending:audit.candidate_review_tasks_pending,
  human_review_required:audit.human_review_required,official_authority_verified:false};
}
export async function importComparisonDrift(before:File,after:File,
 selection?:File):Promise<{audit:DriftAudit;old:ReportView;next:ReportView}>{
 if(before===after)fail('Choose two explicit comparison files for a review');
 let first:unknown,second:unknown,marks:unknown;
 try{
  [first,second]=await Promise.all([loadJsonFile(before,64*1024*1024),
   loadJsonFile(after,64*1024*1024)]);
  if(selection){
   const parsed=await loadJsonFile(selection,512*1024);
   const value=parsed.value;
   marks=Array.isArray(value)?value:fields(value,['review'],'Review selection').review;
  }
 }catch(cause){
  if(cause instanceof ReviewJsonError){
   fail('Comparison JSON is malformed, ambiguous, or exceeds resource limits');
  }
  throw cause;
 }
 const old=await normalizeReport((first as {value:unknown}).value);
 const next=await normalizeReport((second as {value:unknown}).value);
 const audit=await compareReports(old,next,marks);
 return {audit,old,next};
}
export function verifyImportedDrift(value:unknown,computed:DriftAudit):void{
 const incoming=obj(value,'Saved drift artifact');
 literal(incoming.kind,KIND,'Drift protocol kind');
 literal(incoming.schema_version,1,'Drift schema version');
 literal(incoming.official_authority_verified,false,'Issuer authority');
 literal(incoming.release_approved,false,'Release approval');
 // The imported audit must match every recomputed field, not merely a
 // familiar source SHA or a claimed count. JSON order is irrelevant here.
 if(pythonWire(incoming)!==pythonWire(computed)){
  fail('Saved drift audit differs from independently replayed comparisons');
 }
}
