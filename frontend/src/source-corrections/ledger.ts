/** Offline, append-only source anomaly review, independent of machine findings.
 *
 * Each event ties a human inspection note to an immutable PDF page and quoted
 * text digest from the blinded packet. This is a process audit, not a claim
 * that an issuer, reviewer, or source document was authenticated.
 */
import {canonicalReviewDigest,loadJsonFile} from '../independent-review/json.ts';
import type {PacketSession, ReviewPacket, SourceReference} from '../independent-review/types.ts';

export type IssueKind='quote_disagrees_with_page'|'incorrect_source_page'|
  'wrong_bounding_box'|'missing_surrounding_context'|
  'ocr_transcription_uncertain'|'source_page_unreadable'|
  'missing_counterpart_evidence'|'other_source_issue';
export type Resolution='corrected_at_source'|'confirmed_as_recorded'|
  'requires_new_extraction'|'insufficient_visible_evidence';
export type Action='flag'|'note'|'close_after_manual_check'|'reopen';
export type Anchor={case_id:string;reference_index:number;role:'original'|'revised';
  page:number;quote_sha256:string;extraction:'native'|'ocr'};
export type SourceEvent={sequence:number;previous_sha256:string;action:Action;
  correction_id:string;anchor:Anchor;data:Record<string,unknown>;event_sha256:string};
export type SourceLedger={
  kind:'noticebridge-private-source-correction-ledger';schema_version:1;
  packet_sha256:string;source_fingerprints:{original:string;revised:string};
  genesis_sha256:string;head_sha256:string;events:SourceEvent[];
  source_authority_verified:false;source_pdf_modified:false;
  machine_findings_modified:false;reviewer_identity_authenticated:false;
  release_approved:false;
};
export type SourceIssue={correction_id:string;anchor:Anchor;issue_kind:IssueKind;
  notes:string[];status:'open'|'closed';resolution:Resolution|null;
  opened_at_sequence:number;latest_sequence:number};
export type LedgerState={ledger:SourceLedger;issues:SourceIssue[];
  open:number;closed:number;issueCounts:Record<string,number>;
  source_authority_verified:false;source_pdf_modified:false;
  machine_findings_modified:false;release_approved:false};
export type NewEvent={action:Action;case_id?:string;reference_index?:number;
  issue_kind?:IssueKind;correction_id?:string;resolution?:Resolution;
  source_manually_inspected?:boolean;note:string};

export const ISSUE_KINDS:IssueKind[]=[
  'quote_disagrees_with_page','incorrect_source_page','wrong_bounding_box',
  'missing_surrounding_context','ocr_transcription_uncertain',
  'source_page_unreadable','missing_counterpart_evidence','other_source_issue',
];
export const RESOLUTIONS:Resolution[]=[
  'corrected_at_source','confirmed_as_recorded',
  'requires_new_extraction','insufficient_visible_evidence',
];
export const ISSUE_NAMES:Record<IssueKind,string>={
  quote_disagrees_with_page:'Extracted quotation differs from the PDF',
  incorrect_source_page:'Cited source page seems incorrect',
  wrong_bounding_box:'Citation box does not cover source evidence',
  missing_surrounding_context:'Quote omits essential page context',
  ocr_transcription_uncertain:'OCR transcription needs visual checking',
  source_page_unreadable:'Source page could not be inspected',
  missing_counterpart_evidence:'Counterpart PDF evidence is missing',
  other_source_issue:'Other verifiable source anomaly',
};
export const RESOLUTION_NAMES:Record<Resolution,string>={
  corrected_at_source:'Verified correction is in a new source extraction',
  confirmed_as_recorded:'The source citation was correct upon inspection',
  requires_new_extraction:'Source still requires a new extraction',
  insufficient_visible_evidence:'Unable to resolve from visible PDF evidence',
};
const MAX_EVENTS=12000;
const MAX_NOTE=900;
const HASH=/^[a-f0-9]{64}$/u;
const CASE=/^case-[a-f0-9]{24}$/u;
const ISSUE_ID=/^source-issue-[0-9]{6}$/u;
const ACTIONS:Action[]=['flag','note','close_after_manual_check','reopen'];
const LEDGER_FIELDS=[
  'kind','schema_version','packet_sha256','source_fingerprints',
  'genesis_sha256','head_sha256','events','source_authority_verified',
  'source_pdf_modified','machine_findings_modified','reviewer_identity_authenticated',
  'release_approved',
];
const EVENT_FIELDS=[
  'sequence','previous_sha256','action','correction_id','anchor','data','event_sha256',
];
const ANCHOR_FIELDS=['case_id','reference_index','role','page','quote_sha256','extraction'];

