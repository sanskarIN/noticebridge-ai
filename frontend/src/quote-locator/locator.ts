/** Offline, source-bound PDF quotation location proposals.
 *
 * The Python worker returns only digests, PDF page coordinates, and lexical
 * similarity. A candidate is not a verified correction: it may be an older
 * date, a different table cell, or a repeated requirement. The original
 * source report must never be overwritten from this browser workflow.
 */
import {loadJsonFile,sha256} from '../independent-review/json.ts';

export type Role='original'|'revised';
export type LocatorStatus='native_candidate_locations'|'no_native_candidate'|
 'manual_ocr_location_review';
export type Box=[number,number,number,number];
export type Candidate={reference_id:string;original_source_role:Role;claimed_page:number;
 suggested_page:number;suggested_bbox:Box;candidate_quote_sha256:string;
 token_overlap:number;token_order_score:number;combined_score:number;
 page_distance:number;candidate_extraction:'native';
 human_visual_verification_required:true;issuer_authority_verified:false;
 evidence_auto_corrected:false};
export type Proposal={reference_id:string;quote_sha256:string;document_role:Role;
 reported_page:number;reported_bbox:Box;original_extraction:'native'|'ocr';
 status:LocatorStatus;potential_locations:Candidate[];
 native_page_limit_reached:boolean;
 human_visual_verification_required:true;authority_verified:false};
export type SourceReview={kind:'noticebridge-native-quotation-location-proposals';
 schema_version:1;source_role:Role;source_sha256:string;source_page_count:number;
 inspected_reference_count:number;truncated_page_count:number;proposals:Proposal[];
 native_source_authority_verified:false;original_evidence_modified:false;
 release_approved:false};
export type LocatorExport={kind:'noticebridge-private-evidence-location-review';
 schema_version:1;source_fingerprints:Record<Role,string>;
 reference_count:number;skipped_by_budget:number;
 proposal_status_counts:Record<LocatorStatus,number>;candidate_count:number;
 truncated_source_pages:number;source_roles:Record<Role,SourceReview>;
 proposals:Proposal[];issuer_authenticated:false;source_evidence_replaced:false;
 release_approved:false;limitations:string[]};
export class LocatorError extends Error{
 constructor(message:string){super(message);this.name='LocatorError';}
}
const HEX=/^[a-f0-9]{64}$/u;
const REFERENCE=/^quote-[a-f0-9]{24}$/u;
const ROLES:Role[]=['original','revised'];
const STATUS:LocatorStatus[]=['native_candidate_locations','no_native_candidate',
 'manual_ocr_location_review'];
const MAX_FILE_BYTES=4*1024*1024;
const MAX_PDF_BYTES=10*1024*1024;
const MAX_CANDIDATES=5;
const MAX_REFERENCES=900;
const MIN_SCORE=0.57;
const ROOT_FIELDS=['kind','schema_version','source_fingerprints',
 'reference_count','skipped_by_budget','proposal_status_counts','candidate_count',
 'truncated_source_pages','source_roles','proposals',
 'issuer_authenticated','source_evidence_replaced','release_approved','limitations'];
const SOURCE_FIELDS=['kind','schema_version','source_role','source_sha256',
 'source_page_count','inspected_reference_count','truncated_page_count',
 'proposals','native_source_authority_verified','original_evidence_modified','release_approved'];
const PROPOSAL_FIELDS=['reference_id','quote_sha256','document_role','reported_page',
 'reported_bbox','original_extraction','status','potential_locations',
 'native_page_limit_reached','human_visual_verification_required','authority_verified'];
const CANDIDATE_FIELDS=['reference_id','original_source_role','claimed_page',
 'suggested_page','suggested_bbox','candidate_quote_sha256','token_overlap',
 'token_order_score','combined_score','page_distance','candidate_extraction',
 'human_visual_verification_required','issuer_authority_verified','evidence_auto_corrected'];
