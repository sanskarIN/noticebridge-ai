/** Offline independent source inspection protocol.
 *
 * All source text remains private in the local browser. Packets are blinded:
 * they intentionally omit machine conclusions, risk flags and coordinator
 * mapping. Source-byte hash matching is not PDF publisher authentication.
 */
import {loadJsonFile,sha256,ReviewJsonError} from '../independent-review/json.ts';

export const KIND='noticebridge-private-blinded-stability-inspection';
export type Role='original'|'revised';
export type Reviewer='reviewer-a'|'reviewer-b'|'adjudicator';
export type QuoteCheck='unanswered'|'present'|'absent'|'uncertain';
export type MeaningCheck='unanswered'|'same_requirement'|'different_requirement'|'uncertain';
export type QuoteEvidence={role:Role;page:number;quote:string;quote_sha256:string;
 bbox:[number,number,number,number];extraction:'native'|'ocr';
 page_width:number;page_height:number;page_rotation:0|90|180|270};
export type InspectionCase={case_id:string;source_references:QuoteEvidence[];question:string};
export type InspectionAnswer={case_id:string;quotation_check:QuoteCheck;
 meaning_check:MeaningCheck;note:string;source_visually_inspected:boolean};
export type InspectionPacket={kind:typeof KIND;schema_version:1;
 source_fingerprints:Record<Role,string>;page_counts:Record<Role,number>;
 case_count:number;cases:InspectionCase[];authority_verified:false;
 reanalysis_claims_disclosed:false;reviewer_slot:Reviewer;
 answers:InspectionAnswer[];completed:boolean};
export type VerifiedPdf={role:Role;file:File;sha256:string;page_count:number};
export type PacketSummary={kind:string;source_fingerprints:Record<Role,string>;
 reviewer_slot:Reviewer;case_count:number;visually_inspected:number;
 fully_answered:number;uncertain:number;completed:boolean;authority_verified:false};
export type PdfOpen=(data:Uint8Array)=>Promise<{numPages:number;
 destroy:()=>Promise<void>|void}>;
export class InspectionError extends Error{
 constructor(message:string){super(message);this.name='InspectionError';}
}
const QUOTES=['unanswered','present','absent','uncertain'] as const;
const MEANINGS=['unanswered','same_requirement','different_requirement','uncertain'] as const;
const KEYS=['kind','schema_version','source_fingerprints','page_counts','case_count','cases',
 'authority_verified','reanalysis_claims_disclosed','reviewer_slot','answers','completed'];