export class SourceCorrectionBrowserError extends Error {
  constructor(message:string){super(message);this.name='SourceCorrectionBrowserError';}
}
function requireValue(condition:unknown,message:string):asserts condition {
  if(!condition)throw new SourceCorrectionBrowserError(message);
}
function record(value:unknown):value is Record<string,unknown>{
  return value!==null&&typeof value==='object'&&!Array.isArray(value)&&
    Object.getPrototypeOf(value)===Object.prototype;
}
function shape(value:unknown,fields:readonly string[],label:string):asserts value is Record<string,unknown>{
  requireValue(record(value),`Invalid ${label}`);
  requireValue(Object.keys(value).length===fields.length&&
    fields.every(field=>Object.hasOwn(value,field)),`Unsupported ${label} fields`);
}
function positive(value:unknown):value is number {
  return typeof value==='number'&&Number.isSafeInteger(value)&&value>=0;
}
function text(value:unknown,limit:number,label:string):string {
  requireValue(typeof value==='string'&&value.length<=limit&&value.trim().length>0,
    `Invalid ${label}`);
  requireValue(!/[\u0000-\u0008\u000B-\u001F\u202A-\u202E\u2066-\u2069]/u.test(value),
    `Unsupported controls in ${label}`);
  return value.trim();
}
function findSource(packet:ReviewPacket,caseId:string,index:number):SourceReference {
  requireValue(CASE.test(caseId),'Invalid source-case identifier');
  requireValue(positive(index),'Invalid source quote index');
  const source=packet.cases.find(item=>item.case_id===caseId)?.source_references[index];
  requireValue(source,'No quoted PDF reference exists for this case and index');
  return source;
}
function sourceAnchor(packet:ReviewPacket,caseId:string,index:number):Anchor {
  const source=findSource(packet,caseId,index);
  return {case_id:caseId,reference_index:index,role:source.role,page:source.page,
    quote_sha256:source.quote_sha256,extraction:source.extraction};
}
async function genesis(context:PacketSession):Promise<string>{
  requireValue(HASH.test(context.packetSha256),'Imported packet fingerprint is invalid');
  return canonicalReviewDigest({
    purpose:'noticebridge-private-source-correction-ledger',schema_version:1,
    packet_sha256:context.packetSha256,
    source_fingerprints:context.packet.source_fingerprints,
  });
}
function eventBody(sequence:number,previous:string,action:Action,issueId:string,
  anchor:Anchor,data:Record<string,unknown>){
  return {sequence,previous_sha256:previous,action,correction_id:issueId,
    anchor:structuredClone(anchor),data:structuredClone(data)};
}
function validateAnchor(value:unknown,packet:ReviewPacket):Anchor {
  shape(value,ANCHOR_FIELDS,'source quotation anchor');
  requireValue(typeof value.case_id==='string'&&CASE.test(value.case_id),
    'Anomaly has invalid source-case ID');
  requireValue(positive(value.reference_index),'Anomaly source quotation index is invalid');
  const expected=sourceAnchor(packet,value.case_id,value.reference_index);
  requireValue(ANCHOR_FIELDS.every(field=>value[field]===expected[field as keyof Anchor]),
    'Anomaly altered the original PDF quote source or page');
  return value as Anchor;
}
function validateData(data:unknown,action:Action):Record<string,unknown>{
  const fields=action==='flag'?['issue_kind','note']:
    action==='note'||action==='reopen'?['note']:
    ['resolution','note','source_manually_inspected'];
  shape(data,fields,'source anomaly event data');
  text(data.note,MAX_NOTE,'source correction note');
  if(action==='flag')requireValue(ISSUE_KINDS.includes(data.issue_kind as IssueKind),
    'Unknown source issue category');
  if(action==='close_after_manual_check'){
    requireValue(data.source_manually_inspected===true,
      'A resolution requires explicit manual PDF page inspection');
    requireValue(RESOLUTIONS.includes(data.resolution as Resolution),
      'Unknown source inspection resolution');
  }
  return data;
}
function applyEvent(state:Map<string,SourceIssue>,event:ReturnType<typeof eventBody>):void{
  const {action,correction_id:issueId,data,anchor}=event;
  requireValue(ACTIONS.includes(action),'Unknown source anomaly action');
  validateData(data,action);
  if(action==='flag'){
    requireValue(!state.has(issueId),'Anomaly creation duplicated a prior issue ID');
    requireValue(state.size<4000,'Too many independent source anomalies');
    state.set(issueId,{
      correction_id:issueId,anchor:structuredClone(anchor),
      issue_kind:data.issue_kind as IssueKind,
      notes:[text(data.note,MAX_NOTE,'initial anomaly note')],
      status:'open',resolution:null,opened_at_sequence:event.sequence,
      latest_sequence:event.sequence,
    });
    return;
  }
  const issue=state.get(issueId);
  requireValue(issue,'Anomaly event references an issue that was never created');
  requireValue(JSON.stringify(issue.anchor)===JSON.stringify(anchor),
    'Anomaly event changed its quoted source evidence');
  requireValue(issue.notes.length<32,'Source anomaly has too many history notes');
  if(action==='close_after_manual_check'){
    requireValue(issue.status==='open','Source issue is already closed');
    issue.status='closed';issue.resolution=data.resolution as Resolution;
  }else if(action==='reopen'){
    requireValue(issue.status==='closed','Only a closed source issue can be reopened');
    issue.status='open';issue.resolution=null;
  }
  issue.notes.push(text(data.note,MAX_NOTE,'event note'));
  issue.latest_sequence=event.sequence;
}

