/** Strict offline reader for the exact four-member reviewer source bundle.
 *
 * No zip library, decompressor, network call, dynamic paths, or executable ZIP
 * members are allowed. The handoff is STORE-only, with 4 fixed filenames. An
 * embedded manifest is a transport-integrity statement, not a publisher seal.
 * We retain original member bytes for fingerprinting; no PDF parser is used
 * until a reviewer separately opens the exact source in the PDF.js viewer.
 */
import { sha256, parseStrictJson, unframeCanonicalJson } from '../independent-review/json.ts';
import { validateReviewPacket } from '../independent-review/validate.ts';
import { verifyQuoteFingerprints } from '../independent-review/crypto.ts';
import type { ReviewPacket, Role } from '../independent-review/types.ts';

const MAX_ZIP = 40 * 1024 * 1024;
const MAX_PDF = 10 * 1024 * 1024;
const MAX_PACKET = 16 * 1024 * 1024;
const MAX_MANIFEST = 16 * 1024;
const FILES = ['manifest.json','packet.json','original.pdf','revised.pdf'] as const;
type MemberName=typeof FILES[number];
type Part={name:MemberName;body:Uint8Array;crc32:number;size:number;localOffset:number};
export type HandoffManifest={
  kind:'noticebridge-private-blinded-pdf-handoff';schema_version:1;
  packet_sha256:string;source_fingerprints:Record<Role,string>;
  members:{name:string;sha256:string;size_bytes:number}[];
  private_coordinator_key_included:false;machine_labels_included:false;
  issuer_authority_verified:false;reviewer_identity_verified:false;
  distribution_permission_verified:false;requires_independent_manual_review:true;
};
export type HandoffSession={manifest:HandoffManifest;packet:ReviewPacket;
  packetSha256:string;handoffSha256:string;
  original:File;revised:File;packetFile:File;
  sourceAuthorityVerified:false;reviewerIdentityAuthenticated:false;
  distributionPermissionVerified:false;releaseApproved:false;
};
export class HandoffBrowserError extends Error {
  constructor(message:string){super(message);this.name='HandoffBrowserError';}
}
function check(value:unknown,message:string):asserts value {
  if(!value)throw new HandoffBrowserError(message);
}
function u16(bytes:Uint8Array,at:number):number {
  check(at>=0&&at+2<=bytes.length,'Invalid ZIP header offset');
  return bytes[at]|(bytes[at+1]<<8);
}
function u32(bytes:Uint8Array,at:number):number {
  check(at>=0&&at+4<=bytes.length,'Invalid ZIP header offset');
  return ((bytes[at]|(bytes[at+1]<<8)|(bytes[at+2]<<16)|(bytes[at+3]<<24))>>>0);
}
function zipName(bytes:Uint8Array):string {
  // The official private archive uses ASCII names. Don't normalize Unicode
  // lookalikes or OS separators: fail before any member can be opened.
  check(bytes.every(char=>char>=33&&char<=126),'Unsupported ZIP filename encoding');
  const name=String.fromCharCode(...bytes);
  check(FILES.includes(name as MemberName),'Unexpected ZIP member name');
  return name;
}
const CRC_POLY=0xedb88320;
const CRC_TABLE=Uint32Array.from({length:256},(_,i)=>{
  let x=i;
  for(let bit=0;bit<8;bit++)x=(x&1)?(x>>>1)^CRC_POLY:x>>>1;
  return x>>>0;
});
export function crc32(bytes:Uint8Array):number {
  let crc=0xffffffff;
  for(const char of bytes)crc=CRC_TABLE[(crc^char)&0xff]^(crc>>>8);
  return (crc^0xffffffff)>>>0;
}
function allowedSize(name:MemberName):number {
  return name==='manifest.json'?MAX_MANIFEST:name==='packet.json'?MAX_PACKET:MAX_PDF;
}
function readZip(bytes:Uint8Array):Record<MemberName,Part> {
  check(bytes.length>=22&&bytes.length<=MAX_ZIP,'Private handoff exceeds ZIP size limit');
  // The producer emits no ZIP comment, ZIP64, multi-disk records or trailers.
  const end=bytes.length-22;
  check(u32(bytes,end)===0x06054b50&&u16(bytes,end+20)===0,
    'Private handoff must have an exact unextended ZIP directory');
  check(u16(bytes,end+4)===0&&u16(bytes,end+6)===0,
    'Multi-disk ZIP is not supported');
  check(u16(bytes,end+8)===4&&u16(bytes,end+10)===4,
    'Private handoff must have exactly four source members');
  const directorySize=u32(bytes,end+12);
  const offset=u32(bytes,end+16);
  check(offset+directorySize===end,'ZIP directory length does not match archive');
  check(offset<end,'ZIP directory is empty');
  const parts={} as Record<MemberName,Part>;
  const regions:{start:number;end:number}[]=[];
  let cursor=offset;
  for(let count=0;count<4;count++){
    check(cursor+46<=end&&u32(bytes,cursor)===0x02014b50,
      'ZIP central directory is malformed');
    const flags=u16(bytes,cursor+8);
    const compression=u16(bytes,cursor+10);
    const checksum=u32(bytes,cursor+16);
    const compressed=u32(bytes,cursor+20);
    const size=u32(bytes,cursor+24);
    const nameLength=u16(bytes,cursor+28);
    const extraLength=u16(bytes,cursor+30);
    const commentLength=u16(bytes,cursor+32);
    const disk=u16(bytes,cursor+34);
    const localOffset=u32(bytes,cursor+42);
    const next=cursor+46+nameLength+extraLength+commentLength;
    check(next<=end&&nameLength>0&&nameLength<=48,
      'ZIP central directory member length is invalid');
    const name=zipName(bytes.subarray(cursor+46,cursor+46+nameLength)) as MemberName;
    check(!Object.hasOwn(parts,name),'Duplicate private ZIP member');
    check(flags===0&&compression===0&&disk===0&&extraLength===0&&commentLength===0,
      'Unsupported ZIP encryption, compression or metadata');
    check(size>0&&size<=allowedSize(name)&&compressed===size,
      'Private ZIP member is empty or exceeds its role-specific budget');
    check(localOffset+30<=offset&&u32(bytes,localOffset)===0x04034b50,
      'ZIP local file header is missing');
    check(u16(bytes,localOffset+6)===0&&u16(bytes,localOffset+8)===0,
      'Local ZIP metadata differs from the central directory');
    check(u32(bytes,localOffset+14)===checksum&&
      u32(bytes,localOffset+18)===compressed&&u32(bytes,localOffset+22)===size,
      'Local ZIP integrity metadata disagrees with directory');
    const localNameLength=u16(bytes,localOffset+26);
    const localExtraLength=u16(bytes,localOffset+28);
    check(localNameLength===nameLength&&localExtraLength===0,
      'Private ZIP local filename length is inconsistent');
    const localName=zipName(bytes.subarray(localOffset+30,
      localOffset+30+localNameLength));
    check(localName===name,'Private ZIP member is renamed between headers');
    const bodyStart=localOffset+30+nameLength;
    const bodyEnd=bodyStart+size;
    check(bodyEnd<=offset,'Private ZIP member crosses directory boundary');
    const body=bytes.subarray(bodyStart,bodyEnd);
    check(crc32(body)===checksum,'Private ZIP member CRC differs');
    regions.push({start:localOffset,end:bodyEnd});
    parts[name]={name,body,crc32:checksum,size,localOffset};
    cursor=next;
  }
  check(cursor===end&&FILES.every(name=>Object.hasOwn(parts,name)),
    'Private ZIP is missing a required source member');
  const ordered=regions.sort((a,b)=>a.start-b.start);
  check(ordered[0].start===0,'Private ZIP contains unrecognized leading data');
  for(let i=1;i<ordered.length;i++){
    check(ordered[i-1].end===ordered[i].start,
      'Private ZIP includes overlapping entries or undeclared payload bytes');
  }
  check(ordered.at(-1)?.end===offset,
    'Private ZIP contains an untracked payload before the central directory');
  return parts;
}
function strictUtf8(bytes:Uint8Array,limit:number):unknown {
  check(bytes.length>0&&bytes.length<=limit,'JSON member exceeds the file size limit');
  let content='';
  try{content=new TextDecoder('utf-8',{fatal:true}).decode(bytes);}catch{
    throw new HandoffBrowserError('Private handoff JSON is not valid UTF-8');
  }
  return parseStrictJson(content);
}
const FIELDS=[
  'kind','schema_version','packet_sha256','source_fingerprints','members',
  'private_coordinator_key_included','machine_labels_included','issuer_authority_verified',
  'reviewer_identity_verified','distribution_permission_verified',
  'requires_independent_manual_review',
];
function exactShape(value:unknown,fields:readonly string[]): asserts value is Record<string,unknown> {
  check(value!==null&&typeof value==='object'&&!Array.isArray(value),
    'Private handoff has an invalid manifest structure');
  const record=value as Record<string,unknown>;
  check(Object.keys(record).length===fields.length&&fields.every(name=>Object.hasOwn(record,name)),
    'Private handoff manifest is missing fields or contains unexpected claims');
}
function validDigest(value:unknown):value is string {
  return typeof value==='string'&&/^[a-f0-9]{64}$/u.test(value);
}
function validateManifest(value:unknown):HandoffManifest {
  exactShape(value,FIELDS);
  check(value.kind==='noticebridge-private-blinded-pdf-handoff'&&value.schema_version===1,
    'Private handoff manifest schema version is unsupported');
  for(const key of ['private_coordinator_key_included','machine_labels_included',
    'issuer_authority_verified','reviewer_identity_verified','distribution_permission_verified']){
    check(value[key]===false,'Handoff manifest asserts unverified authority or secret labels');
  }
  check(value.requires_independent_manual_review===true,
    'Handoff must require independent source review');
  exactShape(value.source_fingerprints,['original','revised']);
  check(validDigest(value.packet_sha256)&&validDigest(value.source_fingerprints.original)&&
    validDigest(value.source_fingerprints.revised),'Handoff manifest has invalid fingerprints');
  check(Array.isArray(value.members)&&value.members.length===3,
    'Handoff manifest must list the blinded packet and both PDFs');
  const names=['packet.json','original.pdf','revised.pdf'];
  for(let i=0;i<names.length;i++){
    const item=value.members[i];
    exactShape(item,['name','sha256','size_bytes']);
    check(item.name===names[i]&&validDigest(item.sha256)&&
      typeof item.size_bytes==='number'&&Number.isSafeInteger(item.size_bytes)&&
      item.size_bytes>0&&item.size_bytes<=allowedSize(item.name as MemberName),
      'Handoff manifest contains an unsupported file inventory');
  }
  return value as unknown as HandoffManifest;
}
function recognizedPdf(bytes:Uint8Array):boolean {
  if(bytes.length===0)return false;
  const prefix=new TextDecoder('latin1').decode(bytes.subarray(0,1024));
  return prefix.trimStart().startsWith('%PDF-');
}
function fileFromMember(part:Part,name:string,type:string):File {
  const copy=new ArrayBuffer(part.body.length);
  new Uint8Array(copy).set(part.body);
  return new File([copy],name,{type});
}