const HEX=/^[a-f0-9]{64}$/u;
const CASE_ID=/^inspection-[a-f0-9]{24}$/u;
function canonicalKeys(value:unknown):string{
 if(value===null||typeof value!=='object')return JSON.stringify(value);
 if(Array.isArray(value))return `[${value.map(canonicalKeys).join(',')}]`;
 return `{${Object.entries(value).sort(([a],[b])=>a.localeCompare(b,'en')).map(
  ([key,item])=>`${JSON.stringify(key)}:${canonicalKeys(item)}`).join(',')}}`;
}
function requireValue(ok:unknown,reason:string):asserts ok{
 if(!ok)throw new InspectionError(reason);
}
function plain(value:unknown,label:string):Record<string,unknown>{
 requireValue(value!==null&&typeof value==='object'&&!Array.isArray(value),
  `${label} must be an object`);
 return value as Record<string,unknown>;
}
function exact(value:unknown,keys:string[],label:string):Record<string,unknown>{
 const record=plain(value,label);
 requireValue(Object.keys(record).length===keys.length&&
  keys.every(key=>Object.hasOwn(record,key)),`${label} fields do not match protocol`);
 return record;
}
function finite(value:unknown,label:string,lower:number,upper:number):number{
 requireValue(typeof value==='number'&&Number.isFinite(value)&&
  value>=lower&&value<=upper,`${label} is outside safety limits`);
 return value;
}
function integer(value:unknown,label:string,lower:number,upper:number):number{
 const number=finite(value,label,lower,upper);
 requireValue(Number.isSafeInteger(number),`${label} must be a whole number`);
 return number;
}
function string(value:unknown,label:string,max:number,min=1):string{
 requireValue(typeof value==='string'&&value.length>=min&&value.length<=max&&
  !/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/u.test(value),
  `${label} has invalid text`);
 return value;
}
function sourceObject(value:unknown,label:string):Record<Role,unknown>{
 const object=exact(value,['original','revised'],label);
 return {original:object.original,revised:object.revised};
}
function caseRows(value:unknown,sourceCounts:Record<Role,number>):InspectionCase[]{
 requireValue(Array.isArray(value)&&value.length>=1&&value.length<=200,
  'Review packet case list is outside the limit');
 const ids=new Set<string>();
 return value.map((unknownRow,index)=>{
  const row=exact(unknownRow,['case_id','source_references','question'],
   `Source case ${index+1}`);
  const id=string(row.case_id,'Blinded case identity',35);
  requireValue(CASE_ID.test(id)&&!ids.has(id),'Source case identifier is repeated or invalid');
  ids.add(id);
  const question=string(row.question,'Review question',250);
  requireValue(question==='Check the printed source passages and whether they address the same requirement.',
   'Reviewer instructions were altered');
  requireValue(Array.isArray(row.source_references)&&row.source_references.length>=1&&
   row.source_references.length<=14,'Source case exceeds quotation budget');
  const refs:QuoteEvidence[]=row.source_references.map((raw,j)=>{
   const evidence=exact(raw,['role','page','quote','quote_sha256','bbox','extraction',
    'page_width','page_height','page_rotation'],`Evidence ${index+1}/${j+1}`);
   const role=evidence.role;
   requireValue(role==='original'||role==='revised','Unsupported PDF role');
   const page=integer(evidence.page,'Source page',1,sourceCounts[role]);
   const quote=string(evidence.quote,'Source quotation',8000);
   requireValue(typeof evidence.quote_sha256==='string'&&HEX.test(evidence.quote_sha256),
    'Source quotation fingerprint is invalid');
   requireValue(evidence.extraction==='native'||evidence.extraction==='ocr',
    'Source extraction method is invalid');
   const width=finite(evidence.page_width,'Source page width',0.001,100000);
   const height=finite(evidence.page_height,'Source page height',0.001,100000);
   const rotation=integer(evidence.page_rotation,'PDF page rotation',0,270);
   requireValue(rotation===0||rotation===90||rotation===180||rotation===270,
    'Unsupported PDF rotation');
   requireValue(Array.isArray(evidence.bbox)&&evidence.bbox.length===4,
    'Source evidence bounding box is malformed');
   const bbox=evidence.bbox.map((n,i)=>finite(n,`Source coordinate ${i+1}`,-2,100000));
   const allowedX=rotation%180===0?width:height;
   const allowedY=rotation%180===0?height:width;
   requireValue(bbox[0]<bbox[2]&&bbox[1]<bbox[3]&&bbox[0]>=-2&&bbox[1]>=-2&&
    bbox[2]<=allowedX+2&&bbox[3]<=allowedY+2,
    'Source quotation coordinates do not fit the PDF page');
   return {role,page,quote,quote_sha256:evidence.quote_sha256 as string,
    bbox:bbox as QuoteEvidence['bbox'],extraction:evidence.extraction,
    page_width:width,page_height:height,page_rotation:rotation as QuoteEvidence['page_rotation']};
  });
  return {case_id:id,question,source_references:refs};
 });
}
export async function validatePacket(value:unknown):Promise<InspectionPacket>{
 const raw=exact(value,KEYS,'Independent reviewer packet');
 requireValue(raw.kind===KIND&&raw.schema_version===1,
  'Reviewer packet protocol version is unsupported');
 requireValue(raw.authority_verified===false&&raw.reanalysis_claims_disclosed===false,
  'Reviewer packet violates source blindness or authority boundaries');
 requireValue(raw.reviewer_slot==='reviewer-a'||raw.reviewer_slot==='reviewer-b'||
  raw.reviewer_slot==='adjudicator',
  'Reviewer slot is invalid');
 requireValue(raw.completed===false,'Imported packet must begin as a blank review');
 const fingerprints=sourceObject(raw.source_fingerprints,'PDF fingerprints');
 const pageCounts=sourceObject(raw.page_counts,'PDF page counts');
 const roles=['original','revised'] as const;
 for(const role of roles){
  requireValue(typeof fingerprints[role]==='string'&&HEX.test(fingerprints[role]),
   'Source PDF fingerprint is invalid');
  integer(pageCounts[role],`${role} page count`,1,80);
 }
 const counts={original:pageCounts.original as number,revised:pageCounts.revised as number};
 const cases=caseRows(raw.cases,counts);
 integer(raw.case_count,'Packet case count',1,200);
 requireValue(raw.case_count===cases.length,'Packet case count does not match cases');
 requireValue(Array.isArray(raw.answers)&&raw.answers.length===cases.length,
  'Packet answers do not correspond to source questions');
 const answers=raw.answers.map((value,index)=>{
  const answer=exact(value,['case_id','quotation_check','meaning_check','note',
   'source_visually_inspected'],`Blank answer ${index+1}`);
  requireValue(answer.case_id===cases[index].case_id,'Answer IDs do not match source order');
  requireValue(answer.quotation_check==='unanswered'&&answer.meaning_check==='unanswered',
   'Review packet is not initially blinded and unanswered');
  requireValue(answer.note===''&&answer.source_visually_inspected===false,
   'Review packet contains unverified initial judgments');
  return {case_id:answer.case_id as string,quotation_check:'unanswered' as const,
   meaning_check:'unanswered' as const,note:'',source_visually_inspected:false};
 });
 for(const row of cases){
  for(const source of row.source_references){
   const fingerprint=await sha256(new TextEncoder().encode(source.quote));
   requireValue(fingerprint===source.quote_sha256,
    'Source quotation differs from recorded SHA-256 fingerprint');
  }
 }
 return {kind:KIND,schema_version:1,source_fingerprints:fingerprints as Record<Role,string>,
  page_counts:counts,case_count:cases.length,cases,authority_verified:false,
  reanalysis_claims_disclosed:false,reviewer_slot:raw.reviewer_slot,answers,completed:false};
}
/** Validate a completed human answer form against an unaltered blank packet.
 * This is intentionally separate from validatePacket: importing arbitrary
 * completed JSON as a fresh starting questionnaire would erase the important
 * distinction between a recorded decision and an unsworn draft.
 */
