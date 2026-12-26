/** Cross-language transcript replay over identical fictional evidence. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {quotedExcerpt} from '../../frontend/src/chat/language.ts';
import {MAX_CITATION_LENGTH} from '../../frontend/src/chat/types.ts';
import {readFile} from 'node:fs/promises';
import {
 normalizeComparison,validateTranscript,auditTranscript,importChatAudit,safeChatSummary,
} from '../../frontend/src/chat-audit/replay.ts';

const read=async name=>await readFile(new URL(`./${name}.json`,import.meta.url));
async function fixture(){const r=JSON.parse(await read('report'));
 const t=JSON.parse(await read('transcript'));const expected=JSON.parse(await read('audit'));
 return {r,t,expected,report:normalizeComparison(r)};}
async function changed(edit){const {r,t}=await fixture();edit(r,t);
 assert.throws(()=>{const report=normalizeComparison(r);validateTranscript(t,report);});}

test('replayed browser audit matches Python digest-only assessment exactly',async()=>{
 const {report,t,expected}=await fixture();
 const actual=await auditTranscript(t,report,new Uint8Array(await read('transcript')));
 assert.deepEqual(actual,expected);
 assert.equal(actual.exchange_count,2);
 assert.equal(actual.citation_count,2);
 assert.equal(actual.exact_report_citation_count,2);
 assert.equal(actual.release_approved,false);
});
test('can load independent report and transcript JSON locally',async()=>{
 const data=await importChatAudit(new File([await read('report')],'report.json'),
   new File([await read('transcript')],'transcript.json'));
 assert.equal(data.report.findings.length,1);
 assert.equal(data.audit.citation_count,2);
 assert.equal(data.audit.answer_text_independently_validated,false);
});
test('quote-free summary never exposes private questions or document source lines',async()=>{
 const {report,t}=await fixture();
 const audit=await auditTranscript(t,report,new Uint8Array(await read('transcript')));
 const summary=safeChatSummary(audit),raw=JSON.stringify(summary);
 assert.equal(raw.includes('fictional event deadline'),false);
 assert.equal(raw.includes('Which deadline changed'),false);
 assert.equal(raw.includes('"citations"'),false);
 assert.equal(summary.release_approved,false);
});
test('forged citation yields unsupported status, never false match',async()=>{
 const {report,t}=await fixture();
 t.exchanges[0].answer.citations[0].text='Invented source quotation';
 const audit=await auditTranscript(t,report,new TextEncoder().encode(JSON.stringify(t)));
 assert.equal(audit.unsupported_citation_count,1);
 assert.equal(audit.exact_report_citation_count,1);
 assert.equal(audit.citations[0].citation_result,'citation_not_in_finding');
});
test('editing only the extracted PDF coordinate invalidates its match',async()=>{
 const {report,t}=await fixture();
 t.exchanges[0].answer.citations[1].bbox=[50,70,400,100];
 const audit=await auditTranscript(t,report,new TextEncoder().encode(JSON.stringify(t)));
 assert.equal(audit.unsupported_citation_count,1);
});
test('unknown but properly formatted report finding cannot be invented',async()=>{
 const {report,t}=await fixture();
 t.exchanges[0].answer.citations[0].finding_id='f999';
 t.exchanges[0].answer.finding_ids=['f999'];
 const audit=await auditTranscript(t,report,new TextEncoder().encode(JSON.stringify(t)));
 assert.equal(audit.citations[0].citation_result,'unknown_report_finding');
 assert.equal(audit.unrecognized_finding_id_count,1);
});
test('answer language cannot grant verified source status',async()=>{
 const {report,t}=await fixture();
 t.exchanges[0].answer.heading='Definitely an official university notice';
 t.exchanges[0].answer.paragraphs=['Verified!'];
 const audit=await auditTranscript(t,report,new TextEncoder().encode(JSON.stringify(t)));
 assert.equal(audit.answer_text_independently_validated,false);
 assert.equal(audit.issuer_authenticated,false);
});
for(const [field,bad] of [
 ['schema_version',true],['schema_version',2],['source','untrusted'],
 ['report_fingerprint','0'],['documents',null],['documents',[]],
 ['limitations',[]],['exchanges',[]],['exchanges',null],
])test(`rejects transcript envelope tampering ${field}`,async()=>{
 await changed((r,t)=>{t[field]=bad;});
});
for(const [field,bad] of [
 ['role','revised'],['sha256','z'.repeat(64)],['filename','wrong.pdf'],
])test(`rejects source metadata tampering ${field}`,async()=>{
 await changed((r,t)=>{t.documents[0][field]=bad;});
});
for(const [field,bad] of [
 ['kind','officially_verified'],['certainty','government_approved'],
 ['heading',0],['heading',''],['paragraphs',null],['paragraphs',[1]],
 ['bullets',null],['bullets',[null]],['finding_ids',null],
 ['finding_ids',['wrong']],['finding_ids',['f1','f1']],
 ['limitation',null],['citations',null],['citations',[1]],
])test(`rejects answer-field tampering ${field}`,async()=>{
 await changed((r,t)=>{t.exchanges[0].answer[field]=bad;});
});
for(const [field,bad] of [
 ['finding_id','unknown'],['document_id','unknown'],['filename','bad.pdf'],
 ['page',0],['page',100],['page',true],['text',''],['text',5],
 ['extraction_method','generated'],['bbox',[2,2,1,1]],
 ['bbox',[0,1,2]],['page_width',0],['page_width',false],
 ['page_height',-1],['page_rotation',45],
])test(`rejects invalid PDF chat citation ${field}`,async()=>{
 await changed((r,t)=>{t.exchanges[0].answer.citations[0][field]=bad;});
});
for(const [field,bad] of [
 ['question',''],['question',null],['question',100],
 ['question','x'.repeat(501)],['answer',null],['answer','fake'],
])test(`rejects malformed conversation exchange ${field}`,async()=>{
 await changed((r,t)=>{t.exchanges[0][field]=bad;});
});
for(const [field,bad] of [
 ['id','revised'],['filename',''],['page_count',0],
 ['page_count',81],['sha256','bad'],
])test(`rejects inconsistent report source ${field}`,async()=>{
 await changed((r,t)=>{r.documents[0][field]=bad;});
});
for(const [field,bad] of [
 ['id','fake'],['original',null],['revised','bogus'],
 ['supporting_evidence',null],['supporting_evidence',[{}]],
])test(`rejects invalid original report finding ${field}`,async()=>{
 if(field==='original')return; // null is legitimately supported for unmatched evidence
 await changed((r,t)=>{r.findings[0][field]=bad;});
});
test('source evidence must not exceed recorded PDF page count',async()=>{
 await changed((r,t)=>{r.findings[0].original.page=3;});
});
test('report cannot repeat a finding ID',async()=>{
 await changed((r,t)=>{r.findings.push(structuredClone(r.findings[0]));});
});
test('cannot add unknown field to chat answer',async()=>{
 await changed((r,t)=>{t.exchanges[0].answer.verified_by_issuer=true;});
});
test('cannot change required chat uncertainty warnings',async()=>{
 await changed((r,t)=>{t.limitations[1]='The issuer was verified';});
});
test('duplicate chat citation is not scored twice',async()=>{
 await changed((r,t)=>{t.exchanges[0].answer.citations.push(
  structuredClone(t.exchanges[0].answer.citations[0]));});
});
test('chat transcript cannot invent a different PDF hash',async()=>{
 await changed((r,t)=>{t.documents[0].sha256='f'.repeat(64);});
});


test('real browser display excerpt is supported but not an exact quotation',async()=>{
 const {r,t}=await fixture();
 const cited=t.exchanges[0].answer.citations[0];
 const text='Application  deadline: 17 February 2027. '+'A'.repeat(850);
 r.findings[0][cited.document_id].text=text;
 cited.text=quotedExcerpt(text,MAX_CITATION_LENGTH);
 const report=normalizeComparison(r);
 const result=async()=>auditTranscript(t,report,new TextEncoder().encode(JSON.stringify(t)));
 const supported=await result();
 assert.equal(supported.report_excerpt_citation_count,1);
 assert.equal(supported.unsupported_citation_count,0);
 assert.equal(supported.exact_report_citation_count,1);
 assert.equal(supported.citations[0].citation_result,'report_excerpt_citation');
 assert.equal(supported.citation_matches_independent_pdf_bytes,false);
 assert.equal(safeChatSummary(supported).report_excerpt_citations,1);
 cited.text='X'+cited.text.slice(1);
 assert.equal((await result()).unsupported_citation_count,1);
 cited.text=quotedExcerpt(text,MAX_CITATION_LENGTH);
 cited.bbox[0]+=1;
 assert.equal((await result()).unsupported_citation_count,1);
});
