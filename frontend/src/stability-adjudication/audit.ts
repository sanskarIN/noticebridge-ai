/** Strict offline replay of a third, independent human source adjudication.
 *
 * This coordinator-only reader requires the first-round reconciliation,
 * private case mapping, exact blank blinded packet, completed third form, and
 * recorded adjudication result. It recomputes all conclusions and hashes in
 * browser memory instead of trusting the saved outcome or its counters.
 *
 * Hash links are consistency checks, not cryptographic attestations of people,
 * official issuers, or release status. Keep the coordinator inputs private.
 */
import {loadJsonFile,sha256,ReviewJsonError} from '../independent-review/json.ts';
import {canonicalDigest} from '../comparison-drift/drift.ts';
import {validatePacket,validateCompletedPacket,type InspectionPacket,type InspectionAnswer} from '../stability-inspection/protocol.ts';

export const INDEX_KIND='noticebridge-private-stability-adjudication';
export const RESULT_KIND='noticebridge-private-stability-adjudication-result';
export const FIRST_KIND='noticebridge-private-stability-inspection-result';
export type SourceRole='original'|'revised';
export type Outcome='adjudicated_source_match'|'adjudicated_source_issue'|'adjudicator_uncertain';
export type FirstOutcome='agreement'|'agreed_uncertainty'|'reviewer_disagreement';
export type CaseIndex={case_id:string;evidence_sha256:string;first_round_outcome:FirstOutcome};
export type AdjudicationIndex={kind:typeof INDEX_KIND;schema_version:1;
 source_fingerprints:Record<SourceRole,string>;analysis_series_sha256:string;
 first_round_sha256:string;case_count:number;cases:CaseIndex[];
 case_map_sha256:string;blinded_packet_sha256:string;
 authority_verified:false;release_approved:false};
export type FirstCase={case_id:string;evidence_sha256:string;outcome:FirstOutcome};
export type FirstRound={kind:typeof FIRST_KIND;schema_version:1;
 source_fingerprints:Record<SourceRole,string>;analysis_series_sha256:string;
 case_count:number;outcomes:FirstCase[];[key:string]:unknown};
export type AdjudicatedCase={case_id:string;evidence_sha256:string;outcome:Outcome;
 needs_source_correction:boolean;needs_further_human_review:boolean;
 source_authority_verified:false};
export type AdjudicationResult={kind:typeof RESULT_KIND;schema_version:1;
 source_fingerprints:Record<SourceRole,string>;analysis_series_sha256:string;
 first_round_sha256:string;case_count:number;counts:Record<Outcome,number>;
 outcomes:AdjudicatedCase[];human_review_required:boolean;
 official_authority_verified:false;release_approved:false;limitations:string[]};
export type VerifiedAdjudication={index:AdjudicationIndex;first:FirstRound;
 blank:InspectionPacket;completed:InspectionPacket;result:AdjudicationResult;
 reviewed:number;source_defects:number;human_review_required:boolean};
export type SafeAdjudicationSummary={kind:string;case_count:number;
 source_fingerprints:Record<SourceRole,string>;analysis_series_sha256:string;
 counts:Record<Outcome,number>;human_review_required:boolean;
 official_authority_verified:false;release_approved:false};
export class AdjudicationAuditError extends Error {
 constructor(message:string){super(message);this.name='AdjudicationAuditError';}
}

