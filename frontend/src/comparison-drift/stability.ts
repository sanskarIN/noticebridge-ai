/** Standalone browser replay of private comparison-run stability.
 *
 * All source reports must come from the same exact PDF byte fingerprints.
 * The browser reconstructs every signal and output field; imported result
 * summaries are never trusted without their full input report series.
 */
import {loadJsonFile,ReviewJsonError} from '../independent-review/json.ts';
import {
 canonicalDigest,normalizeReport,type ReportView,type SourceDocument,
 type SourcePage,type FindingRow,
} from './drift.ts';

export const STABILITY_KIND='noticebridge-private-comparison-stability';
export const RISK_FLAGS=[
 'intermittent_evidence','duplicate_evidence','changed_machine_conclusion',
 'status_changed','matching_method_changed','ocr_needs_review',
 'checklist_membership_changed',
] as const;
export type RiskFlag=typeof RISK_FLAGS[number];
export type StabilityOccurrence={run:number;finding_id:string;status:string;
 match_method:string;conclusion_sha256:string;checklist:boolean;ocr_citation_count:number};
export type StabilityRow={evidence_sha256:string;category:string;presence_count:number;
 occurrence_count:number;stable_in_all_runs:boolean;flags:RiskFlag[];
 review_priority:number;human_review_required:boolean;status_history:StabilityOccurrence[];
 source_pages:SourcePage[];source_authority_verified:false};
export type PageQueue={role:'original'|'revised';page:number;
 affected_distinct_evidence:number;ocr_evidence:number;max_severity:number;
 flags:RiskFlag[];source_authority_verified:false};
export type RunMetric={run:number;findings:number;review_tasks:number;coverage:string;
 semantic_assistance:string;warning_count:number;status_counts:Record<string,number>};
export type StabilityAudit={kind:typeof STABILITY_KIND;schema_version:1;
 source_documents:SourceDocument[];run_count:number;run_fingerprints:string[];
 series_sha256:string;run_metrics:RunMetric[];evidence_count:number;
 stable_evidence_count:number;unstable_evidence_count:number;
 risk_counts:Record<RiskFlag,number>;coverage_changed:boolean;warnings_changed:boolean;
 semantic_assistance_changed:boolean;rows:StabilityRow[];review_page_queue:PageQueue[];
 baseline_reviewed_count:number;carry_forward_review_ids:string[];
 review_marks_not_carried:number;latest_review_tasks_pending:number;
 human_review_required:boolean;official_authority_verified:false;release_approved:false;
 limitations:string[]};
export type StabilitySummary={kind:string;run_count:number;series_sha256:string;
 evidence_count:number;unstable_evidence_count:number;latest_review_tasks_pending:number;
 review_marks_not_carried:number;human_review_required:boolean;
 official_authority_verified:false;release_approved:false};
