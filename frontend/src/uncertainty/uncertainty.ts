/** Held-out evidence statistics independently replayed in the browser.
 * This protocol verifies a local dataset, a frozen threshold plan, and the
 * Python-produced assessment. It is not an authority certificate, human-ID
 * authentication, an issuer signature, or a real-world accuracy claim.
 */
import {canonicalReviewDigest,loadJsonFile,sha256,unframeCanonicalJson} from '../independent-review/json.ts';

export type Cohort='development'|'heldout';
export type HumanOutcome='material_change'|'same_requirement'|'unresolved';
export type MachineOutcome='confirmed_change'|'possible_change'|'unmatched';
export type SourceType='synthetic_fixture'|'independently_reviewed';
export type EvidenceRow={case_id:string;event_family:string;issuer_id:string;
 original_sha256:string;revised_sha256:string;cohort:Cohort;
 human_result:HumanOutcome;machine_result:MachineOutcome;
 ocr_involved:boolean;source_type:SourceType;exact_source_replay_recorded:boolean};
export type EvidenceSet={kind:'noticebridge-private-uncertainty-evidence-set';schema_version:1;
 corpus_sha256:string;split_sha256:string;rows:EvidenceRow[];
 issuer_identity_verified:false;reviewer_identity_authenticated:false;
 real_world_accuracy_proven:false;release_approved:false};
export type Thresholds={min_heldout_cases:number;min_event_families:number;
 min_source_issuers:number;min_resolved_fraction:number;
 min_confirmed_precision_lower_95:number;min_material_recall_lower_95:number;
 max_unsupported_confirmed:number;max_ocr_precision_gap:number;
 max_group_precision_spread:number;require_independent_real_sources:boolean;
 require_all_source_replay:boolean};
export type UncertaintyPlan={kind:'noticebridge-predeclared-uncertainty-plan';schema_version:1;
 corpus_sha256:string;split_sha256:string;dataset_sha256:string;
 thresholds:Thresholds;operator_predeclared:true;note:string;release_approved:false};
export type Interval={numerator:number;denominator:number;point:number|null;
 lower_95:number|null;upper_95:number|null};
export type Confusion={evaluated:number;true_positive:number;false_positive:number;
 false_negative:number;true_negative:number;selective_abstentions:number;
 unresolved_human:number};
export type Metrics={cases:number;confusion:Confusion;
 confirmed_precision:Interval;material_recall:Interval;selective_abstention:Interval;
 human_resolution_fraction:Interval;issuer_identity_verified:false;
 reviewer_identity_authenticated:false;real_world_accuracy_proven:false};
export type GroupMetrics=Metrics&{name:string;source_type_counts:Record<string,number>;
 ocr_case_count:number};
export type Gate={name:string;passed:boolean;observed:number|boolean|null;
 required:number|boolean;comparison:'ge'|'le'|'eq';reason:string};
export type UncertaintyResult={kind:'noticebridge-private-uncertainty-assessment';
 schema_version:1;corpus_sha256:string;split_sha256:string;dataset_sha256:string;
 plan_sha256:string;heldout_cases:number;development_cases_not_scored:number;
 event_family_count:number;issuer_count:number;grouping_conflicts_detected:0;
 heldout_source_type_counts:Record<string,number>;heldout_source_replay_count:number;
 micro:Metrics;by_event_family:GroupMetrics[];by_issuer:GroupMetrics[];
 ocr:Metrics;native_only:Metrics;ocr_native_precision_gap:number|null;
 event_family_precision_spread:number|null;gates:Gate[];
 all_declared_gates_passed:boolean;issuer_identity_verified:false;
 reviewer_identity_authenticated:false;independent_real_world_accuracy_proven:false;
 release_approved:false;limitations:string[]};
export type LoadedEvidence={value:EvidenceSet;datasetSha256:string};
export type LoadedPlan={value:UncertaintyPlan;planSha256:string};
export class UncertaintyBrowserError extends Error{
 constructor(message:string){super(message);this.name='UncertaintyBrowserError';}
}
const DATA_FIELDS=['kind','schema_version','corpus_sha256','split_sha256','rows',
 'issuer_identity_verified','reviewer_identity_authenticated',
 'real_world_accuracy_proven','release_approved'];
const ROW_FIELDS=['case_id','event_family','issuer_id','original_sha256',
 'revised_sha256','cohort','human_result','machine_result','ocr_involved',
 'source_type','exact_source_replay_recorded'];
