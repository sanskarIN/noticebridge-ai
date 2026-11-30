/** Source quality queue reconstructed from the exact independent packet and
 * append-only source anomaly history. Imported Python assessments are compared
 * field-for-field with local computation; no issuer or reviewer authentication
 * is implied by hashes, human annotations or model suggestions.
 */
import {canonicalReviewDigest,loadJsonFile,sha256,unframeCanonicalJson} from '../independent-review/json.ts';
import type {PacketSession,Role} from '../independent-review/types.ts';
import {restoreCorrectionLedger,type LedgerState,type SourceIssue} from '../source-corrections/ledger.ts';
import {validateTraceability,type TraceCase,type Traceability} from '../traceability/index.ts';

export type QualityPriority='blocked'|'reinspection_required'|'verify_source'|'source_review_pending';
export type QualityRisk='open_source_anomaly'|'unresolved_source_reinspection'|
 'source_page_unreadable'|'quote_disagrees_with_page'|'incorrect_source_page'|
 'wrong_bounding_box'|'missing_counterpart_evidence'|'ocr_transcription_uncertain'|
 'missing_surrounding_context'|'other_source_issue'|'source_ocr_needs_manual_check'|
 'only_one_source_role'|'human_traceability_source_mismatch'|'human_review_unresolved'|
 'machine_review_conflict'|'no_recorded_source_anomaly_review';
export type QualityCase={case_id:string;source_quote_fingerprints:string[];
 source_roles:Role[];source_pages:Record<Role,number[]>;anomaly_ids:string[];
 open_anomaly_count:number;closed_anomaly_count:number;
 source_audit_status:QualityPriority;risk_flags:QualityRisk[];
 traceability_present:boolean;traceability_human_outcome:TraceCase['human_resolution']|null;
 source_authority_verified:false;reviewer_identity_authenticated:false};
export type SourceQuality={kind:'noticebridge-private-source-quality-assessment';
 schema_version:1;packet_sha256:string;ledger_head_sha256:string;ledger_sha256:string;
 traceability_sha256:string|null;source_fingerprints:Record<Role,string>;
 case_count:number;anomaly_count:number;open_anomaly_count:number;
 priority_counts:Record<string,number>;risk_flag_counts:Record<string,number>;
 cases:QualityCase[];all_source_issues_cleared:false;source_authority_verified:false;
 human_identity_authenticated:false;real_world_accuracy_proven:false;release_approved:false;
 limitations:string[]};
export type QualitySummary={kind:'noticebridge-source-quality-summary';
 packet_sha256:string;ledger_sha256:string;traceability_sha256:string|null;
 case_count:number;anomaly_count:number;open_anomaly_count:number;
 priority_counts:Record<string,number>;risk_flag_counts:Record<string,number>;
 issuer_authority_verified:false;reviewer_identity_authenticated:false;
 release_approved:false};
export class SourceQualityBrowserError extends Error{
 constructor(message:string){super(message);this.name='SourceQualityBrowserError';}
}
const PRIORITY:Record<QualityPriority,number>={blocked:0,reinspection_required:1,
 verify_source:2,source_review_pending:3};