export async function loadHandoff(file:File):Promise<HandoffSession> {
  check(file.size>0&&file.size<=MAX_ZIP,'Selected PDF handoff ZIP exceeds the safe size limit');
  const bytes=new Uint8Array(await file.arrayBuffer());
  check(bytes.length===file.size&&bytes.length<=MAX_ZIP,'PDF handoff changed during read');
  const parts=readZip(bytes);
  const manifest=validateManifest(strictUtf8(parts['manifest.json'].body,MAX_MANIFEST));
  const rawPacket=parts['packet.json'].body;
  const packet=validateReviewPacket(strictUtf8(rawPacket,MAX_PACKET));
  const packetSha256=await sha256(unframeCanonicalJson(rawPacket));
  check(manifest.packet_sha256===packetSha256,'Handoff packet fingerprint differs');
  await verifyQuoteFingerprints(packet);
  check(manifest.source_fingerprints.original===packet.source_fingerprints.original&&
    manifest.source_fingerprints.revised===packet.source_fingerprints.revised,
    'Handoff manifest source PDF identities disagree with blinded packet');
  for(const item of manifest.members){
    const part=parts[item.name as MemberName];
    check(part.size===item.size_bytes,'Handoff member size changed');
    check(await sha256(part.body)===item.sha256,'Handoff member SHA-256 does not match');
  }
  for(const role of ['original','revised'] as const){
    const body=parts[`${role}.pdf`].body;
    check(recognizedPdf(body),'Handoff source PDF signature is invalid');
    check(await sha256(body)===packet.source_fingerprints[role],
      `The ${role} PDF bytes do not match the source review packet`);
  }
  const original=fileFromMember(parts['original.pdf'],'original.pdf','application/pdf');
  const revised=fileFromMember(parts['revised.pdf'],'revised.pdf','application/pdf');
  const packetFile=fileFromMember(parts['packet.json'],'blinded-packet.json','application/json');
  return {manifest,packet,packetSha256,handoffSha256:await sha256(bytes),
    original,revised,packetFile,sourceAuthorityVerified:false,
    reviewerIdentityAuthenticated:false,distributionPermissionVerified:false,
    releaseApproved:false};
}

export function handoffSummary(session:HandoffSession){
  return {
    kind:'noticebridge-private-blinded-pdf-handoff-summary',
    handoff_sha256:session.handoffSha256,
    packet_sha256:session.packetSha256,
    source_fingerprints:{...session.packet.source_fingerprints},
    case_count:session.packet.cases.length,
    source_bytes:{original:session.original.size,revised:session.revised.size},
    issuer_authority_verified:false as const,reviewer_identity_verified:false as const,
    distribution_permission_verified:false as const,release_approved:false as const,
  };
}
