import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';
import showcase from '../src/showcase/generated.ts';
import { answerQuestion } from '../src/chat/answers.ts';
import { buildChatIndex } from '../src/chat/index.ts';
import { extractBrowserPdfOpening } from '../src/chat/pdfText.ts';
import { parseOverviewQuestion, selectOverview } from '../src/chat/pdfOverview.ts';

const screenshotQuestion = 'Can you tell me that what topic about that PDF?';
const fontURL = decodeURIComponent(new URL('../node_modules/pdfjs-dist/standard_fonts/', import.meta.url).pathname)
  .replace(/^\/(?=[A-Za-z]:)/u, '');

async function openPdf(data) {
  const task = getDocument({
    data, standardFontDataUrl: fontURL, isEvalSupported: false, enableXfa: false,
    disableAutoFetch: true, disableStream: true,
  });
  const pdf = await task.promise;
  return { numPages: pdf.numPages, getPage: page => pdf.getPage(page), destroy: () => task.destroy() };
}

test('the screenshot question is outside the report engine, but is an ambiguous PDF overview', () => {
  assert.equal(answerQuestion(buildChatIndex(showcase.report), screenshotQuestion).kind, 'no_evidence');
  assert.deepEqual(parseOverviewQuestion(screenshotQuestion), { role: null });
});

test('common topic wording recognizes explicit document roles and leaves both unspecified', () => {
  for (const [question, role] of [
    ['What is this PDF about?', null],
    ['What topic does the original notice cover?', 'original'],
    ['What is the updated PDF about?', 'revised'],
    ['What’s the purpose of the revised file?', 'revised'],
    ['What are the original and updated notices about?', null],
    ['Summarize the first document', 'original'],
  ]) assert.deepEqual(parseOverviewQuestion(question), { role }, question);
});

test('topic terms inside unrelated questions do not hijack report Q&A', () => {
  for (const q of [
    'Which topic changed in the original PDF?',
    'What is the application deadline in the revised notice?',
    'What topic is discussed in section 4 of the PDF?',
    'What is the topic of the most recent fee change in the notice?',
    'What topic does the application fee cover in this PDF?',
    'What is the intergalactic scholarship eligibility?',
  ]) assert.equal(parseOverviewQuestion(q), null, q);
});

for (const role of ['original', 'revised']) {
  test(`actual showcase PDF opening yields the same verbatim topic, linked to the selected ${role} page`, async () => {
    const fixture = showcase.sources.find(source => source.role === role);
    const file = new File([Buffer.from(fixture.base64, 'base64')], 'ignored-alias.pdf');
    const opening = await extractBrowserPdfOpening({ file, role }, showcase.report, openPdf);
    const overview = selectOverview(opening.passages, opening.coverage, opening.openingPages);
    const quote = overview.heading ?? overview.purpose;
    assert.ok(quote);
    assert.equal(quote.text, 'Riverton Student Grant');
    assert.equal(quote.role, role);
    assert.equal(quote.filename, fixture.name);
    assert.equal(quote.page, 1);
    assert.ok(opening.passages.includes(quote));
    assert.equal(overview.openingPages, 1);
  });
}

test('wrong role or changed bytes are rejected before opening a PDF', async () => {
  const original = showcase.sources.find(source => source.role === 'original');
  const file = new File([Buffer.from(original.base64, 'base64')], original.name);
  let opens = 0;
  await assert.rejects(extractBrowserPdfOpening({ file, role: 'revised' }, showcase.report, async () => {
    opens++;
    throw new Error('should not open');
  }), /do not match/);
  assert.equal(opens, 0);
});

function fixture(pages, fileName = 'title-in-filename-must-not-count.pdf') {
  const data = Buffer.from('%PDF-1.7\nmock-reader-test');
  const file = new File([data], fileName);
  const report = { documents: [{
    id: 'original', filename: fileName, sha256: createHash('sha256').update(data).digest('hex'),
    page_count: pages.length,
  }] };
  const seen = [];
  let destroyed = false;
  const loader = async () => ({
    numPages: pages.length,
    getPage: async page => {
      seen.push(page);
      return { getTextContent: async () => ({
        items: pages[page - 1].map(str => ({ str, hasEOL: true })),
      }) };
    },
    destroy: () => { destroyed = true; },
  });
  return { file, report, seen, loader, wasDestroyed: () => destroyed };
}

test('two scanned opening pages give no citation even when later text supplies a tempting title', async () => {
  const { file, report, seen, loader, wasDestroyed } = fixture([[], [], ['Unrelated Later Title']]);
  const result = await extractBrowserPdfOpening({ file, role: 'original' }, report, loader);
  assert.deepEqual(seen, [1, 2]);
  assert.ok(wasDestroyed());
  assert.equal(result.coverage.pagesWithText, 0);
  const overview = selectOverview(result.passages, result.coverage, result.openingPages);
  assert.equal(overview.heading, null);
  assert.equal(overview.purpose, null);
  assert.deepEqual(overview.openingQuotes, []);
});

test('purpose after an empty opening page stays on page two, never takes a neighboring role or filename', async () => {
  const { file, report, loader } = fixture([[], ['Subject: Accessibility improvement grants'], ['Unrelated Later Title']]);
  const result = await extractBrowserPdfOpening({ file, role: 'original' }, report, loader);
  const valid = result.passages[0];
  const fake = [
    { ...valid, role: 'revised', text: 'Subject: wrong role' },
    { ...valid, filename: 'different.pdf', text: 'Subject: wrong file' },
    { ...valid, page: 3, text: 'Subject: wrong page' },
  ];
  const overview = selectOverview([...fake, valid], result.coverage, result.openingPages);
  assert.equal(overview.purpose, valid);
  assert.equal(overview.purpose.page, 2);
  assert.equal(overview.heading, null);
});

test('a prose-only opening remains an excerpt, not a fabricated heading', async () => {
  const { file, report, loader } = fixture([['Registration will open before the next term begins.']]);
  const result = await extractBrowserPdfOpening({ file, role: 'original' }, report, loader);
  const overview = selectOverview(result.passages, result.coverage, result.openingPages);
  assert.equal(overview.heading, null);
  assert.equal(overview.purpose, null);
  assert.deepEqual(overview.openingQuotes, result.passages);
});

test('cancelled extraction releases the PDF reader and never returns partial overview', async () => {
  const controller = new AbortController();
  const f = fixture([['Riverton Student Grant']]);
  await assert.rejects(extractBrowserPdfOpening({ file: f.file, role: 'original' }, f.report, async () => {
    const document = await f.loader();
    const getPage = document.getPage;
    document.getPage = async page => {
      const reading = await getPage(page);
      controller.abort();
      return reading;
    };
    return document;
  }, controller.signal), { name: 'AbortError' });
  assert.ok(f.wasDestroyed());
});