export function validateCompletedPacket(blank:InspectionPacket,value:unknown):InspectionPacket{
 const raw=exact(value,KEYS,'Completed reviewer form');
 requireValue(raw.kind===KIND&&raw.schema_version===1&&raw.completed===true,
  'Completed reviewer form has invalid protocol or completion state');
 requireValue(raw.authority_verified===false&&raw.reanalysis_claims_disclosed===false,
  'Completed reviewer cannot grant source authority or reveal machine predictions');
 requireValue(raw.reviewer_slot===blank.reviewer_slot,'Reviewer role cannot change');
 requireValue(canonicalKeys(raw.source_fingerprints)===canonicalKeys(blank.source_fingerprints)&&
  canonicalKeys(raw.page_counts)===canonicalKeys(blank.page_counts)&&
  canonicalKeys(raw.cases)===canonicalKeys(blank.cases)&&
  raw.case_count===blank.case_count,
  'Completed form changes the original source evidence or its document identities');
 requireValue(Array.isArray(raw.answers)&&raw.answers.length===blank.case_count,
  'The completed form must contain every source response');
 const answers=raw.answers.map((entry,index)=>{
  const item=exact(entry,['case_id','quotation_check','meaning_check','note',
   'source_visually_inspected'],`Completed case ${index+1}`);
  requireValue(item.case_id===blank.cases[index].case_id,
   'Completed answers do not preserve case order');
  requireValue(QUOTES.includes(item.quotation_check as QuoteCheck)&&
   item.quotation_check!=='unanswered',
   'Complete review cannot contain an unanswered source quote');
  requireValue(MEANINGS.includes(item.meaning_check as MeaningCheck)&&
   item.meaning_check!=='unanswered',
   'Complete review cannot contain an unanswered meaning assessment');
  requireValue(item.source_visually_inspected===true,
   'Every completed answer requires a local source inspection attestation');
  const note=string(item.note,'Completed review note',1200,0);
  return {case_id:item.case_id as string,quotation_check:item.quotation_check as QuoteCheck,
   meaning_check:item.meaning_check as MeaningCheck,note,source_visually_inspected:true};
 });
 return {...blank,completed:true,answers};
}