function need(condition:unknown,reason:string):asserts condition{
 if(!condition)throw new AdjudicationAuditError(reason);
}
function object(value:unknown,label:string):Record<string,unknown>{
 need(!!value&&typeof value==='object'&&!Array.isArray(value),`${label} must be an object`);
 return value as Record<string,unknown>;
}
function exact(value:unknown,fields:readonly string[],label:string):Record<string,unknown>{
 const record=object(value,label);
 need(Object.keys(record).length===fields.length&&fields.every(k=>Object.hasOwn(record,k)),
  `${label} has unsupported fields`);
 return record;
}
function array(value:unknown,min:number,max:number,label:string):unknown[]{
 need(Array.isArray(value)&&value.length>=min&&value.length<=max,
  `${label} has an unsupported number of entries`);
 return value;
}
function integer(value:unknown,minimum:number,maximum:number,label:string):number{
 need(typeof value==='number'&&Number.isSafeInteger(value)&&
  value>=minimum&&value<=maximum,`${label} is not a valid bounded integer`);
 return value;
}
function digest(value:unknown,label:string):string{
 need(typeof value==='string'&&/^[0-9a-f]{64}$/u.test(value),`${label} is not a SHA-256 hex digest`);
 return value;
}
function fingerprintPair(value:unknown,label:string):Record<SourceRole,string>{
 const row=exact(value,['original','revised'],label);
 return {original:digest(row.original,`${label} original`),
  revised:digest(row.revised,`${label} revised`)};
}
/** The historical source-review packets preserved integral PDF coordinates as
 * JSON integers, unlike the drift normalizer that explicitly stores 40.0.
 * Accept either of those documented Python source numeric serializations.
 * SHA-256 still binds the complete selected JSON value to the index.
 */