const THRESHOLD_FIELDS=['min_heldout_cases','min_event_families','min_source_issuers',
 'min_resolved_fraction','min_confirmed_precision_lower_95',
 'min_material_recall_lower_95','max_unsupported_confirmed','max_ocr_precision_gap',
 'max_group_precision_spread','require_independent_real_sources','require_all_source_replay'];
const PLAN_FIELDS=['kind','schema_version','corpus_sha256','split_sha256',
 'dataset_sha256','thresholds','operator_predeclared','note','release_approved'];
const HASH=/^[a-f0-9]{64}$/u;
const TOKEN=/^[a-z][a-z0-9_-]{0,63}$/u;
const COHORTS=new Set(['development','heldout']);
const HUMAN=new Set(['material_change','same_requirement','unresolved']);
const MACHINE=new Set(['confirmed_change','possible_change','unmatched']);
const SOURCES=new Set(['synthetic_fixture','independently_reviewed']);
const Z=1.959963984540054;
const LIMITATIONS=[
 'Wilson intervals quantify finite-sample uncertainty, not model calibration.',
 'Recorded human reviews and source fingerprints do not authenticate issuers.',
 'Individually grouped event families may not represent future notice types.',
 'Synthetic regression rows cannot be treated as held-out real-world performance.',
 'Passing declared thresholds never grants publication or deployment approval.',
];
function guard(ok:unknown,message:string):asserts ok{
 if(!ok)throw new UncertaintyBrowserError(message);
}
function record(value:unknown):value is Record<string,unknown>{
 return value!==null&&typeof value==='object'&&!Array.isArray(value)&&
  Object.getPrototypeOf(value)===Object.prototype;
}
function shape(value:unknown,fields:readonly string[],label:string):asserts value is Record<string,unknown>{
 guard(record(value),`Invalid ${label}`);
 guard(Object.keys(value).length===fields.length&&fields.every(field=>Object.hasOwn(value,field)),
  `Invalid ${label} fields`);
}
function hash(value:unknown,label:string):asserts value is string{
 guard(typeof value==='string'&&HASH.test(value),`Invalid ${label} fingerprint`);
}
function token(value:unknown,label:string):asserts value is string{
 guard(typeof value==='string'&&TOKEN.test(value),`Invalid ${label} token`);
}
function count(value:unknown,label:string,max:number):asserts value is number{
 guard(typeof value==='number'&&Number.isSafeInteger(value)&&value>=0&&value<=max,
  `Invalid ${label} count`);
}
function rate(value:unknown,label:string):asserts value is number{
 guard(typeof value==='number'&&Number.isFinite(value)&&value>=0&&value<=1,
  `Invalid ${label} rate`);
}
function literalFalse(value:unknown,label:string):void{
 guard(value===false,`${label} asserts unsupported authority`);
}
export function validateEvidenceSet(value:unknown):EvidenceSet{
 shape(value,DATA_FIELDS,'uncertainty evidence dataset');
 guard(value.kind==='noticebridge-private-uncertainty-evidence-set'&&
  value.schema_version===1,'Unknown uncertainty evidence protocol');
 hash(value.corpus_sha256,'corpus');hash(value.split_sha256,'frozen split');
 for(const key of ['issuer_identity_verified','reviewer_identity_authenticated',
  'real_world_accuracy_proven','release_approved'])literalFalse(value[key],key);
 guard(Array.isArray(value.rows)&&value.rows.length>=1&&value.rows.length<=20000,
  'Uncertainty dataset case budget exceeded');
 const cases=new Set<string>();const pairs=new Set<string>();
 const familyCohorts=new Map<string,Cohort>();const issuers=new Set<string>();
 for(const candidate of value.rows){
  shape(candidate,ROW_FIELDS,'uncertainty evidence row');
  token(candidate.case_id,'case ID');token(candidate.event_family,'event family');
  token(candidate.issuer_id,'source issuer');
  hash(candidate.original_sha256,'original PDF');hash(candidate.revised_sha256,'revised PDF');
  guard(candidate.original_sha256!==candidate.revised_sha256,
   'Identical source PDF bytes are not a revision comparison');
  guard(!cases.has(candidate.case_id),'Duplicate uncertainty case ID');
  cases.add(candidate.case_id);
  const pair=`${candidate.original_sha256}:${candidate.revised_sha256}`;
  guard(!pairs.has(pair),'Duplicate PDF pair may inflate statistical evidence');
  pairs.add(pair);
  guard(COHORTS.has(candidate.cohort as string),'Invalid evaluation cohort');
  guard(HUMAN.has(candidate.human_result as string),'Invalid human ground truth');
  guard(MACHINE.has(candidate.machine_result as string),'Invalid machine label');
  guard(SOURCES.has(candidate.source_type as string),'Invalid source provenance');
  guard(typeof candidate.ocr_involved==='boolean'&&
   typeof candidate.exact_source_replay_recorded==='boolean','Invalid source replay flags');
  const previous=familyCohorts.get(candidate.event_family);
  guard(previous===undefined||previous===candidate.cohort,
   'Event family leaked between development and held-out data');
  familyCohorts.set(candidate.event_family,candidate.cohort as Cohort);
  issuers.add(candidate.issuer_id);
 }
 guard(familyCohorts.size<=5000&&issuers.size<=1000,'Issuer/family group limit exceeded');
 return value as EvidenceSet;
}
export function validateThresholds(value:unknown):Thresholds{
 shape(value,THRESHOLD_FIELDS,'declared uncertainty thresholds');
 for(const field of ['min_heldout_cases','min_event_families','min_source_issuers',
  'max_unsupported_confirmed'])count(value[field],field,
   field==='min_event_families'?5000:field==='min_source_issuers'?1000:20000);
 for(const field of ['min_resolved_fraction','min_confirmed_precision_lower_95',
  'min_material_recall_lower_95','max_ocr_precision_gap','max_group_precision_spread']){
  rate(value[field],field);
 }
 guard(typeof value.require_independent_real_sources==='boolean'&&
  typeof value.require_all_source_replay==='boolean','Invalid source requirements');
 return value as Thresholds;
}
export async function validatePlan(value:unknown,loaded:LoadedEvidence,
 rawBytes:Uint8Array):Promise<LoadedPlan>{
 shape(value,PLAN_FIELDS,'predeclared uncertainty plan');
 guard(value.kind==='noticebridge-predeclared-uncertainty-plan'&&
  value.schema_version===1,'Unsupported uncertainty plan version');
 guard(value.corpus_sha256===loaded.value.corpus_sha256&&
  value.split_sha256===loaded.value.split_sha256&&
  value.dataset_sha256===loaded.datasetSha256,
  'Uncertainty policy refers to a different frozen source dataset');
 guard(value.operator_predeclared===true&&value.release_approved===false,
  'Uncertainty threshold plan cannot certify predeclaration or publication');
 guard(typeof value.note==='string'&&value.note.length>=1&&value.note.length<=500,
  'Invalid threshold-plan note');
 validateThresholds(value.thresholds);
 const raw=unframeCanonicalJson(rawBytes);
 // The Python CLI writes canonical JSON. Hash those exact bytes so binary
 // floating-point reserialization cannot rewrite the declared policy digest.
 guard(raw.byteLength<=16*1024*1024,'Uncertainty plan exceeds byte budget');
 return {value:value as UncertaintyPlan,planSha256:await sha256(raw)};
}
export async function importEvidenceSet(file:File):Promise<LoadedEvidence>{
 const {value}=await loadJsonFile(file,16*1024*1024);
 const dataset=validateEvidenceSet(value);
 return {value:dataset,datasetSha256:await canonicalReviewDigest(dataset)};
}
export async function importPlan(file:File,loaded:LoadedEvidence):Promise<LoadedPlan>{
 const {value,raw}=await loadJsonFile(file,16*1024*1024);
 return validatePlan(value,loaded,raw);
}
function round8(value:number):number{return Math.round((value+Number.EPSILON)*1e8)/1e8;}
export function wilson(success:number,total:number):Interval{
 count(success,'Wilson successes',20000);count(total,'Wilson cases',20000);
 guard(success<=total,'Wilson successes exceed cases');
 if(total===0)return {numerator:success,denominator:total,point:null,lower_95:null,upper_95:null};
 const p=success/total,zz=Z*Z,denominator=1+zz/total;
 const midpoint=(p+zz/(2*total))/denominator;
 const half=Z*Math.sqrt((p*(1-p)+zz/(4*total))/total)/denominator;
 return {numerator:success,denominator:total,point:round8(p),
  lower_95:round8(Math.max(0,midpoint-half)),upper_95:round8(Math.min(1,midpoint+half))};
}
export function confusion(rows:readonly EvidenceRow[]):Confusion{
 const result:Confusion={evaluated:0,true_positive:0,false_positive:0,false_negative:0,
  true_negative:0,selective_abstentions:0,unresolved_human:0};
 for(const row of rows){
  if(row.human_result==='unresolved'){result.unresolved_human++;continue;}
  result.evaluated++;
  const positive=row.human_result==='material_change';
  const claimed=row.machine_result==='confirmed_change';
  if(claimed&&positive)result.true_positive++;
  else if(claimed)result.false_positive++;
  else if(positive)result.false_negative++;
  else result.true_negative++;
  if(!claimed)result.selective_abstentions++;
 }
 return result;
}
export function metrics(rows:readonly EvidenceRow[]):Metrics{
 const c=confusion(rows);
 return {cases:rows.length,confusion:c,
  confirmed_precision:wilson(c.true_positive,c.true_positive+c.false_positive),
  material_recall:wilson(c.true_positive,c.true_positive+c.false_negative),
  selective_abstention:wilson(c.selective_abstentions,c.evaluated),
  human_resolution_fraction:wilson(c.evaluated,rows.length),
  issuer_identity_verified:false,reviewer_identity_authenticated:false,
  real_world_accuracy_proven:false};
}
function tally<T extends string>(values:readonly T[]):Record<string,number>{
 const counts:Record<string,number>={};
 for(const value of values)counts[value]=(counts[value]??0)+1;
 return Object.fromEntries(Object.entries(counts).sort(([a],[b])=>a.localeCompare(b)));
}
function groups(rows:readonly EvidenceRow[],field:'event_family'|'issuer_id'):GroupMetrics[]{
 const sets=new Map<string,EvidenceRow[]>();
 for(const row of rows)sets.set(row[field],[...(sets.get(row[field])??[]),row]);
 return [...sets].sort(([a],[b])=>a.localeCompare(b)).map(([name,entries])=>({
  name,...metrics(entries),source_type_counts:tally(entries.map(row=>row.source_type)),
  ocr_case_count:entries.filter(row=>row.ocr_involved).length,
 }));
}
function gate(name:string,observed:number|boolean|null,required:number|boolean,
 comparison:'ge'|'le'|'eq',reason:string):Gate{
 const passed=observed!==null&&(
  typeof observed==='boolean'||typeof required==='boolean'
   ?typeof observed==='boolean'&&observed===required
   :comparison==='ge'?observed>=required:
    comparison==='le'?observed<=required:observed===required);
 return {name,passed,observed,required,comparison,reason};
}
function gap(a:Metrics,b:Metrics):number|null{
 const x=a.confirmed_precision.point,y=b.confirmed_precision.point;
 return x===null||y===null?null:round8(Math.abs(x-y));
}
function spread(rows:GroupMetrics[]):number|null{
 const values=rows.map(row=>row.confirmed_precision.point)
  .filter((number):number is number=>number!==null);
 return values.length<2?null:round8(Math.max(...values)-Math.min(...values));
}
export function computeUncertainty(dataset:EvidenceSet,plan:UncertaintyPlan,
 datasetSha256:string,planSha256:string):UncertaintyResult{
 const heldout=dataset.rows.filter(row=>row.cohort==='heldout');
 const development=dataset.rows.filter(row=>row.cohort==='development');
 const micro=metrics(heldout);
 const by_event_family=groups(heldout,'event_family');
 const by_issuer=groups(heldout,'issuer_id');
 const ocr=metrics(heldout.filter(row=>row.ocr_involved));
 const native_only=metrics(heldout.filter(row=>!row.ocr_involved));
 const ocr_native_precision_gap=gap(ocr,native_only);
 const event_family_precision_spread=spread(by_event_family);
 const source_type_counts=tally(heldout.map(row=>row.source_type));
 const heldout_source_replay_count=heldout.filter(row=>row.exact_source_replay_recorded).length;
 const real_sources=heldout.length>0&&source_type_counts.independently_reviewed===heldout.length;
 const source_replay=heldout.length>0&&heldout_source_replay_count===heldout.length;
 const unreviewed_confirmed=heldout.filter(row=>row.human_result==='unresolved'&&
  row.machine_result==='confirmed_change').length;
 const lim=plan.thresholds;
 const gates:Gate[]=[
  gate('minimum_heldout_cases',heldout.length,lim.min_heldout_cases,'ge',
   'More independent held-out cases reduce small-sample uncertainty.'),
  gate('minimum_event_families',by_event_family.length,lim.min_event_families,'ge',
   'Events must remain separate between development and held-out datasets.'),
  gate('minimum_issuers',by_issuer.length,lim.min_source_issuers,'ge',
   'A single source issuer cannot characterize cross-issuer reliability.'),
  gate('minimum_human_resolved_fraction',micro.human_resolution_fraction.point,
   lim.min_resolved_fraction,'ge',
   'Unresolved human labels are excluded from precision and recall.'),
  gate('confirmed_precision_wilson_lower_95',micro.confirmed_precision.lower_95,
   lim.min_confirmed_precision_lower_95,'ge',
   'Use the 95% Wilson lower bound, not the observed point precision.'),
  gate('material_change_recall_wilson_lower_95',micro.material_recall.lower_95,
   lim.min_material_recall_lower_95,'ge',
   'Use the 95% Wilson lower bound, not the observed point recall.'),
  gate('unsupported_confirmed_changes',micro.confusion.false_positive,
   lim.max_unsupported_confirmed,'le',
   'A machine-confirmed change without matching human label is unsupported.'),
  gate('unreviewed_machine_confirmations',unreviewed_confirmed,0,'le',
   'Never treat a machine-confirmed value as verified when human labeling is unresolved.'),
  gate('ocr_vs_native_precision_gap',ocr_native_precision_gap,
   lim.max_ocr_precision_gap,'le',
   'If either subgroup lacks confirmed predictions, the gap is unknown.'),
  gate('event_family_precision_spread',event_family_precision_spread,
   lim.max_group_precision_spread,'le',
   'Compare more than one event-family precision; absent denominators stay unknown.'),
  gate('independent_real_sources',lim.require_independent_real_sources?real_sources:true,
   true,'eq','Synthetic fixtures cannot establish accuracy on genuine notices.'),
  gate('every_heldout_source_replayed',lim.require_all_source_replay?source_replay:true,
   true,'eq','PDF byte fingerprints need separately recorded local replay.'),
 ];
 return {kind:'noticebridge-private-uncertainty-assessment',schema_version:1,
  corpus_sha256:dataset.corpus_sha256,split_sha256:dataset.split_sha256,
  dataset_sha256:datasetSha256,plan_sha256:planSha256,
  heldout_cases:heldout.length,development_cases_not_scored:development.length,
  event_family_count:by_event_family.length,issuer_count:by_issuer.length,
  grouping_conflicts_detected:0,heldout_source_type_counts:source_type_counts,
  heldout_source_replay_count,micro,by_event_family,by_issuer,ocr,native_only,
  ocr_native_precision_gap,event_family_precision_spread,gates,
  all_declared_gates_passed:gates.every(row=>row.passed),
  issuer_identity_verified:false,reviewer_identity_authenticated:false,
  independent_real_world_accuracy_proven:false,release_approved:false,
  limitations:[...LIMITATIONS]};
}
function same(a:unknown,b:unknown):boolean{
 if(a===b)return true;
 if(Array.isArray(a)||Array.isArray(b)){
  return Array.isArray(a)&&Array.isArray(b)&&a.length===b.length&&
   a.every((value,i)=>same(value,b[i]));
 }
 if(record(a)||record(b)){
  return record(a)&&record(b)&&Object.keys(a).length===Object.keys(b).length&&
   Object.keys(a).every(key=>Object.hasOwn(b,key)&&same(a[key],b[key]));
 }
 return false;
}
export function validateUncertaintyResult(value:unknown,loaded:LoadedEvidence,
 planned:LoadedPlan):UncertaintyResult{
 const expected=computeUncertainty(loaded.value,planned.value,
  loaded.datasetSha256,planned.planSha256);
 guard(same(value,expected),
  'Assessment differs from an independent replay of the frozen source dataset and policy');
 return expected;
}
export async function importUncertaintyResult(file:File,loaded:LoadedEvidence,
 planned:LoadedPlan):Promise<UncertaintyResult>{
 const {value}=await loadJsonFile(file,16*1024*1024);
 return validateUncertaintyResult(value,loaded,planned);
}
export function uncertaintySummary(result:UncertaintyResult){
 return {kind:'noticebridge-uncertainty-browser-summary',
  corpus_sha256:result.corpus_sha256,split_sha256:result.split_sha256,
  dataset_sha256:result.dataset_sha256,plan_sha256:result.plan_sha256,
  heldout_cases:result.heldout_cases,issuer_count:result.issuer_count,
  event_family_count:result.event_family_count,
  confirmed_precision:result.micro.confirmed_precision,
  material_change_recall:result.micro.material_recall,
  unresolved_human:result.micro.confusion.unresolved_human,
  failed_gates:result.gates.filter(row=>!row.passed).map(row=>row.name),
  issuer_identity_verified:false,reviewer_identity_authenticated:false,
  real_world_accuracy_proven:false,release_approved:false};
}
