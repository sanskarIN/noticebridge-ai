/** Source-bound human inspection notes for native citation location proposals.
 *
 * A human may record that they viewed a source PDF page, but may not label the
 * machine's proposed location an authoritative or verified correction. These
 * notes are deliberately separate from, and cannot rewrite, comparison JSON.
 */
import {loadJsonFile,sha256} from '../independent-review/json.ts';
import type {Candidate,LocatorExport,Proposal,Role} from './locator.ts';

export type ReviewState='uninspected'|'page_inspected'|'candidate_rejected'|
 'source_missing_text'|'ocr_visual_review_needed';
export type HumanEntry={reference_id:string;quote_sha256:string;
 source_role:Role;original_page:number;state:ReviewState;
 selected_candidate_sha256:string|null;selected_candidate_page:number|null;
 note:string;inspected_at:string|null;source_viewed:boolean};
export type HumanLog={kind:'noticebridge-local-citation-inspection-notes';
 schema_version:1;locator_sha256:string;source_fingerprints:Record<Role,string>;
 created_at:string;updated_at:string;entries:HumanEntry[];
 source_evidence_modified:false;human_identity_authenticated:false;
 issuer_authenticated:false;release_approved:false};
export class HumanReviewError extends Error{
 constructor(message:string){super(message);this.name='HumanReviewError';}
}
const HEX=/^[a-f0-9]{64}$/u;
const ISO=/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/u;
const STATES:ReviewState[]=['uninspected','page_inspected','candidate_rejected',
 'source_missing_text','ocr_visual_review_needed'];
const ROOT=['kind','schema_version','locator_sha256','source_fingerprints',
 'created_at','updated_at','entries','source_evidence_modified',
 'human_identity_authenticated','issuer_authenticated','release_approved'];
const FIELDS=['reference_id','quote_sha256','source_role','original_page',
 'state','selected_candidate_sha256','selected_candidate_page','note',
 'inspected_at','source_viewed'];