function rawPythonJson(value:unknown):string{
 if(value===null)return 'null';
 if(typeof value==='string')return JSON.stringify(value);
 if(typeof value==='boolean')return value?'true':'false';
 if(typeof value==='number'){
  need(Number.isFinite(value),'Cannot hash a nonfinite JSON number');
  return JSON.stringify(value);
 }
 if(Array.isArray(value))return `[${value.map(rawPythonJson).join(',')}]`;
 const r=object(value,'Canonical review source');
 return `{${Object.keys(r).sort().map(key=>`${JSON.stringify(key)}:${rawPythonJson(r[key])}`).join(',')}}`;
}
export async function canonicalReviewDigest(value:unknown):Promise<string>{
 return sha256(new TextEncoder().encode(rawPythonJson(value)));
}
async function matchesSourceDigest(value:unknown,expected:string):Promise<boolean>{
 return await canonicalReviewDigest(value)===expected||await canonicalDigest(value)===expected;
}
function equal(left:unknown,right:unknown,label:string):void{
 need(rawPythonJson(left)===rawPythonJson(right),`${label} does not match the source`);
}
function literal(value:unknown,expected:unknown,label:string):void{
 need(value===expected,`Unsupported ${label}`);
}
function caseId(value:unknown):string{
 need(typeof value==='string'&&/^inspection-[0-9a-f]{24}$/u.test(value),
  'Invalid private case ID');return value;
}
function outcome(value:unknown,options:readonly string[],label:string):string{
 need(typeof value==='string'&&options.includes(value),`Unsupported ${label}`);
 return value;
}
export function validateIndex(value:unknown):AdjudicationIndex{
 const row=exact(value,['kind','schema_version','source_fingerprints',
  'analysis_series_sha256','first_round_sha256','case_count','cases','case_map_sha256',
  'blinded_packet_sha256','authority_verified','release_approved'],'Private coordinator index');
 literal(row.kind,INDEX_KIND,'index protocol');literal(row.schema_version,1,'index version');
 literal(row.authority_verified,false,'authority claim');
 literal(row.release_approved,false,'release claim');
 const fingerprints=fingerprintPair(row.source_fingerprints,'Index source fingerprints');
 const series=digest(row.analysis_series_sha256,'Analysis series');
 const first=digest(row.first_round_sha256,'First review round');
 const map=digest(row.case_map_sha256,'Private case mapping');
 const blank=digest(row.blinded_packet_sha256,'Blinded review packet');
 const raw=array(row.cases,1,200,'Adjudication case mapping');
 const count=integer(row.case_count,1,200,'Adjudication count');
 need(count===raw.length,'Adjudication count and cases differ');
 const seen=new Set<string>();
 const cases:CaseIndex[]=raw.map((value,index)=>{
  const item=exact(value,['case_id','evidence_sha256','first_round_outcome'],
   `Coordinator case ${index+1}`);
  const id=caseId(item.case_id);
  need(!seen.has(id),'Duplicate coordinator case ID');seen.add(id);
  const firstOutcome=outcome(item.first_round_outcome,
   ['agreed_uncertainty','reviewer_disagreement'],'earlier human disagreement');
  return {case_id:id,evidence_sha256:digest(item.evidence_sha256,'Source evidence identity'),
   first_round_outcome:firstOutcome as FirstOutcome};
 });
 return {kind:INDEX_KIND,schema_version:1,source_fingerprints:fingerprints,
  analysis_series_sha256:series,first_round_sha256:first,case_count:count,cases,
  case_map_sha256:map,blinded_packet_sha256:blank,
  authority_verified:false,release_approved:false};
}
export function validateFirstRound(value:unknown):FirstRound{
 const row=exact(value,['kind','schema_version','source_fingerprints',
  'analysis_series_sha256','case_count','counts','outcomes','human_review_required',
  'official_authority_verified','release_approved','limitations'],'Earlier human reconciliation');
 literal(row.kind,FIRST_KIND,'earlier human review protocol');
 literal(row.schema_version,1,'earlier human review version');
 literal(row.official_authority_verified,false,'earlier authority claim');
 literal(row.release_approved,false,'earlier release claim');
 const fingerprints=fingerprintPair(row.source_fingerprints,'Earlier source fingerprints');
 digest(row.analysis_series_sha256,'Earlier analysis series');
 const total=integer(row.case_count,1,200,'Earlier case count');
 const rows=array(row.outcomes,total,total,'Earlier human outcomes');
 const seen=new Set<string>();
 const counted={agreement:0,agreed_uncertainty:0,reviewer_disagreement:0};
 for(const item of rows){
  const raw=object(item,'Earlier human outcome');const id=caseId(raw.case_id);
  need(!seen.has(id),'Duplicate earlier human outcome');seen.add(id);
  digest(raw.evidence_sha256,'Earlier source evidence identity');
  const status=outcome(raw.outcome,Object.keys(counted),'Earlier human decision') as FirstOutcome;
  counted[status]+=1;
 }
 const counters=exact(row.counts,Object.keys(counted),'Earlier outcome counters');
 for(const [name,number] of Object.entries(counted)){
  literal(integer(counters[name],0,total,`Earlier ${name} count`),number,
   `Earlier ${name} count`);
 }
 need(typeof row.human_review_required==='boolean','Earlier review required flag invalid');
 array(row.limitations,1,12,'Earlier limitations');
 return {...row,kind:FIRST_KIND,schema_version:1,source_fingerprints:fingerprints,
  analysis_series_sha256:row.analysis_series_sha256 as string,case_count:total,
  outcomes:rows as FirstCase[]};
}
export function validateResult(value:unknown):AdjudicationResult{
 const row=exact(value,['kind','schema_version','source_fingerprints',
  'analysis_series_sha256','first_round_sha256','case_count','counts','outcomes',
  'human_review_required','official_authority_verified','release_approved',
  'limitations'],'Third-round recorded result');
 literal(row.kind,RESULT_KIND,'adjudication protocol');
 literal(row.schema_version,1,'adjudication version');
 literal(row.official_authority_verified,false,'adjudication source authority');
 literal(row.release_approved,false,'adjudication release approval');
 const fingerprints=fingerprintPair(row.source_fingerprints,'Result PDF fingerprints');
 const series=digest(row.analysis_series_sha256,'Result analysis series');
 const first=digest(row.first_round_sha256,'Linked first-round result');
 const count=integer(row.case_count,1,200,'Result source case count');
 const raw=array(row.outcomes,count,count,'Adjudicated source cases');
 const counts:Record<Outcome,number>={adjudicated_source_match:0,
  adjudicated_source_issue:0,adjudicator_uncertain:0};
 const ids=new Set<string>();
 const outcomes:AdjudicatedCase[]=raw.map(item=>{
  const r=exact(item,['case_id','evidence_sha256','outcome',
   'needs_source_correction','needs_further_human_review',
   'source_authority_verified'],'Recorded source inspection');
  const id=caseId(r.case_id);need(!ids.has(id),'Repeated adjudication case');ids.add(id);
  digest(r.evidence_sha256,'Recorded source identity');
  const state=outcome(r.outcome,Object.keys(counts),'Adjudicated source outcome') as Outcome;
  literal(r.source_authority_verified,false,'Per-case source authority');
  literal(r.needs_source_correction,state==='adjudicated_source_issue','Correction flag');
  literal(r.needs_further_human_review,state!=='adjudicated_source_match','Review flag');
  counts[state]+=1;
  return r as AdjudicatedCase;
 });
 const saved=exact(row.counts,Object.keys(counts),'Adjudication outcome counts');
 for(const [name,value] of Object.entries(counts)){
  literal(integer(saved[name],0,count,`Recorded ${name}`),value,`Recorded ${name}`);
 }
 literal(row.human_review_required,outcomes.some(item=>item.needs_further_human_review),
  'Human review required count');
 const limitations=array(row.limitations,3,3,'Recorded limitations');
 for(const line of limitations){need(typeof line==='string'&&line.length<=500&&
   line.length>0,'Recorded limitation text invalid');}
 return {kind:RESULT_KIND,schema_version:1,source_fingerprints:fingerprints,
  analysis_series_sha256:series,first_round_sha256:first,case_count:count,
  counts,human_review_required:row.human_review_required as boolean,outcomes,
  official_authority_verified:false,release_approved:false,limitations:limitations as string[]};
}