export async function importPacket(file:File):Promise<InspectionPacket>{
 try{
  const {value}=await loadJsonFile(file,32*1024*1024);
  return await validatePacket(value);
 }catch(cause){
  if(cause instanceof ReviewJsonError){
   throw new InspectionError('Review JSON contains ambiguous, invalid, or oversized fields');
  }
  throw cause;
 }
}
export function editAnswer(packet:InspectionPacket,index:number,
 change:Partial<Pick<InspectionAnswer,'quotation_check'|'meaning_check'|'note'|
  'source_visually_inspected'>>):InspectionPacket{
 requireValue(Number.isInteger(index)&&index>=0&&index<packet.answers.length,
  'Unknown independent review case');
 const old=packet.answers[index];
 const next={...old,...change};
 requireValue(QUOTES.includes(next.quotation_check)&&MEANINGS.includes(next.meaning_check),
  'Unsupported reviewer assessment');
 string(next.note,'Review note',1200,0);
 requireValue(typeof next.source_visually_inspected==='boolean',
  'Source inspection must be a boolean');
 return {...packet,completed:false,answers:packet.answers.map((a,i)=>i===index?next:a)};
}
export function completedCount(packet:InspectionPacket):number{
 return packet.answers.filter(answer=>answer.source_visually_inspected&&
  answer.quotation_check!=='unanswered'&&answer.meaning_check!=='unanswered').length;
}
export function finishInspection(packet:InspectionPacket,
 sourceFiles:Partial<Record<Role,VerifiedPdf>>):InspectionPacket{
 requireValue(['original','revised'].every(role=>{
  const item=sourceFiles[role as Role];
  return !!item&&item.role===role&&item.sha256===packet.source_fingerprints[role as Role]&&
   item.page_count===packet.page_counts[role as Role];
 }), 'Both exact source PDFs must be verified before completing an inspection');
 requireValue(completedCount(packet)===packet.case_count,
  'Every source question requires a manually inspected answer');
 return {...packet,completed:true};
}
export function summary(packet:InspectionPacket):PacketSummary{
 return {kind:KIND,source_fingerprints:{...packet.source_fingerprints},
  reviewer_slot:packet.reviewer_slot,case_count:packet.case_count,
  visually_inspected:packet.answers.filter(a=>a.source_visually_inspected).length,
  fully_answered:completedCount(packet),
  uncertain:packet.answers.filter(a=>a.quotation_check==='uncertain'||
   a.meaning_check==='uncertain').length,
  completed:packet.completed,authority_verified:false};
}
export async function verifySourcePdf(packet:InspectionPacket,role:Role,file:File,
 open:PdfOpen):Promise<VerifiedPdf>{
 requireValue(file.size>0&&file.size<=10*1024*1024,
  'Select a nonempty source PDF smaller than 10 MiB');
 const raw=new Uint8Array(await file.arrayBuffer());
 requireValue(raw.length===file.size,'Source PDF changed during the local read');
 const prefix=new TextDecoder('latin1').decode(raw.subarray(0,1024));
 requireValue(prefix.includes('%PDF-'),'File does not have a recognizable PDF header');
 const fingerprint=await sha256(raw);
 requireValue(fingerprint===packet.source_fingerprints[role],
  'The source PDF SHA-256 does not match the blinded review packet');
 let pdf:Awaited<ReturnType<PdfOpen>>|undefined;
 try{
  pdf=await open(raw);
  requireValue(Number.isInteger(pdf.numPages)&&pdf.numPages===packet.page_counts[role],
   'The source PDF page count does not match the review packet');
 }catch(cause){
  if(cause instanceof InspectionError)throw cause;
  throw new InspectionError('The selected PDF cannot be safely read in the browser');
 }finally{await pdf?.destroy();}
 return {role,file,sha256:fingerprint,page_count:packet.page_counts[role]};
}
