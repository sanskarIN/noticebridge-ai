/** Cross-language browser validation of the Python private four-member PDF ZIP. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {loadHandoff,handoffSummary,crc32,HandoffBrowserError}
  from '../../frontend/src/review-handoff/browser.ts';

async function archive(){return new Uint8Array(await readFile(new URL('./handoff.zip',import.meta.url)));}
function write16(bytes,at,n){bytes[at]=n&255;bytes[at+1]=(n>>>8)&255;}
function write32(bytes,at,n){for(let i=0;i<4;i++)bytes[at+i]=(n>>>(8*i))&255;}
async function corrupt(callback){const bytes=await archive();callback(bytes);return bytes;}
async function rejects(bytes,pattern=/ZIP|Handoff|archive|fingerprint|source|member|packet|manifest/){
  await assert.rejects(()=>loadHandoff(new File([bytes],'private.zip')),pattern);
}
function directoryOffset(bytes){return bytes.length-22;}
function centralOffset(bytes){return new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength)
  .getUint32(bytes.length-22+16,true);}
function blocks(bytes){
  const start=centralOffset(bytes),end=directoryOffset(bytes);
  let at=start;const rows=[];
  while(at<end){
    assert.equal(new DataView(bytes.buffer,bytes.byteOffset).getUint32(at,true),0x02014b50);
    const length=new DataView(bytes.buffer,bytes.byteOffset).getUint16(at+28,true);
    const extra=new DataView(bytes.buffer,bytes.byteOffset).getUint16(at+30,true);
    const comment=new DataView(bytes.buffer,bytes.byteOffset).getUint16(at+32,true);
    const name=new TextDecoder().decode(bytes.subarray(at+46,at+46+length));
    const offset=new DataView(bytes.buffer,bytes.byteOffset).getUint32(at+42,true);
    rows.push({name,central:at,local:offset,filenameLength:length});
    at+=46+length+extra+comment;
  }
  return rows;
}
function entry(bytes,name){const value=blocks(bytes).find(b=>b.name===name);assert.ok(value);return value;}
function rewriteCrc(bytes,item,checksum){write32(bytes,item.central+16,checksum);write32(bytes,item.local+14,checksum);}
function corruptPdf(bytes,role){
  const row=entry(bytes,role+'.pdf');
  const pos=row.local+30+row.filenameLength;
  bytes[pos+9]^=0x20;
}

test('Python-produced ZIP round-trips through the independent browser parser',async()=>{
  const buffer=await archive();
  const result=await loadHandoff(new File([buffer],'private-handoff.zip'));
  assert.equal(result.packet.cases.length,5);
  assert.equal(result.manifest.members.length,3);
  assert.equal(result.original.name,'original.pdf');
  assert.equal(result.revised.name,'revised.pdf');
  assert.equal(result.packetFile.name,'blinded-packet.json');
  assert.equal(result.sourceAuthorityVerified,false);
  assert.equal(result.reviewerIdentityAuthenticated,false);
  assert.equal(result.distributionPermissionVerified,false);
  assert.equal(result.releaseApproved,false);
  const summary=handoffSummary(result);
  assert.equal(summary.case_count,5);
  assert.equal(JSON.stringify(summary).includes('source_references'),false);
  assert.equal(JSON.stringify(summary).includes('reviewer_pseudonym'),false);
  assert.equal(JSON.stringify(summary).includes('machine_status'),false);
  assert.equal(summary.release_approved,false);
  assert.equal(await result.original.text(),
    '%PDF-1.4\n% Fictional original PDF for browser handoff test\n%%EOF\n');
});

test('CRC32 matches standard ZIP test vector',()=>{
  assert.equal(crc32(new TextEncoder().encode('123456789')),0xcbf43926);
  assert.equal(crc32(new Uint8Array()),0);
});

for(const [name,edit,expected] of [
  ['an empty archive',()=>new Uint8Array(),/size limit/],
  ['truncated trailer',buf=>buf.subarray(0,-1),/directory/],
  ['non-ZIP garbage',buf=>{buf.fill(0);},/directory/],
  ['multi-disk footer',buf=>{write16(buf,directoryOffset(buf)+4,1);},/Multi-disk/],
  ['multi-disk central count',buf=>{write16(buf,directoryOffset(buf)+8,2);},/four/],
  ['inconsistent total entries',buf=>{write16(buf,directoryOffset(buf)+10,5);},/four/],
  ['directory size smaller',buf=>{write32(buf,directoryOffset(buf)+12,0);},/directory/],
  ['directory offset smaller',buf=>{write32(buf,directoryOffset(buf)+16,0);},/directory/],
  ['directory offset beyond payload',buf=>{write32(buf,directoryOffset(buf)+16,0xffffffff);},/directory/],
  ['ZIP file comment',buf=>{write16(buf,directoryOffset(buf)+20,10);},/directory/],
  ['encrypted member flag',buf=>{write16(buf,blocks(buf)[0].central+8,1);},/encryption/],
  ['compressed member method',buf=>{write16(buf,blocks(buf)[0].central+10,8);},/compression/],
  ['compressed size smaller',buf=>{write32(buf,blocks(buf)[0].central+20,2);},/size|budget/],
  ['uncompressed size too large',buf=>{write32(buf,blocks(buf)[1].central+24,50_000_000);},/budget/],
  ['member empty',buf=>{write32(buf,blocks(buf)[0].central+24,0);},/empty/],
  ['member name longer than 48',buf=>{write16(buf,blocks(buf)[0].central+28,99);},/length/],
  ['additional central metadata',buf=>{write16(buf,blocks(buf)[0].central+30,1);},/metadata/],
  ['central file comment',buf=>{write16(buf,blocks(buf)[0].central+32,1);},/metadata/],
  ['secondary ZIP disk',buf=>{write16(buf,blocks(buf)[0].central+34,1);},/metadata/],
  ['local member offset out of range',buf=>{write32(buf,blocks(buf)[1].central+42,0xffffffff);},/local/],
  ['local signature modified',buf=>{write32(buf,blocks(buf)[0].local,0);},/local/],
  ['local encrypted member flag',buf=>{write16(buf,blocks(buf)[0].local+6,1);},/Local/],
  ['local compression method',buf=>{write16(buf,blocks(buf)[0].local+8,8);},/Local/],
  ['local CRC inconsistent',buf=>{write32(buf,blocks(buf)[0].local+14,0);},/integrity/],
  ['local compressed length inconsistent',buf=>{write32(buf,blocks(buf)[0].local+18,0);},/integrity/],
  ['local uncompressed length inconsistent',buf=>{write32(buf,blocks(buf)[0].local+22,0);},/integrity/],
  ['local filename length inconsistent',buf=>{write16(buf,blocks(buf)[0].local+26,1);},/filename/],
  ['local extra metadata',buf=>{write16(buf,blocks(buf)[0].local+28,10);},/filename/],
  ['renamed central member',buf=>{const row=blocks(buf)[0];buf[row.central+46]=88;},/member name/],
  ['renamed local member',buf=>{const row=blocks(buf)[0];buf[row.local+30]=88;},/member name/],
  ['duplicate central member',buf=>{const a=blocks(buf)[0],b=blocks(buf)[1];
    buf.set(buf.subarray(a.central+46,a.central+46+a.filenameLength),b.central+46);},/member/],
  ['overlapping local member',buf=>{const row=blocks(buf)[1];write32(buf,row.central+42,0);},/local|renamed|integrity/],
  ['bad local CRC data',buf=>{corruptPdf(buf,'original');},/CRC/],
  ['same checksum but bad SHA-256',buf=>{const row=entry(buf,'original.pdf');
    corruptPdf(buf,'original');const start=row.local+30+row.filenameLength;
    const original=new DataView(buf.buffer,buf.byteOffset).getUint32(row.central+24,true);
    rewriteCrc(buf,row,crc32(buf.subarray(start,start+original)));},/SHA|bytes/],
]) {
  test(`reject ${name}`,async()=>{
    const buffer=await archive();
    const value=edit(buffer)??buffer;
    await rejects(value,expected);
  });
}

test('large invalid file rejected before reading data',async()=>{
  const fake={size:40*1024*1024+1,arrayBuffer(){throw Error('must not read');}};
  await assert.rejects(()=>loadHandoff(fake),/size limit/);
});

test('archive with both manifest and packet member bytes retained unchanged',async()=>{
  const value=await loadHandoff(new File([await archive()],'private.zip'));
  assert.equal(value.packetSha256,value.manifest.packet_sha256);
  assert.equal(value.packetFile.size,value.manifest.members[0].size_bytes);
  assert.equal(value.original.size,value.manifest.members[1].size_bytes);
  assert.equal(value.revised.size,value.manifest.members[2].size_bytes);
});

test('archive filename is not used as a filesystem path',async()=>{
  const value=await loadHandoff(new File([await archive()],'../../private.zip'));
  assert.equal(value.original.name,'original.pdf');
  assert.equal(value.revised.name,'revised.pdf');
});