function require(condition:unknown,message:string):asserts condition{
 if(!condition)throw new HumanReviewError(message);
}
function exact(value:unknown,names:readonly string[],label:string){
 require(value!==null&&typeof value==='object'&&!Array.isArray(value),
  `Invalid ${label} object`);
 const row=value as Record<string,unknown>;
 require(Object.keys(row).length===names.length&&names.every(name=>
  Object.prototype.hasOwnProperty.call(row,name)),`Invalid ${label} fields`);
 return row;
}
function time(raw:unknown):raw is string{
 return typeof raw==='string'&&ISO.test(raw)&&!Number.isNaN(Date.parse(raw))&&
  new Date(raw).toISOString()===raw;
}
function safeNote(raw:unknown):raw is string{
 return typeof raw==='string'&&raw.length<=900&&
  !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u202a-\u202e\u2066-\u2069]/u.test(raw);
}
function sourceRecord(log:HumanLog,reference:Proposal):HumanEntry{
 const match=log.entries.find(item=>item.reference_id===reference.reference_id);
 if(!match)throw new HumanReviewError('Source reference is absent from human inspection notes');
 return match;
}
function selectedCandidate(record:HumanEntry,reference:Proposal):Candidate|null{
 if(record.selected_candidate_sha256===null)return null;
 return reference.potential_locations.find(candidate=>
  candidate.candidate_quote_sha256===record.selected_candidate_sha256&&
  candidate.suggested_page===record.selected_candidate_page)??null;
}
export function blankHumanLog(locator:LocatorExport,locatorSha256:string,now:string):HumanLog{
 require(HEX.test(locatorSha256),'Location export SHA-256 is invalid');
 require(time(now),'Invalid local event timestamp');
 return {kind:'noticebridge-local-citation-inspection-notes',schema_version:1,
  locator_sha256:locatorSha256,
  source_fingerprints:{...locator.source_fingerprints},created_at:now,updated_at:now,
  entries:locator.proposals.map(row=>({reference_id:row.reference_id,
   quote_sha256:row.quote_sha256,source_role:row.document_role,
   original_page:row.reported_page,state:'uninspected',
   selected_candidate_sha256:null,selected_candidate_page:null,
   note:'',inspected_at:null,source_viewed:false})),
  source_evidence_modified:false,human_identity_authenticated:false,
  issuer_authenticated:false,release_approved:false};
}
export function validateHumanLog(value:unknown,locator:LocatorExport,
 locatorSha256:string):HumanLog{
 const root=exact(value,ROOT,'human inspection log');
 require(root.kind==='noticebridge-local-citation-inspection-notes'&&
  root.schema_version===1,'Unsupported private human inspection protocol');
 require(HEX.test(locatorSha256)&&root.locator_sha256===locatorSha256,
  'Inspection log was not made for these exact location review bytes');
 const sources=exact(root.source_fingerprints,['original','revised'],'human PDF fingerprints');
 for(const role of ['original','revised'] as Role[]){
  require(sources[role]===locator.source_fingerprints[role],
   'Human inspection log is bound to a different PDF');
 }
 require(time(root.created_at)&&time(root.updated_at)&&
  root.created_at<=root.updated_at,'Invalid human inspection timestamps');
 require(root.source_evidence_modified===false&&
  root.human_identity_authenticated===false&&root.issuer_authenticated===false&&
  root.release_approved===false,'Human inspection cannot certify a correction or release');
 require(Array.isArray(root.entries)&&root.entries.length===locator.proposals.length,
  'Human inspection entries are missing or duplicated');
 const expected=new Map(locator.proposals.map(row=>[row.reference_id,row]));
 const seen=new Set<string>();
 for(const raw of root.entries){
  const entry=exact(raw,FIELDS,'human source observation');
  require(typeof entry.reference_id==='string'&&!seen.has(entry.reference_id),
   'Duplicate human reference identifier');
  seen.add(entry.reference_id);
  const reference=expected.get(entry.reference_id);
  require(reference!==undefined,'Inspection notes refer to an unknown source quotation');
  require(entry.quote_sha256===reference.quote_sha256&&
   entry.source_role===reference.document_role&&
   entry.original_page===reference.reported_page,
   'Human note changed the source quotation metadata');
  require(STATES.includes(entry.state as ReviewState),
   'Human inspection state is not supported');
  require(safeNote(entry.note),'Human source note has unsafe or excessive characters');
  require(typeof entry.source_viewed==='boolean','Invalid human source view marker');
  require(entry.inspected_at===null||time(entry.inspected_at),
   'Invalid page inspection timestamp');
  require(entry.source_viewed===(entry.inspected_at!==null),
   'A recorded source inspection must have a timestamp');
  require(entry.inspected_at===null||
   entry.inspected_at>=root.created_at&&entry.inspected_at<=root.updated_at,
   'Inspection happened outside the recorded session');
  if(entry.state==='uninspected'){
   require(entry.inspected_at===null&&entry.source_viewed===false,
    'An uninspected source cannot claim inspection');
  }else{
   require(entry.source_viewed===true,
    'A source review decision requires an actual human PDF inspection');
  }
  const chosen=selectedCandidate(entry as HumanEntry,reference);
  if(entry.selected_candidate_sha256===null){
   require(entry.selected_candidate_page===null,
    'Selected candidate page must be absent without its digest');
  }else{
   require(typeof entry.selected_candidate_sha256==='string'&&
    HEX.test(entry.selected_candidate_sha256)&&chosen!==null,
    'Selected candidate does not exist in the exact locator output');
  }
  if(entry.state==='candidate_rejected'){
   require(chosen!==null,'Cannot reject an unspecified candidate');
  }
 }
 require(seen.size===expected.size,'A source reference was omitted');
 return root as HumanLog;
}
export function updateHumanEntry(log:HumanLog,locator:LocatorExport,
 locatorSha256:string,refId:string,change:{state?:ReviewState;
 selectedCandidate?:Candidate|null;note?:string;sourceViewed?:boolean},now:string):HumanLog{
 validateHumanLog(log,locator,locatorSha256);
 require(time(now)&&now>=log.updated_at,'Review timestamps cannot move backwards');
 const reference=locator.proposals.find(row=>row.reference_id===refId);
 require(reference!==undefined,'Unknown source quotation');
 const old=sourceRecord(log,reference);
 const chosen=change.selectedCandidate===undefined?
  selectedCandidate(old,reference):change.selectedCandidate;
 if(chosen!==null){
  require(reference.potential_locations.some(item=>
   JSON.stringify(item)===JSON.stringify(chosen)),
   'The selected PDF location is not in the immutable source result');
 }
 const nextState=change.state??old.state;
 require(STATES.includes(nextState),'Invalid human review decision');
 const sourceViewed=change.sourceViewed??old.source_viewed;
 require(nextState==='uninspected'||sourceViewed,
  'A review state requires the source page to have been opened');
 const note=change.note??old.note;
 require(safeNote(note),'Human note exceeds the private export budget');
 const record:HumanEntry={...old,state:nextState,
  selected_candidate_sha256:chosen?.candidate_quote_sha256??null,
  selected_candidate_page:chosen?.suggested_page??null,note,
  source_viewed:nextState!=='uninspected'&&sourceViewed,
  inspected_at:nextState==='uninspected'?null:
   old.inspected_at??(sourceViewed?now:null)};
 const result:HumanLog={...log,updated_at:now,
  entries:log.entries.map(row=>row.reference_id===refId?record:row)};
 return validateHumanLog(result,locator,locatorSha256);
}
export async function loadHumanLog(file:File,locator:LocatorExport,
 locatorSha256:string):Promise<HumanLog>{
 const {value}=await loadJsonFile(file,2*1024*1024);
 return validateHumanLog(value,locator,locatorSha256);
}
export async function fingerprintLocatorFile(file:File):Promise<string>{
 require(file.size>0&&file.size<=4*1024*1024,'Locator bytes exceed SHA-256 budget');
 return sha256(new Uint8Array(await file.arrayBuffer()));
}
export function humanInspectionSummary(log:HumanLog){
 const counts:Record<ReviewState,number>={uninspected:0,page_inspected:0,
  candidate_rejected:0,source_missing_text:0,ocr_visual_review_needed:0};
 for(const entry of log.entries)counts[entry.state]++;
 return {kind:'noticebridge-local-human-inspection-summary',
  counts,source_fingerprints:{...log.source_fingerprints},
  source_evidence_modified:false,issuer_authenticated:false,
  human_identity_authenticated:false,release_approved:false};
}