export async function replayAdjudication(indexRaw:unknown,firstRaw:unknown,
 blankRaw:unknown,completedRaw:unknown,resultRaw:unknown):Promise<VerifiedAdjudication>{
 const index=validateIndex(indexRaw);
 const first=validateFirstRound(firstRaw);
 const blank=await validatePacket(blankRaw);
 const completed=validateCompletedPacket(blank,completedRaw);
 const saved=validateResult(resultRaw);
 need(blank.reviewer_slot==='adjudicator'&&completed.reviewer_slot==='adjudicator',
  'Only an independent third-review packet is accepted');
 need(blank.completed===false&&completed.completed===true,
  'First packet must be blank and third reviewer must complete every inspection');
 need(blank.authority_verified===false&&completed.authority_verified===false&&
  blank.reanalysis_claims_disclosed===false&&completed.reanalysis_claims_disclosed===false,
  'Third-review packet exposed machine output or claimed authority');
 need(blank.case_count===index.case_count&&completed.case_count===index.case_count,
  'Selected case count differs from the blinded packet');
 equal(blank.source_fingerprints,index.source_fingerprints,'Source pair fingerprints');
 equal(first.source_fingerprints,index.source_fingerprints,'Earlier source fingerprints');
 equal(saved.source_fingerprints,index.source_fingerprints,'Result source fingerprints');
 literal(first.analysis_series_sha256,index.analysis_series_sha256,'Earlier analysis series');
 literal(saved.analysis_series_sha256,index.analysis_series_sha256,'Recorded analysis series');
 literal(saved.first_round_sha256,index.first_round_sha256,'Linked human review');
 need(await matchesSourceDigest(firstRaw,index.first_round_sha256),
  'First-round decisions differ from the adjudication origin');
 need(await matchesSourceDigest(index.cases,index.case_map_sha256),
  'Private selected cases differ from the adjudication index');
 need(await matchesSourceDigest(blankRaw,index.blinded_packet_sha256),
  'Blinded packet does not match the coordinator fingerprint');
 const sourceItems=new Map(first.outcomes.map(item=>[item.case_id,item]));
 const originalCaseIds=new Set(blank.cases.map(item=>item.case_id));
 const chosenIds=new Set(index.cases.map(item=>item.case_id));
 need(originalCaseIds.size===index.case_count&&chosenIds.size===index.case_count,
  'Blinded cases do not match the private index');
 for(const caseItem of index.cases){
  const earlier=sourceItems.get(caseItem.case_id);
  need(earlier&&earlier.evidence_sha256===caseItem.evidence_sha256&&
   earlier.outcome===caseItem.first_round_outcome&&
   caseItem.first_round_outcome!=='agreement',
   'Selected adjudication case did not need human reinspection');
  need(originalCaseIds.has(caseItem.case_id),'Blinded packet omitted a selected case');
 }
 // The coordinator must account for *every* unresolved first-round case.
 const unresolved=first.outcomes.filter(item=>item.outcome!=='agreement');
 need(unresolved.length===chosenIds.size&&unresolved.every(item=>chosenIds.has(item.case_id)),
  'The coordinator omitted an unresolved first-round source case');
 equal(blank.cases,completed.cases,'Adjudicator source quotations');
 equal(blank.source_fingerprints,completed.source_fingerprints,
  'Completed adjudicator source hashes');
 equal(blank.page_counts,completed.page_counts,'Completed adjudicator page counts');
 equal(blank.answers.map(item=>item.case_id),completed.answers.map(item=>item.case_id),
  'Adjudicator answer order');
 need(blank.answers.every(item=>item.quotation_check==='unanswered'&&
  item.meaning_check==='unanswered'&&item.source_visually_inspected===false&&item.note===''),
  'Third-review original packet is not an unmodified blank questionnaire');
 const entries=new Map<string,InspectionAnswer>();
 for(const answer of completed.answers){
  need(answer.source_visually_inspected&&answer.quotation_check!=='unanswered'&&
   answer.meaning_check!=='unanswered','Adjudicator did not inspect every source');
  entries.set(answer.case_id,answer);
 }
 const generated:AdjudicatedCase[]=index.cases.map(item=>{
  const answer=entries.get(item.case_id);
  need(answer,'An adjudication source decision was not recorded');
  const outcome:Outcome=answer.quotation_check==='uncertain'||
   answer.meaning_check==='uncertain'?'adjudicator_uncertain':
   answer.quotation_check==='absent'||answer.meaning_check==='different_requirement'?
   'adjudicated_source_issue':'adjudicated_source_match';
  return {case_id:item.case_id,evidence_sha256:item.evidence_sha256,outcome,
   needs_source_correction:outcome==='adjudicated_source_issue',
   needs_further_human_review:outcome!=='adjudicated_source_match',
   source_authority_verified:false};
 });
 equal(saved.outcomes,generated,'Saved adjudication conclusions');
 const counts:Record<Outcome,number>={adjudicated_source_match:0,
  adjudicated_source_issue:0,adjudicator_uncertain:0};
 for(const entry of generated)counts[entry.outcome]+=1;
 equal(saved.counts,counts,'Adjudication result counters');
 literal(saved.human_review_required,generated.some(r=>r.needs_further_human_review),
  'Human review required after independent adjudication');
 return {index,first,blank,completed,result:saved,reviewed:generated.length,
  source_defects:counts.adjudicated_source_issue,
  human_review_required:saved.human_review_required};
}
export function quoteFreeSummary(value:VerifiedAdjudication):SafeAdjudicationSummary{
 return {kind:value.result.kind,case_count:value.result.case_count,
  source_fingerprints:{...value.result.source_fingerprints},
  analysis_series_sha256:value.result.analysis_series_sha256,
  counts:{...value.result.counts},human_review_required:value.human_review_required,
  official_authority_verified:false,release_approved:false};
}
export async function importAdjudicationFiles(files:readonly File[]):Promise<VerifiedAdjudication>{
 need(files.length===5,'Select five private adjudication records in the documented order');
 const values:unknown[]=[];
 for(const file of files){
  try{values.push((await loadJsonFile(file,32*1024*1024)).value);}
  catch(error){
   if(error instanceof ReviewJsonError)throw new AdjudicationAuditError(error.message);
   throw new AdjudicationAuditError('Could not read a private local review record');
  }
 }
 return replayAdjudication(values[0],values[1],values[2],values[3],values[4]);
}