export async function newCorrectionLedger(context:PacketSession):Promise<SourceLedger>{
  const seed=await genesis(context);
  return {
    kind:'noticebridge-private-source-correction-ledger',schema_version:1,
    packet_sha256:context.packetSha256,
    source_fingerprints:{...context.packet.source_fingerprints},
    genesis_sha256:seed,head_sha256:seed,events:[],
    source_authority_verified:false,source_pdf_modified:false,
    machine_findings_modified:false,reviewer_identity_authenticated:false,
    release_approved:false,
  };
}
export async function restoreCorrectionLedger(value:unknown,context:PacketSession):Promise<LedgerState>{
  shape(value,LEDGER_FIELDS,'source correction ledger');
  requireValue(value.kind==='noticebridge-private-source-correction-ledger'&&
    value.schema_version===1,'Unsupported source correction protocol version');
  requireValue(value.packet_sha256===context.packetSha256,
    'Source correction ledger is bound to another blinded packet');
  shape(value.source_fingerprints,['original','revised'],'source PDF hashes');
  requireValue(value.source_fingerprints.original===context.packet.source_fingerprints.original&&
    value.source_fingerprints.revised===context.packet.source_fingerprints.revised,
    'Source correction ledger is bound to different PDF bytes');
  for(const name of ['source_authority_verified','source_pdf_modified',
    'machine_findings_modified','reviewer_identity_authenticated','release_approved']){
    requireValue(value[name]===false,'Source correction ledger claims unsupported authority');
  }
  requireValue(typeof value.genesis_sha256==='string'&&HASH.test(value.genesis_sha256)&&
    typeof value.head_sha256==='string'&&HASH.test(value.head_sha256),
    'Source correction ledger has an invalid hash chain');
  const seed=await genesis(context);
  requireValue(value.genesis_sha256===seed,'Source correction genesis differs from PDF pair');
  requireValue(Array.isArray(value.events)&&value.events.length<=MAX_EVENTS,
    'Source correction history exceeds the event budget');
  const issues=new Map<string,SourceIssue>();
  let head=seed;
  for(let i=0;i<value.events.length;i++){
    const item=value.events[i];
    shape(item,EVENT_FIELDS,'source correction event');
    requireValue(positive(item.sequence)&&item.sequence===i+1,
      'Source correction event sequence is invalid');
    requireValue(item.previous_sha256===head,'Source correction predecessor digest differs');
    requireValue(typeof item.action==='string'&&ACTIONS.includes(item.action as Action),
      'Source correction contains an unknown action');
    requireValue(typeof item.correction_id==='string'&&ISSUE_ID.test(item.correction_id),
      'Malformed source correction issue ID');
    if(item.action==='flag')requireValue(item.correction_id===`source-issue-${String(i+1).padStart(6,'0')}`,
      'Source correction ID does not match its event position');
    const anchor=validateAnchor(item.anchor,context.packet);
    const data=validateData(item.data,item.action as Action);
    const body=eventBody(i+1,head,item.action as Action,item.correction_id,anchor,data);
    requireValue(typeof item.event_sha256==='string'&&HASH.test(item.event_sha256)&&
      await canonicalReviewDigest(body)===item.event_sha256,
      'Source correction event hash differs from its body');
    applyEvent(issues,body);
    head=item.event_sha256;
  }
  requireValue(head===value.head_sha256,'Source correction ledger has an invalid final head');
  const list=[...issues.values()];
  const counts:Record<string,number>={};
  for(const item of list)counts[item.issue_kind]=(counts[item.issue_kind]??0)+1;
  return {ledger:structuredClone(value) as SourceLedger,issues:list,
    open:list.filter(item=>item.status==='open').length,
    closed:list.filter(item=>item.status==='closed').length,
    issueCounts:counts,source_authority_verified:false,source_pdf_modified:false,
    machine_findings_modified:false,release_approved:false};
}
export async function appendCorrectionLedger(context:PacketSession,existing:SourceLedger,
  request:NewEvent,expectedHead?:string):Promise<SourceLedger>{
  const verified=await restoreCorrectionLedger(existing,context);
  if(expectedHead!==undefined)requireValue(expectedHead===existing.head_sha256,
    'Correction ledger changed since last opening');
  requireValue(existing.events.length<MAX_EVENTS,'Source correction event limit exceeded');
  requireValue(ACTIONS.includes(request.action),'Invalid source correction action');
  const next=existing.events.length+1;
  let issueId:string,anchor:Anchor,data:Record<string,unknown>;
  if(request.action==='flag'){
    requireValue(typeof request.case_id==='string'&&positive(request.reference_index)&&
      request.issue_kind!==undefined,'New issue requires exact case and PDF quote index');
    issueId=`source-issue-${String(next).padStart(6,'0')}`;
    anchor=sourceAnchor(context.packet,request.case_id,request.reference_index);
    data={issue_kind:request.issue_kind,note:request.note};
  }else{
    requireValue(typeof request.correction_id==='string',
      'Source anomaly ID required for an existing record');
    issueId=request.correction_id;
    const issue=verified.issues.find(item=>item.correction_id===issueId);
    requireValue(issue,'The referenced source issue does not exist');
    anchor=structuredClone(issue.anchor);
    data=request.action==='close_after_manual_check'?{
      resolution:request.resolution,note:request.note,
      source_manually_inspected:request.source_manually_inspected,
    }:{note:request.note};
  }
  const body=eventBody(next,existing.head_sha256,request.action,issueId,anchor,data);
  const event_sha256=await canonicalReviewDigest(body);
  const output:SourceLedger={...structuredClone(existing),
    events:[...structuredClone(existing.events),{...body,event_sha256}],
    head_sha256:event_sha256};
  await restoreCorrectionLedger(output,context);
  return output;
}
export async function importCorrectionLedger(file:File,context:PacketSession):Promise<LedgerState>{
  const {value}=await loadJsonFile(file,16*1024*1024);
  return restoreCorrectionLedger(value,context);
}
export function correctionSummary(state:LedgerState){
  return {
    kind:'noticebridge-source-correction-summary',
    packet_sha256:state.ledger.packet_sha256,
    source_fingerprints:{...state.ledger.source_fingerprints},
    anomaly_count:state.issues.length,
    event_count:state.ledger.events.length,
    open_anomalies:state.open,closed_anomalies:state.closed,
    issue_counts:{...state.issueCounts},
    source_pdf_modified:false as const,machine_findings_modified:false as const,
    issuer_authority_verified:false as const,
    reviewer_identity_authenticated:false as const,release_approved:false as const,
  };
}
