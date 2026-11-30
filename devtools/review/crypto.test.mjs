import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { packet, clone, digest, fileFromBytes, encode } from './fixtures.mjs';
import {
  loadReviewPacket, verifySourceFile, verifySourceSet, sourceFileSummary,
  ReviewSourceError, verifyQuoteFingerprints,
} from '../../frontend/src/independent-review/crypto.ts';

const fixture = new URL('./synthetic-packet.json', import.meta.url);

function fakePdf(pageCount=3, other='source') {
  return encode(`%PDF-1.7\n${other}\n%%EOF\n`);
}

async function session() {
  const original = fakePdf(3,'original');
  const revised = fakePdf(3,'revised');
  const p = await packet();
  p.source_fingerprints = {
    original: await digest(original),
    revised: await digest(revised),
  };
  return {p,original,revised,s: {packet:p,packetSha256:'a'.repeat(64),
    canonicalBytes:1,source:'imported_packet'}};
}

function pdfOpener(pageCount=3) {
  const calls={open:0,destroy:0};
  const open=async _bytes => {
    calls.open++;
    return {numPages:pageCount,destroy:async()=>{calls.destroy++}};
  };
  return {calls,open};
}

test('the synthetic Python-generated packet imports without an external service', async () => {
  const bytes = readFileSync(fixture);
  const review = await loadReviewPacket(fileFromBytes(bytes));
  assert.equal(review.packet.cases.length,5);
  assert.equal(review.packet.authority_verified,false);
  assert.equal(review.packetSha256,await digest(bytes.subarray(0,-1)));
});

test('every packet quote is independently hashed before showing it to reviewers', async () => {
  const {p}=await session();
  await verifyQuoteFingerprints(p);
});

test('tampered packet quote fails even when case ID and source hash remain valid', async () => {
  const {p}=await session();
  p.cases[0].source_references[0].quote='Injected deadline';
  await assert.rejects(()=>verifyQuoteFingerprints(p),/fingerprint/i);
});

test('correct original and revised source files pass SHA and page count checks', async () => {
  const {s,original,revised}=await session();
  const worker=pdfOpener(3);
  const a=await verifySourceFile(s,'original',fileFromBytes(original,'original.pdf'),worker.open);
  const b=await verifySourceFile(s,'revised',fileFromBytes(revised,'updated-local.pdf'),worker.open);
  assert.equal(a.role,'original');
  assert.equal(b.role,'revised');
  assert.equal(worker.calls.open,2);
  assert.equal(worker.calls.destroy,2);
  assert.equal(verifySourceSet(s,{original:a,revised:b}),true);
  assert.ok(sourceFileSummary(s,{original:a,revised:b}).every(x=>x.includes('match')));
});

test('local filenames need not exactly match sanitized server filenames', async () => {
  const {s,original}=await session();
  const verifier=pdfOpener();
  const result=await verifySourceFile(s,'original',fileFromBytes(original,'my own copy.pdf'),verifier.open);
  assert.equal(result.sha256,s.packet.source_fingerprints.original);
});

test('source PDF content mismatch fails before invoking the parser', async () => {
  const {s}=await session();
  const verifier=pdfOpener();
  await assert.rejects(()=>verifySourceFile(s,'original',
    fileFromBytes(fakePdf(3,'WRONG'),'original.pdf'),verifier.open),/fingerprint/i);
  assert.equal(verifier.calls.open,0);
});

test('source PDF page count mismatch rejects a byte-matched document', async () => {
  const {s,original}=await session();
  const verifier=pdfOpener(2);
  await assert.rejects(()=>verifySourceFile(s,'original',
    fileFromBytes(original,'original.pdf'),verifier.open),/page count/i);
  assert.equal(verifier.calls.open,1);
  assert.equal(verifier.calls.destroy,1);
});

test('PDF parser crashes are safely summarized and never leak PDF text', async () => {
  const {s,original}=await session();
  await assert.rejects(()=>verifySourceFile(s,'original',
    fileFromBytes(original,'original.pdf'),async()=>{
      throw new Error('SECRET: Application deadline = 10 May');
    }),error=>error instanceof ReviewSourceError && !error.message.includes('SECRET'));
});

test('PDF page count must be a positive finite integer', async () => {
  const {s,original}=await session();
  for (const pages of [NaN,Infinity,-1,'3',2.5,null]) {
    await assert.rejects(()=>verifySourceFile(s,'original',
      fileFromBytes(original,'original.pdf'),pdfOpener(pages).open),ReviewSourceError);
  }
});

test('non-PDF bytes fail before being passed into PDF.js', async () => {
  const {s}=await session();
  const plain=encode('A PDF not here');
  s.packet.source_fingerprints.original=await digest(plain);
  const verifier=pdfOpener();
  await assert.rejects(()=>verifySourceFile(s,'original',
    fileFromBytes(plain,'original.pdf'),verifier.open),/not recognized/i);
  assert.equal(verifier.calls.open,0);
});

test('empty source PDF is rejected immediately', async () => {
  const {s}=await session();
  await assert.rejects(()=>verifySourceFile(s,'original',
    fileFromBytes(new Uint8Array([]),'original.pdf'),pdfOpener().open),/nonempty/i);
});

test('missing or incorrect source role keeps reviewer workbench locked', async () => {
  const {s,original}=await session();
  const first=await verifySourceFile(s,'original',fileFromBytes(original,'original.pdf'),pdfOpener().open);
  assert.equal(verifySourceSet(s,{original:first}),false);
  assert.equal(verifySourceSet(s,{}),false);
  assert.ok(sourceFileSummary(s,{original:first})[1].includes('not selected'));
});

test('cannot claim source set ready using false page count flag', async () => {
  const {s,original,revised}=await session();
  const a={role:'original',file:fileFromBytes(original,'original.pdf'),
    sha256:s.packet.source_fingerprints.original,pageCountVerified:false};
  const b={role:'revised',file:fileFromBytes(revised,'revised.pdf'),
    sha256:s.packet.source_fingerprints.revised,pageCountVerified:true};
  assert.equal(verifySourceSet(s,{original:a,revised:b}),false);
});

test('a complete record cannot be reused against a different source packet', async () => {
  const {s,original,revised}=await session();
  const a=await verifySourceFile(s,'original',fileFromBytes(original,'original.pdf'),pdfOpener().open);
  const b=await verifySourceFile(s,'revised',fileFromBytes(revised,'revised.pdf'),pdfOpener().open);
  const unrelated=clone(s);
  unrelated.packet.source_fingerprints.original='0'.repeat(64);
  assert.equal(verifySourceSet(unrelated,{original:a,revised:b}),false);
});