export const RISK_WEIGHT:Record<QualityRisk,number>={
 open_source_anomaly:10,unresolved_source_reinspection:10,
 source_page_unreadable:9,quote_disagrees_with_page:9,incorrect_source_page:9,
 wrong_bounding_box:9,missing_counterpart_evidence:8,ocr_transcription_uncertain:8,
 missing_surrounding_context:7,other_source_issue:7,
 source_ocr_needs_manual_check:6,only_one_source_role:5,
 human_traceability_source_mismatch:10,human_review_unresolved:8,
 machine_review_conflict:7,no_recorded_source_anomaly_review:2,
};
export const PRIORITY_LABEL:Record<QualityPriority,string>={
 blocked:'Source inspection blocks this case',
 reinspection_required:'Human review needs reinspection',
 verify_source:'Inspect source evidence manually',
 source_review_pending:'No recorded source defect; still needs source review',
};
export const RISK_LABEL:Record<QualityRisk,string>={
 open_source_anomaly:'Open human-reported source anomaly',
 unresolved_source_reinspection:'Previous closure still requests re-extraction',
 source_page_unreadable:'Reported source page was unreadable',
 quote_disagrees_with_page:'Recorded quotation did not match the PDF page',
 incorrect_source_page:'Recorded PDF page may be incorrect',
 wrong_bounding_box:'Quote box needs source-location review',
 missing_counterpart_evidence:'A counterpart source passage is missing',
 ocr_transcription_uncertain:'Machine OCR transcription needs direct checking',
 missing_surrounding_context:'The quotation omits important context',
 other_source_issue:'Unclassified source anomaly requires inspection',
 source_ocr_needs_manual_check:'Some source evidence came from OCR',
 only_one_source_role:'Case has evidence from only one PDF role',
 human_traceability_source_mismatch:'Human traceability source fingerprint mismatch',
 human_review_unresolved:'Human review is missing or remains unresolved',
 machine_review_conflict:'Machine and recorded human assessment conflict',
 no_recorded_source_anomaly_review:'No independent source anomaly assessment was recorded',
};
const LIMITATIONS=[
 'No logged anomaly does not prove that the PDF page was fully inspected.',
 'Closed anomaly events are unsigned human statements, not independent proof.',
 'A traceability import is not replay-verified without the original reviews.',
 'No automated output establishes notice issuer authority or release approval.',
];
const PRIORITY_RISKS = Object.keys(RISK_WEIGHT) as QualityRisk[];
const HASH=/^[a-f0-9]{64}$/u;
const CASE=/^case-[0-9a-f]{24}$/u;
const QUALITY_KEYS=[
 'kind','schema_version','packet_sha256','ledger_head_sha256','ledger_sha256',
 'traceability_sha256','source_fingerprints','case_count','anomaly_count',
 'open_anomaly_count','priority_counts','risk_flag_counts','cases',
 'all_source_issues_cleared','source_authority_verified',
 'human_identity_authenticated','real_world_accuracy_proven','release_approved','limitations',
];
const CASE_KEYS=[
 'case_id','source_quote_fingerprints','source_roles','source_pages','anomaly_ids',
 'open_anomaly_count','closed_anomaly_count','source_audit_status','risk_flags',
 'traceability_present','traceability_human_outcome','source_authority_verified',
 'reviewer_identity_authenticated',
];
function requireValue(value:unknown,message:string):asserts value{
 if(!value)throw new SourceQualityBrowserError(message);
}
function record(value:unknown):value is Record<string,unknown>{
 return value!==null&&typeof value==='object'&&!Array.isArray(value)&&
   Object.getPrototypeOf(value)===Object.prototype;
}
function shape(value:unknown,keys:readonly string[],label:string):asserts value is Record<string,unknown>{
 requireValue(record(value),`Invalid ${label}`);
 requireValue(Object.keys(value).length===keys.length&&keys.every(key=>Object.hasOwn(value,key)),
   `Unsupported ${label} fields`);
}
function canonicalEqual(a:unknown,b:unknown):boolean{
 if(Object.is(a,b))return true;
 if(Array.isArray(a)&&Array.isArray(b))return a.length===b.length&&
   a.every((v,i)=>canonicalEqual(v,b[i]));
 if(record(a)&&record(b))return Object.keys(a).length===Object.keys(b).length&&
   Object.keys(a).every(key=>Object.hasOwn(b,key)&&canonicalEqual(a[key],b[key]));
 return false;
}
function sourceMatches(session:PacketSession,trace:Traceability){
 requireValue(trace.root_packet_sha256===session.packetSha256,
   'Human traceability is bound to a different blinded packet');
 for(const role of ['original','revised'] as const)requireValue(
   trace.source_fingerprints[role]===session.packet.source_fingerprints[role],
   'Human traceability source PDF fingerprint differs');
 requireValue(trace.cases.length===session.packet.cases.length,
   'Traceability has the wrong case count');
 for(let index=0;index<trace.cases.length;index++){
   const row=trace.cases[index];const from=session.packet.cases[index];
   requireValue(row.case_id===from.case_id,'Human traceability case ordering differs');
   requireValue(row.source_references.length===from.source_references.length,
     'Human traceability citation count differs');
   for(let j=0;j<row.source_references.length;j++){
     const ref=row.source_references[j],original=from.source_references[j];
     requireValue(ref.role===original.role&&ref.page===original.page&&
       ref.quote_sha256===original.quote_sha256&&ref.extraction===original.extraction&&
       canonicalEqual(ref.bbox,original.bbox),
       'Human traceability altered an original quoted PDF source reference');
   }
 }
}
function signals(source:PacketSession['packet']['cases'][number],
 correction:SourceIssue[],trace?:TraceCase):QualityRisk[]{
 const flags=new Set<QualityRisk>();
 if(!correction.length)flags.add('no_recorded_source_anomaly_review');
 if(new Set(source.source_references.map(ref=>ref.role)).size<2)flags.add('only_one_source_role');
 if(source.source_references.some(ref=>ref.extraction==='ocr'))
   flags.add('source_ocr_needs_manual_check');
 for(const issue of correction){
   if(issue.status==='open'){
     flags.add('open_source_anomaly');flags.add(issue.issue_kind);
   } else if(issue.resolution==='requires_new_extraction'||
             issue.resolution==='insufficient_visible_evidence'){
     flags.add('unresolved_source_reinspection');
   }
 }
 if(trace){
   if(['unreviewed','reviewer_disagreement','consensus_uncertain','adjudicated_uncertain']
     .includes(trace.human_resolution))flags.add('human_review_unresolved');
   if(['confirmed_change','possible_change','contradiction'].includes(trace.machine_status??'')&&
     ['same_requirement','unrelated_passages'].includes(trace.resolved_relation??''))
     flags.add('machine_review_conflict');
 }
 return [...flags].sort((a,b)=>RISK_WEIGHT[b]-RISK_WEIGHT[a]||a.localeCompare(b,'en-US'));
}
function priority(signals:QualityRisk[]):QualityPriority{
 if(signals.includes('open_source_anomaly')||
    signals.includes('unresolved_source_reinspection'))return 'blocked';
 if(signals.includes('human_review_unresolved')||
    signals.includes('machine_review_conflict'))return 'reinspection_required';
 if(signals.some(flag=>flag!=='no_recorded_source_anomaly_review'))return 'verify_source';
 return 'source_review_pending';
}
function count(values:readonly string[]):Record<string,number>{
 const data:Record<string,number>={};
 for(const value of values)data[value]=(data[value]??0)+1;
 return Object.fromEntries(Object.entries(data).sort(([a],[b])=>a.localeCompare(b,'en-US')));
}
export function qualitySummary(value:SourceQuality):QualitySummary{
 return {kind:'noticebridge-source-quality-summary',packet_sha256:value.packet_sha256,
   ledger_sha256:value.ledger_sha256,traceability_sha256:value.traceability_sha256,
   case_count:value.case_count,anomaly_count:value.anomaly_count,
   open_anomaly_count:value.open_anomaly_count,
   priority_counts:{...value.priority_counts},risk_flag_counts:{...value.risk_flag_counts},
   issuer_authority_verified:false,reviewer_identity_authenticated:false,release_approved:false};
}
export async function computeSourceQuality(session:PacketSession,ledger:LedgerState,
 traceability?:Traceability,traceDigest?:string):Promise<SourceQuality>{
 const current=await restoreCorrectionLedger(ledger.ledger,session);
 if(traceability){
   validateTraceability(traceability);
   sourceMatches(session,traceability);
   requireValue(typeof traceDigest==='string'&&HASH.test(traceDigest),
     'Traceability requires the actual imported file digest');
 }
 const sourceOrder=new Map(session.packet.cases.map((entry,index)=>[entry.case_id,index]));
 const byCase=new Map<string,SourceIssue[]>();
 for(const issue of current.issues){
   const existing=byCase.get(issue.anchor.case_id)??[];
   existing.push(issue);byCase.set(issue.anchor.case_id,existing);
 }
 const traced=new Map(traceability?.cases.map(item=>[item.case_id,item])??[]);
 const rows:QualityCase[]=session.packet.cases.map(source=>{
   const issues=(byCase.get(source.case_id)??[])
      .sort((a,b)=>a.opened_at_sequence-b.opened_at_sequence);
   const relatedTrace=traced.get(source.case_id);
   const risk=signals(source,issues,relatedTrace);
   return {
     case_id:source.case_id,
     source_quote_fingerprints:source.source_references.map(ref=>ref.quote_sha256),
     source_roles:[...new Set(source.source_references.map(ref=>ref.role))].sort(),
     source_pages:{
       original:[...new Set(source.source_references.filter(ref=>ref.role==='original')
         .map(ref=>ref.page))].sort((a,b)=>a-b),
       revised:[...new Set(source.source_references.filter(ref=>ref.role==='revised')
         .map(ref=>ref.page))].sort((a,b)=>a-b),
     },
     anomaly_ids:issues.map(issue=>issue.correction_id),
     open_anomaly_count:issues.filter(issue=>issue.status==='open').length,
     closed_anomaly_count:issues.filter(issue=>issue.status==='closed').length,
     source_audit_status:priority(risk),risk_flags:risk,
     traceability_present:Boolean(relatedTrace),
     traceability_human_outcome:relatedTrace?.human_resolution??null,
     source_authority_verified:false,reviewer_identity_authenticated:false,
   };
 });
 rows.sort((a,b)=>PRIORITY[a.source_audit_status]-PRIORITY[b.source_audit_status]||
   b.risk_flags.reduce((sum,flag)=>sum+RISK_WEIGHT[flag],0)-
     a.risk_flags.reduce((sum,flag)=>sum+RISK_WEIGHT[flag],0)||
   (sourceOrder.get(a.case_id)??0)-(sourceOrder.get(b.case_id)??0));
 return {
   kind:'noticebridge-private-source-quality-assessment',schema_version:1,
   packet_sha256:session.packetSha256,
   ledger_head_sha256:current.ledger.head_sha256,
   ledger_sha256:await canonicalReviewDigest(current.ledger),
   traceability_sha256:traceability?traceDigest??null:null,
   source_fingerprints:{...session.packet.source_fingerprints},
   case_count:session.packet.cases.length,anomaly_count:current.issues.length,
   open_anomaly_count:current.open,
   priority_counts:count(rows.map(row=>row.source_audit_status)),
   risk_flag_counts:count(rows.flatMap(row=>row.risk_flags)),cases:rows,
   all_source_issues_cleared:false,source_authority_verified:false,
   human_identity_authenticated:false,real_world_accuracy_proven:false,
   release_approved:false,limitations:[...LIMITATIONS],
 };
}
export async function validateSourceQuality(raw:unknown,session:PacketSession,
 ledger:LedgerState,traceability?:Traceability,traceDigest?:string):Promise<SourceQuality>{
 shape(raw,QUALITY_KEYS,'private source quality assessment');
 requireValue(raw.kind==='noticebridge-private-source-quality-assessment'&&
   raw.schema_version===1,'Unsupported source quality assessment protocol');
 requireValue(raw.packet_sha256===session.packetSha256,
   'Quality assessment was generated for a different source packet');
 requireValue(Array.isArray(raw.cases)&&raw.cases.length===session.packet.cases.length,
   'Source quality cases do not match the imported packet');
 for(const item of raw.cases){
   shape(item,CASE_KEYS,'source quality case');
   requireValue(typeof item.case_id==='string'&&CASE.test(item.case_id),
     'Invalid source quality case identifier');
   requireValue(typeof item.source_audit_status==='string'&&
     Object.hasOwn(PRIORITY,item.source_audit_status),
     'Unsupported source quality case priority');
   requireValue(Array.isArray(item.risk_flags)&&item.risk_flags.length<=16&&
     item.risk_flags.every(flag=>typeof flag==='string'&&PRIORITY_RISKS.includes(flag as QualityRisk)),
     'Unsupported source quality risk signal');
 }
 const computed=await computeSourceQuality(session,ledger,traceability,traceDigest);
 requireValue(canonicalEqual(raw,computed),
   'Source quality assessment differs from source packet, history or reviewer metadata');
 return raw as SourceQuality;
}
export async function importSourceQuality(file:File,session:PacketSession,ledger:LedgerState,
 traceability?:Traceability,traceDigest?:string):Promise<SourceQuality>{
 const {value}=await loadJsonFile(file,32*1024*1024);
 return validateSourceQuality(value,session,ledger,traceability,traceDigest);
}
export async function importSourceTraceability(file:File):Promise<{
 value:Traceability;sha256:string}>{
 const {raw,value}=await loadJsonFile(file,32*1024*1024);
 const checked=validateTraceability(value);
 return {value:checked,sha256:await sha256(unframeCanonicalJson(raw))};
}