function need(test:unknown,message:string):asserts test{
 if(!test)throw new LocatorError(message);
}
function object(value:unknown,message:string):Record<string,unknown>{
 need(value!==null && typeof value==='object' && !Array.isArray(value),message);
 return value as Record<string,unknown>;
}
function exact(value:unknown,fields:readonly string[],label:string):Record<string,unknown>{
 const record=object(value,`Invalid ${label} object`);
 need(Object.keys(record).length===fields.length &&
  fields.every(field=>Object.prototype.hasOwnProperty.call(record,field)),
  `Unexpected or missing ${label} fields`);
 return record;
}
function hash(value:unknown,label:string):asserts value is string{
 need(typeof value==='string' && HEX.test(value),`Invalid ${label} fingerprint`);
}
function page(value:unknown,max:number,label:string):asserts value is number{
 need(typeof value==='number' && Number.isInteger(value) &&
  value>=1 && value<=max,`Invalid ${label} PDF page`);
}
function count(value:unknown,max:number,label:string):asserts value is number{
 need(typeof value==='number' && Number.isSafeInteger(value) &&
  value>=0 && value<=max,`Invalid ${label} count`);
}
function box(value:unknown,label:string):asserts value is Box{
 need(Array.isArray(value)&&value.length===4&&
  value.every(n=>typeof n==='number'&&Number.isFinite(n))&&
  value[0]<value[2]&&value[1]<value[3]&&
  value[0]>=-2&&value[1]>=-2&&value[2]<=100002&&value[3]<=100002,
  `Invalid ${label} PDF coordinates`);
}
function score(value:unknown,label:string):asserts value is number{
 need(typeof value==='number'&&Number.isFinite(value)&&value>=0&&value<=1,
  `Invalid ${label} similarity`);
}
function candidate(value:unknown,source:Proposal,maxPage:number):Candidate{
 const item=exact(value,CANDIDATE_FIELDS,'candidate location');
 need(item.reference_id===source.reference_id &&
  item.original_source_role===source.document_role &&
  item.claimed_page===source.reported_page && item.candidate_extraction==='native',
  'Candidate changed source role or quoted evidence');
 page(item.suggested_page,maxPage,'candidate');
 count(item.page_distance,2,'candidate page distance');
 need(Math.abs((item.suggested_page as number)-source.reported_page)===item.page_distance,
  'Candidate reported incorrect page distance');
 box(item.suggested_bbox,'suggested source');
 hash(item.candidate_quote_sha256,'candidate quotation');
 score(item.token_overlap,'token overlap');
 score(item.token_order_score,'token order');
 score(item.combined_score,'combined');
 need((item.combined_score as number)>=MIN_SCORE,'Candidate lexical score below threshold');
 need(item.human_visual_verification_required===true &&
  item.issuer_authority_verified===false&&item.evidence_auto_corrected===false,
  'Candidate falsely asserted a verified source correction');
 return item as Candidate;
}
function proposal(value:unknown,role:Role,maxPage:number):Proposal{
 const item=exact(value,PROPOSAL_FIELDS,'quote proposal');
 need(typeof item.reference_id==='string'&&REFERENCE.test(item.reference_id),
  'Unsupported source quotation identifier');
 hash(item.quote_sha256,'original quotation');
 need(item.document_role===role,'Quote source role was changed');
 page(item.reported_page,maxPage,'reported');
 box(item.reported_bbox,'reported source');
 need(item.original_extraction==='native'||item.original_extraction==='ocr',
  'Invalid original text extraction method');
 need(STATUS.includes(item.status as LocatorStatus),'Unknown quote proposal status');
 need(typeof item.native_page_limit_reached==='boolean',
  'Invalid source truncation marker');
 need(item.human_visual_verification_required===true && item.authority_verified===false,
  'A candidate cannot assert verified issuing authority');
 need(Array.isArray(item.potential_locations) &&
  item.potential_locations.length<=MAX_CANDIDATES,'Too many candidate source locations');
 if(item.original_extraction==='ocr'){
  need(item.status==='manual_ocr_location_review',
   'OCR cannot automatically become native-text evidence');
 }else{
  need(item.status!=='manual_ocr_location_review',
   'Native source cannot claim OCR-only status');
  need((item.potential_locations.length>0)===(item.status==='native_candidate_locations'),
   'Candidate status contradicts returned source locations');
 }
 const seen=new Set<string>();let preceding=Infinity;
 for(const raw of item.potential_locations){
  const row=candidate(raw,item as Proposal,maxPage);
  need(row.combined_score<=preceding,'Candidate ordering is not reproducible');
  preceding=row.combined_score;
  const key=JSON.stringify([row.suggested_page,row.suggested_bbox,
   row.candidate_quote_sha256]);
  need(!seen.has(key),'Duplicate candidate location');seen.add(key);
 }
 return item as Proposal;
}
function sourceReview(value:unknown,role:Role,expectedSha:string):SourceReview{
 const item=exact(value,SOURCE_FIELDS,'source-location review');
 need(item.kind==='noticebridge-native-quotation-location-proposals' &&
  item.schema_version===1 && item.source_role===role,
  'Unsupported source locator protocol');
 need(item.source_sha256===expectedSha,'Source PDF SHA-256 does not match export');
 page(item.source_page_count,80,'source count');
 count(item.inspected_reference_count,MAX_REFERENCES,'inspected references');
 count(item.truncated_page_count,item.source_page_count as number,'truncated pages');
 need(item.native_source_authority_verified===false&&
  item.original_evidence_modified===false&&item.release_approved===false,
  'Source worker asserted unsupported authority');
 need(Array.isArray(item.proposals)&&
  item.proposals.length===item.inspected_reference_count,
  'Source reference count is inconsistent');
 const seen=new Set<string>();
 for(const value of item.proposals){
  const row=proposal(value,role,item.source_page_count as number);
  need(!seen.has(row.reference_id),'Repeated source quote reference');
  seen.add(row.reference_id);
 }
 return item as SourceReview;
}
export function validateLocatorExport(raw:unknown):LocatorExport{
 const root=exact(raw,ROOT_FIELDS,'private location export');
 need(root.kind==='noticebridge-private-evidence-location-review'&&
  root.schema_version===1,'Unsupported private locator protocol');
 const fingerprints=exact(root.source_fingerprints,ROLES,'source fingerprints');
 for(const role of ROLES)hash(fingerprints[role],`${role} PDF`);
 count(root.reference_count,MAX_REFERENCES,'quotation references');
 count(root.skipped_by_budget,16000,'skipped references');
 count(root.candidate_count,MAX_REFERENCES*MAX_CANDIDATES,'suggested locations');
 count(root.truncated_source_pages,160,'truncated source pages');
 need(root.issuer_authenticated===false && root.source_evidence_replaced===false &&
  root.release_approved===false,'Private source locator cannot grant authority');
 need(Array.isArray(root.limitations)&&root.limitations.length>=2&&
  root.limitations.length<=12&&root.limitations.every(item=>typeof item==='string'&&
   item.length<=500),'Missing non-authoritative source review limitations');
 const sources=exact(root.source_roles,ROLES,'source review roles');
 const checked=ROLES.map(role=>sourceReview(sources[role],role,
  fingerprints[role] as string));
 need(root.reference_count===checked.reduce((sum,role)=>sum+role.inspected_reference_count,0),
  'Source review counts do not match combined export');
 need(root.truncated_source_pages===checked.reduce((sum,role)=>sum+role.truncated_page_count,0),
  'Truncated source pages are inconsistent');
 const all=checked.flatMap(source=>source.proposals);
 need(Array.isArray(root.proposals)&&root.proposals.length===all.length,
  'Combined quotation list does not match source roles');
 const expectedById=new Map(all.map(p=>[p.reference_id,JSON.stringify(p)]));
 need(expectedById.size===all.length,'Source roles contain repeated quotation references');
 const combinedIds=new Set<string>();
 for(const raw of root.proposals){
  const row=object(raw,'combined quote reference');
  need(typeof row.reference_id==='string' &&
   !combinedIds.has(row.reference_id), 'Combined quote list contains repeated IDs');
  combinedIds.add(row.reference_id);
  need(expectedById.get(row.reference_id)===JSON.stringify(row),
   'Combined quote differs from verified source record');
 }
 need(combinedIds.size===expectedById.size,
  'Combined quote list omitted a source reference');
 const statuses=exact(root.proposal_status_counts,STATUS,'proposal counts');
 const counts:Record<LocatorStatus,number>={native_candidate_locations:0,
  no_native_candidate:0,manual_ocr_location_review:0};
 for(const item of all)counts[item.status]++;
 for(const status of STATUS){
  count(statuses[status],MAX_REFERENCES,'source status');
  need(statuses[status]===counts[status],'Reported source status count was altered');
 }
 need(root.candidate_count===all.reduce((sum,row)=>sum+row.potential_locations.length,0),
  'Reported candidate count differs from source evidence');
 return root as LocatorExport;
}
export async function importLocatorExport(file:File):Promise<LocatorExport>{
 const {value}=await loadJsonFile(file,MAX_FILE_BYTES);
 return validateLocatorExport(value);
}
export async function verifyLocatorPdf(value:LocatorExport,role:Role,file:File):Promise<{
 role:Role;file:File;sha256:string;pageCountVerified:false}>{
 need(ROLES.includes(role),'Invalid selected PDF role');
 need(file.size>0&&file.size<=MAX_PDF_BYTES,'PDF exceeds local source byte limit');
 const raw=new Uint8Array(await file.arrayBuffer());
 need(raw.byteLength===file.size,'Source PDF changed while reading');
 const preview=new TextDecoder('latin1').decode(raw.subarray(0,1024));
 need(preview.includes('%PDF-'),'Not a PDF source file');
 const digest=await sha256(raw);
 need(digest===value.source_fingerprints[role],
  `The ${role} PDF fingerprint differs from the location review`);
 return {role,file,sha256:digest,pageCountVerified:false};
}
export function locatorSummary(value:LocatorExport){
 return {kind:'noticebridge-local-location-summary',
  reference_count:value.reference_count,candidate_count:value.candidate_count,
  status_counts:{...value.proposal_status_counts},
  skipped_by_budget:value.skipped_by_budget,
  source_fingerprints:{...value.source_fingerprints},
  manual_source_review_required:value.reference_count>0||value.skipped_by_budget>0,
  source_evidence_replaced:false,issuer_authenticated:false,release_approved:false};
}
export function matchingProposals(value:LocatorExport,filters:{role?:Role|'all';
 status?:LocatorStatus|'all';query?:string;minScore?:number;page?:number}):Proposal[]{
 const query=filters.query?.trim().toLowerCase()??'';
 return value.proposals.filter(row=>{
  if(filters.role&&filters.role!=='all'&&row.document_role!==filters.role)return false;
  if(filters.status&&filters.status!=='all'&&row.status!==filters.status)return false;
  if(query&&!row.reference_id.toLowerCase().includes(query)&&
   !row.quote_sha256.includes(query))return false;
  if(filters.page&&row.reported_page!==filters.page)return false;
  if(filters.minScore!==undefined&& !row.potential_locations.some(candidate=>
   candidate.combined_score>=filters.minScore!))return false;
  return true;
 });
}