export class StabilityImportError extends Error{
 constructor(message:string){super(message);this.name='StabilityImportError';}
}
function fail(message:string):never{throw new StabilityImportError(message);}
function required(ok:unknown,message:string):asserts ok{if(!ok)fail(message);}
function text(value:unknown,label:string){
 required(typeof value==='string'&&value.length>0&&value.length<=128,label);
 return value;
}
function object(value:unknown,label:string):Record<string,unknown>{
 required(!!value&&typeof value==='object'&&!Array.isArray(value),label);
 return value as Record<string,unknown>;
}
function array(value:unknown,label:string,max:number):unknown[]{
 required(Array.isArray(value)&&value.length<=max,label);
 return value;
}
const PRIORITY:Record<RiskFlag,number>={
 intermittent_evidence:4,duplicate_evidence:5,changed_machine_conclusion:5,
 status_changed:4,matching_method_changed:3,ocr_needs_review:2,
 checklist_membership_changed:4,
};
function equalList(a:unknown[],b:unknown[]):boolean{
 return a.length===b.length&&a.every((v,i)=>v===b[i]);
}
function sourcesEqual(a:SourceDocument[],b:SourceDocument[]):boolean{
 return a.length===b.length&&a.every((value,i)=>{
  const other=b[i];return value.role===other.role&&value.sha256===other.sha256&&
   value.page_count===other.page_count;
 });
}
function countFlags():Record<RiskFlag,number>{
 return {intermittent_evidence:0,duplicate_evidence:0,changed_machine_conclusion:0,
 status_changed:0,matching_method_changed:0,ocr_needs_review:0,
 checklist_membership_changed:0};
}
function selectedIds(value:unknown,findings:FindingRow[]):Set<string>{
 if(value===undefined||value===null)return new Set();
 const ids=array(value,'Invalid earlier review selections',5000);
 const permitted=new Set(findings.map(f=>f.id));
 const selected=new Set<string>();
 for(const item of ids){
  const id=text(item,'Malformed review mark');
  required(/^(f|ai)[1-9][0-9]{0,6}$/u.test(id)&&permitted.has(id)&&
   !selected.has(id),'Review mark is duplicated or does not belong to the first report');
  selected.add(id);
 }
 return selected;
}
function signals(events:StabilityOccurrence[],count:number):RiskFlag[]{
 const byRun=new Map<number,number>();
 for(const event of events)byRun.set(event.run,(byRun.get(event.run)??0)+1);
 const conclusions=new Set(events.map(e=>e.conclusion_sha256));
 const statuses=new Set(events.map(e=>e.status));
 const methods=new Set(events.map(e=>e.match_method));
 const tasks=new Set(events.map(e=>e.checklist));
 const found=new Set<RiskFlag>();
 if(byRun.size!==count)found.add('intermittent_evidence');
 if([...byRun.values()].some(n=>n>1))found.add('duplicate_evidence');
 if(conclusions.size>1)found.add('changed_machine_conclusion');
 if(statuses.size>1)found.add('status_changed');
 if(methods.size>1)found.add('matching_method_changed');
 if(events.some(e=>e.ocr_citation_count>0))found.add('ocr_needs_review');
 if(tasks.size>1)found.add('checklist_membership_changed');
 return RISK_FLAGS.filter(flag=>found.has(flag));
}
function pages(rows:StabilityRow[],docs:SourceDocument[]):PageQueue[]{
 type Collect={role:'original'|'revised';page:number;evidence:Set<string>;
  ocr:Set<string>;flags:Set<RiskFlag>;priority:number};
 const values=new Map<string,Collect>();
 const documents=new Map(docs.map(d=>[d.role,d]));
 for(const row of rows){
  for(const source of row.source_pages){
   const doc=documents.get(source.role);
   required(!!doc&&Number.isInteger(source.page)&&source.page>=1&&
    source.page<=doc.page_count,'Evidence page lies outside PDF source');
   const key=`${source.role}:${source.page}`;
   const current=values.get(key)??{role:source.role,page:source.page,evidence:new Set<string>(),
    ocr:new Set<string>(),flags:new Set<RiskFlag>(),priority:0};
   current.evidence.add(row.evidence_sha256);
   if(source.extraction==='ocr')current.ocr.add(row.evidence_sha256);
   row.flags.forEach(flag=>current.flags.add(flag));
   current.priority=Math.max(current.priority,row.review_priority);
   values.set(key,current);
  }
 }
 return [...values.values()].map(row=>({
  role:row.role,page:row.page,affected_distinct_evidence:row.evidence.size,
  ocr_evidence:row.ocr.size,max_severity:row.priority,
  flags:RISK_FLAGS.filter(flag=>row.flags.has(flag)),source_authority_verified:false as const,
 })).sort((a,b)=>b.max_severity-a.max_severity||
  b.affected_distinct_evidence-a.affected_distinct_evidence||
  a.role.localeCompare(b.role)||a.page-b.page);
}
export async function compareStability(reports:ReportView[],
 previousReviews?:unknown):Promise<StabilityAudit>{
 required(Array.isArray(reports)&&reports.length>=2&&reports.length<=16,
  'Provide between two and sixteen complete comparison reports');
 const docs=reports[0].documents;
 required(reports.every(report=>sourcesEqual(docs,report.documents)),
  'Saved comparisons have different PDF fingerprints or page counts');
 const selected=selectedIds(previousReviews,reports[0].findings);
 const sourceKeys=new Map<string,{
  finding:FindingRow;event:StabilityOccurrence}[]>();
 const statusNames=['confirmed_change','possible_change','contradiction','missing_information'];
 const metrics:RunMetric[]=[];
 const digests:string[]=[];
 for(let i=0;i<reports.length;i++){
  const report=reports[i];
  required(report.findings.length<=5000,'Comparison findings exceed extraction budget');
  const checklist=new Set(report.checklist_ids);
  const counts:Object=Object.fromEntries(statusNames.map(status=>[
   status,report.findings.filter(f=>f.status===status).length]));
  metrics.push({run:i+1,findings:report.findings.length,review_tasks:checklist.size,
   coverage:report.coverage,semantic_assistance:report.semantic_assistance,
   warning_count:report.warning_digests.length,status_counts:counts as Record<string,number>});
  digests.push(await canonicalDigest(report));
  for(const finding of report.findings){
   const row={finding,event:{run:i+1,finding_id:finding.id,status:finding.status,
    match_method:finding.method,conclusion_sha256:finding.conclusion_sha256,
    checklist:checklist.has(finding.id),ocr_citation_count:finding.ocr_citation_count}};
   const entries=sourceKeys.get(finding.evidence_sha256)??[];
   entries.push(row);sourceKeys.set(finding.evidence_sha256,entries);
  }
 }
 required(sourceKeys.size<=10000,'Too many distinct evidence identities');
 const rows:StabilityRow[]=[];
 const riskCounts=countFlags();
 const carry:string[]=[];
 let stable=0,unstable=0;
 const firstChecklist=new Set(reports[0].checklist_ids);
 const finalChecklist=new Set(reports[reports.length-1].checklist_ids);
 for(const [hash,records] of [...sourceKeys.entries()].sort(([a],[b])=>a.localeCompare(b))){
  const events=records.map(record=>record.event);
  const flags=signals(events,reports.length);
  flags.forEach(flag=>{riskCounts[flag]+=1;});
  const isStable=flags.length===0;
  if(isStable)stable++;else unstable++;
  const first=events.filter(event=>event.run===1);
  const last=events.filter(event=>event.run===reports.length);
  if(isStable&&first.length===1&&last.length===1&&selected.has(first[0].finding_id)&&
   firstChecklist.has(first[0].finding_id)&&finalChecklist.has(last[0].finding_id)){
   carry.push(last[0].finding_id);
  }
  // Python's max preserves source order for ties, so the FIRST evidence
  // matching the latest run determines its presentation page list.
  const newest=records.reduce((prev,next)=>next.event.run>prev.event.run?next:prev);
  const priority=Math.max(0,...flags.map(flag=>PRIORITY[flag]));
  rows.push({evidence_sha256:hash,category:newest.finding.category,
   presence_count:new Set(events.map(e=>e.run)).size,occurrence_count:events.length,
   stable_in_all_runs:isStable,flags,review_priority:priority,human_review_required:!!flags.length,
   status_history:events,source_pages:newest.finding.source_pages,
   source_authority_verified:false});
 }
 rows.sort((a,b)=>b.review_priority-a.review_priority||
  a.evidence_sha256.localeCompare(b.evidence_sha256));
 const carryIds=[...new Set(carry)].sort();
 const pending=reports[reports.length-1].checklist_ids.filter(id=>!carryIds.includes(id)).length;
 const coverageChanged=reports.slice(1).some(r=>r.coverage!==reports[0].coverage);
 const warningsChanged=reports.slice(1).some(r=>!equalList(r.warning_digests,reports[0].warning_digests));
 const semanticChanged=reports.slice(1).some(
  r=>r.semantic_assistance!==reports[0].semantic_assistance);
 return {kind:STABILITY_KIND,schema_version:1,source_documents:docs,run_count:reports.length,
  run_fingerprints:digests,series_sha256:await canonicalDigest({source_documents:docs,
   run_fingerprints:digests}),run_metrics:metrics,evidence_count:rows.length,
  stable_evidence_count:stable,unstable_evidence_count:unstable,risk_counts:riskCounts,
  coverage_changed:coverageChanged,warnings_changed:warningsChanged,
  semantic_assistance_changed:semanticChanged,rows,review_page_queue:pages(rows,docs),
  baseline_reviewed_count:selected.size,carry_forward_review_ids:carryIds,
  review_marks_not_carried:selected.size-carryIds.length,
  latest_review_tasks_pending:pending,
  human_review_required:!!(unstable||pending||coverageChanged||warningsChanged||semanticChanged),
  official_authority_verified:false,release_approved:false,
  limitations:[
   'The snapshots are machine analysis of the same PDF byte fingerprints, not new notices.',
   'A stored fingerprint is not independent authentication of the publisher.',
   'Source evidence is not re-extracted or revalidated against PDF bytes here.',
   'Stable citations do not prove that all changes were found or that an interpretation is correct.',
   'Human decisions carry forward only when evidence, conclusion and review task are unchanged in all runs.',
  ]};
}
function canonicalJson(value:unknown):string{
 if(value===null)return 'null';
 if(typeof value==='string'||typeof value==='boolean'||typeof value==='number'){
  required(typeof value!=='number'||Number.isFinite(value),'Invalid saved numeric field');
  return JSON.stringify(value);
 }
 if(Array.isArray(value))return `[${value.map(canonicalJson).join(',')}]`;
 const row=object(value,'Saved audit shape');
 return `{${Object.keys(row).sort().map(key=>`${JSON.stringify(key)}:${canonicalJson(row[key])}`).join(',')}}`;
}
export function verifySavedStability(value:unknown,actual:StabilityAudit):void{
 const row=object(value,'Saved stability artifact');
 required(row.kind===STABILITY_KIND&&row.schema_version===1,
  'Saved artifact has an unsupported version');
 required(row.official_authority_verified===false&&row.release_approved===false,
  'Saved artifact claims unsupported source authority or release approval');
 required(canonicalJson(row)===canonicalJson(actual),
  'Saved stability assessment does not match independent replay');
}
export function stabilitySummary(value:StabilityAudit):StabilitySummary{
 return {kind:STABILITY_KIND,run_count:value.run_count,
  series_sha256:value.series_sha256,evidence_count:value.evidence_count,
  unstable_evidence_count:value.unstable_evidence_count,
  latest_review_tasks_pending:value.latest_review_tasks_pending,
  review_marks_not_carried:value.review_marks_not_carried,
  human_review_required:value.human_review_required,official_authority_verified:false,
  release_approved:false};
}
export async function importStability(files:File[],selection?:File,
 savedResult?:File):Promise<{audit:StabilityAudit;reports:ReportView[]}>{
 required(Array.isArray(files)&&files.length>=2&&files.length<=16,
  'Select between two and sixteen ordered analysis records');
 const reports:ReportView[]=[];
 for(const file of files){
  try{
   const raw=await loadJsonFile(file,64*1024*1024);
   reports.push(await normalizeReport(raw.value));
  }catch(error){
   if(error instanceof ReviewJsonError)fail('Comparison JSON contains duplicate or invalid fields');
   throw error;
  }
 }
 let marks:unknown=undefined;
 if(selection){
  const parsed=await loadJsonFile(selection,512*1024);
  marks=Array.isArray(parsed.value)?parsed.value:(()=>{
   const row=object(parsed.value,'Earlier review export');
   required(Object.keys(row).length===1&&Array.isArray(row.review),
    'Previous review export must contain exactly a review ID list');
   return row.review;
  })();
 }
 const audit=await compareStability(reports,marks);
 if(savedResult){
  const serialized=await loadJsonFile(savedResult,32*1024*1024);
  verifySavedStability(serialized.value,audit);
 }
 return {audit,reports};
}
