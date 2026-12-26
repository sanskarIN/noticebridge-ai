import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';
import { feePdf } from '../e2e/fee-source-fixtures.mjs';
import showcase from '../src/showcase/generated.ts';
import { buildBrowserSourceIndex } from '../src/chat/pdfText.ts';
import { answerFromFullText, buildFullTextIndex } from '../src/chat/sourceAnswers.ts';
const roles = ['original', 'revised'];
const fonts = decodeURIComponent(new URL('../node_modules/pdfjs-dist/standard_fonts/', import.meta.url).pathname).replace(/^\/(?=[A-Za-z]:)/u, '');
const date = 'Application deadline: 17 February 2027.';
async function openPdf(data) {
  const task = getDocument({data, isEvalSupported:false, enableXfa:false,
    disableAutoFetch:true, disableStream:true, standardFontDataUrl:fonts});
  const pdf = await task.promise;
  return {numPages:pdf.numPages, getPage:page=>pdf.getPage(page), destroy:()=>task.destroy()};
}
async function inputFromFixture(role, kind) {
  const name = `${role}-${kind}.pdf`;
  const bytes = await readFile(new URL('./fixtures-adjacent-page/' + name, import.meta.url));
  return {role, name, bytes, pages: kind === 'peer' ? 1 : 2};
}
async function sourceIndex(docs) {
  const files = docs.map(d => ({role:d.role, file:new File([d.bytes], d.name, {type:'application/pdf'})}));
  const report = {...showcase.report, documents:showcase.report.documents.map((doc, i) => {
    const d = docs[i];
    assert.equal(doc.id, d.role);
    return {...doc, filename:d.name, sha256:createHash('sha256').update(d.bytes).digest('hex'), page_count:d.pages};
  })};
  return buildBrowserSourceIndex(files, report, openPdf);
}
for (const role of roles) for (const kind of ['condition','control']) {
  test(`real two-page PDF extraction: ${role} ${kind}`, async () => {
    const docs = await Promise.all(roles.map(r => inputFromFixture(r, r === role ? kind : 'peer')));
    const index=await sourceIndex(docs);
    const filename=docs.find(d=>d.role===role).name;
    const nextText=kind==='condition' ? `The ${role} deadline applies only if council approves.`
      : 'Workshop dinner admission is subject to approval.';
    assert.deepEqual(index.passages.filter(p=>p.role===role).map(p=>[p.filename,p.page,p.text]),
      [[filename,1,date],[filename,2,nextText]]);
    const answer=answerFromFullText(buildFullTextIndex(index),
      `What is the application deadline in the ${role} notice?`);
    assert.deepEqual(answer.citations,[{role,filename,page:1,text:date,source:'browser_text_layer'}]);
    assert.ok(!JSON.stringify(answer).includes(nextText),'Do not attribute or quote page two');
    assert.equal(answer.status,kind==='condition'?'incomplete':'sources_found');
    assert.equal(/page boundary/i.test(answer.sentences.join(' ')),kind==='condition');
  });
}

test('changed dates retain both exact page-one quotes, but do not assign a next-page condition', async () => {
  const original = await inputFromFixture('original', 'condition');
  const revisedDate = 'Application deadline: 24 February 2027.';
  const revised = {role:'revised', name:'revised-comparison.pdf', pages:1,
    bytes:feePdf({title:'Fictional comparison control', original:[], revised:[revisedDate]}, 'revised')};
  const index = buildFullTextIndex(await sourceIndex([original, revised]));
  const answer = answerFromFullText(index, 'Compare application deadlines in both notices');
  assert.equal(answer.status, 'incomplete');
  assert.match(answer.sentences.join(' '), /page boundary/i);
  assert.match(answer.sentences.join(' '), /has not linked it to the printed date/i);
  assert.deepEqual(answer.citations.map(c => [c.role,c.filename,c.page,c.text,c.conditionContext])
    .sort((a,b) => a[0].localeCompare(b[0])),
    [['original', original.name, 1, date, undefined], ['revised', revised.name, 1, revisedDate, undefined]]);
  assert.doesNotMatch(JSON.stringify(answer), /council approves/i);
  const authority = answerFromFullText(index, 'Which deadline is legally binding?');
  assert.equal(authority.status, 'incomplete');
  assert.deepEqual(authority.citations, []);
  assert.doesNotMatch(authority.sentences.join(' '), /page boundary/i);
});

test('a possible qualifier on another role cannot supply a missing requested date', async () => {
  const original = await inputFromFixture('original', 'condition');
  const revised = await inputFromFixture('revised', 'peer');
  const index = buildFullTextIndex(await sourceIndex([original, revised]));
  const answer = answerFromFullText(index, 'What is the application deadline in the revised notice?');
  assert.equal(answer.status, 'not_found');
  assert.deepEqual(answer.citations, []);
  assert.doesNotMatch(answer.sentences.join(' '), /page boundary|council approves/i);
});
