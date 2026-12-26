import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildBrowserSourceIndex, extractPageLines, linesFromTextItems, passagesFromLines,
  isTextItem, sha256Hex, sourceIndexSummary, tokensForPassage,
} from '../frontend/src/chat/pdfText.ts';
import { pdfSearchPresentation } from '../frontend/src/chat/pdfSearchPresentation.ts';
import { buildFullTextIndex, answerFromFullText } from '../frontend/src/chat/sourceAnswers.ts';
import { report } from './chat-fixtures.mjs';

const rawOriginal = '%PDF-1.7\nOriginal fictional notice document\n%%EOF';
const rawRevised = '%PDF-1.7\nRevised fictional notice document\n%%EOF';

async function fixtures(override = {}) {
  const original = new File([rawOriginal], 'original-notice.pdf', { type: 'application/pdf' });
  const revised = new File([rawRevised], 'revised-notice.pdf', { type: 'application/pdf' });
  const originals = [
    [{ str: 'Registration application deadline: ', hasEOL: false, transform: [1, 0, 0, 1, 12, 700] },
      { str: '10 June 2026', hasEOL: true, transform: [1, 0, 0, 1, 250, 700] },
      { str: 'Chemistry practical takes place in room 12', hasEOL: true, transform: [1, 0, 0, 1, 12, 650] }],
    [{ str: 'Examination fee INR 400', hasEOL: true, transform: [1, 0, 0, 1, 12, 700] }],
  ];
  const revisedContents = [
    [{ str: 'Registration application deadline: ', hasEOL: false, transform: [1, 0, 0, 1, 12, 700] },
      { str: '20 June 2026', hasEOL: true, transform: [1, 0, 0, 1, 250, 700] },
      { str: 'Chemistry practical takes place in room 12', hasEOL: true, transform: [1, 0, 0, 1, 12, 650] }],
    [{ str: 'Examination fee INR 450', hasEOL: true, transform: [1, 0, 0, 1, 12, 700] }],
  ];
  const config = { original: originals, revised: revisedContents, ...override };
  const hashes = [
    await sha256Hex(new Uint8Array(await original.arrayBuffer())),
    await sha256Hex(new Uint8Array(await revised.arrayBuffer())),
  ];
  const r = report([], {
    documents: report([]).documents.map((doc, i) => ({ ...doc, sha256: hashes[i] })),
  });
  const files = [{ file: original, role: 'original' }, { file: revised, role: 'revised' }];
  const destroyed = [];
  let opens = 0;
  const loader = async (_data) => {
    const role = opens++ === 0 ? 'original' : 'revised';
    const contents = config[role];
    return {
      numPages: contents.length,
      getPage: async (number) => ({ getTextContent: async () => ({ items: contents[number - 1] }) }),
      destroy: async () => { destroyed.push(role); },
    };
  };
  return { files, report: r, loader, destroyed, getOpens: () => opens };
}

async function indexed(options = {}) {
  const fixture = await fixtures(options);
  const source = await buildBrowserSourceIndex(fixture.files, fixture.report, fixture.loader);
  return { ...fixture, source, index: buildFullTextIndex(source) };
}

test('PDF item validator rejects type-only and non-string fragments', () => {
  assert.equal(isTextItem({ str: 'Foo' }), true);
  assert.equal(isTextItem({ type: 'Text' }), false);
  assert.equal(isTextItem({ str: 42 }), false);
  assert.equal(isTextItem(null), false);
  assert.equal(isTextItem('text'), false);
});

test('reading-order line assembly respects text item end-of-line markers', () => {
  const result = linesFromTextItems([
    { str: 'Application' }, { str: 'deadline', hasEOL: true },
    { str: '20 June 2026', hasEOL: true },
  ]);
  assert.deepEqual(result, ['Application deadline', '20 June 2026']);
});

test('different text baselines are never silently merged into a table sentence', () => {
  const result = linesFromTextItems([
    { str: 'Earlier', transform: [1, 0, 0, 1, 10, 200] },
    { str: 'Revised', transform: [1, 0, 0, 1, 10, 160] },
  ]);
  assert.deepEqual(result, ['Earlier', 'Revised']);
});

test('nearby baseline fragments can be combined into a line', () => {
  const result = linesFromTextItems([
    { str: 'Registration', transform: [1, 0, 0, 1, 10, 200] },
    { str: 'deadline', hasEOL: true, transform: [1, 0, 0, 1, 100, 200.5] },
  ]);
  assert.deepEqual(result, ['Registration deadline']);
});

test('non-text items are ignored without crashing', () => {
  assert.deepEqual(linesFromTextItems([null, undefined, { foo: 2 }, 5, { str: 'Real source', hasEOL: true }]), ['Real source']);
});

test('overlong text items and lines are split into bounded segments', () => {
  const lines = linesFromTextItems([{ str: 'x'.repeat(2000), hasEOL: true }]);
  assert.equal(lines.length, 3);
  assert.ok(lines.every(line => line.length <= 800));
  const passages = passagesFromLines(lines, 'original', 'original-notice.pdf', 1);
  assert.ok(passages.every(passage => passage.text.length <= 320));
});

test('passage segments never cross page identities', () => {
  const parts = passagesFromLines(['Hello world ' + 'x'.repeat(700)], 'revised', 'revised-notice.pdf', 2, 20);
  assert.ok(parts.length >= 3);
  assert.ok(parts.every(part => part.role === 'revised' && part.page === 2));
  assert.equal(parts[0].ordinal, 20);
  assert.equal(parts.at(-1).ordinal, 20 + parts.length - 1);
});

test('SHA-256 calculation is deterministic, lowercase and 64 hexadecimal chars', async () => {
  const bytes = new TextEncoder().encode('known source');
  const first = await sha256Hex(bytes);
  assert.match(first, /^[0-9a-f]{64}$/);
  assert.equal(first, await sha256Hex(bytes));
});

test('source index checks both source fingerprints and page counts', async () => {
  const { source, destroyed } = await indexed();
  assert.deepEqual(destroyed, ['original', 'revised']);
  assert.equal(source.documents.length, 2);
  assert.equal(source.passages.length, 6);
  assert.equal(source.documents[0].pagesWithText, 2);
  assert.equal(source.documents[1].pagesWithText, 2);
  assert.equal(source.limited, false);
});

test('real file bytes never appear in the serialized source index metadata', async () => {
  const { source } = await indexed();
  const flat = JSON.stringify(sourceIndexSummary(source));
  assert.ok(!flat.includes('Original fictional notice document'));
  assert.ok(!flat.includes('Revised fictional notice document'));
  assert.ok(flat.includes('passages'));
});

test('a mismatched hash fails closed before PDF.js is invoked', async () => {
  const f = await fixtures();
  f.report.documents[0].sha256 = '0'.repeat(64);
  await assert.rejects(() => buildBrowserSourceIndex(f.files, f.report, f.loader), /fingerprint/);
  assert.equal(f.getOpens(), 0);
});

test('sanitized display filenames do not cause false rejects when SHA-256 matches', async () => {
  const f = await fixtures();
  f.files[0].file = new File([rawOriginal], 'directory\u202espof.pdf', { type: 'application/pdf' });
  const source = await buildBrowserSourceIndex(f.files, f.report, f.loader);
  assert.equal(source.documents[0].filename, 'original-notice.pdf');
  assert.ok(source.passages.filter(p => p.role === 'original').every(p => p.filename === 'original-notice.pdf'));
  assert.equal(f.getOpens(), 2);
});

test('different server and browser page counts reject source indexing', async () => {
  const f = await fixtures();
  f.report.documents[0].page_count = 9;
  await assert.rejects(() => buildBrowserSourceIndex(f.files, f.report, f.loader), /number of PDF pages/);
  assert.deepEqual(f.destroyed, ['original']);
});

test('wrong order of uploaded roles cannot produce a partial index', async () => {
  const f = await fixtures();
  await assert.rejects(() => buildBrowserSourceIndex([...f.files].reverse(), f.report, f.loader), /distinct original/);
});

test('identical file objects cannot impersonate original and revised roles', async () => {
  const f = await fixtures();
  await assert.rejects(() => buildBrowserSourceIndex([
    { file: f.files[0].file, role: 'original' }, { file: f.files[0].file, role: 'revised' },
  ], f.report, f.loader), /distinct original/);
});

test('zero-byte file is rejected before hash or parsing', async () => {
  const f = await fixtures();
  f.files[0].file = new File([], 'original-notice.pdf');
  await assert.rejects(() => buildBrowserSourceIndex(f.files, f.report, f.loader), /empty or exceeds/);
});

test('file without a PDF header is rejected', async () => {
  const f = await fixtures();
  const bytes = new File(['not a PDF document'], 'original-notice.pdf');
  f.files[0].file = bytes;
  f.report.documents[0].sha256 = await sha256Hex(new Uint8Array(await bytes.arrayBuffer()));
  await assert.rejects(() => buildBrowserSourceIndex(f.files, f.report, f.loader), /PDF header/);
});

test('oversized sources are rejected without making the loader process them', async () => {
  const f = await fixtures();
  f.files[0].file = new File([new Uint8Array(11 * 1024 * 1024)], 'original-notice.pdf');
  await assert.rejects(() => buildBrowserSourceIndex(f.files, f.report, f.loader), /10 MiB/);
  assert.equal(f.getOpens(), 0);
});

test('aborting before parsing prevents any work', async () => {
  const f = await fixtures();
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(() => buildBrowserSourceIndex(f.files, f.report, f.loader, controller.signal), /cancelled/);
  assert.equal(f.getOpens(), 0);
});

test('aborting between pages releases PDF-reader resources', async () => {
  const f = await fixtures();
  const controller = new AbortController();
  const loader = async bytes => {
    const reader = await f.loader(bytes);
    return { ...reader, getPage: async number => {
      controller.abort();
      return reader.getPage(number);
    } };
  };
  await assert.rejects(() => buildBrowserSourceIndex(f.files, f.report, loader, controller.signal), /cancelled/);
  assert.deepEqual(f.destroyed, ['original']);
});

test('reader failure propagates and resources are released', async () => {
  const f = await fixtures();
  const loader = async bytes => {
    const reader = await f.loader(bytes);
    return { ...reader, getPage: async () => { throw new Error('malformed page'); } };
  };
  await assert.rejects(() => buildBrowserSourceIndex(f.files, f.report, loader), /malformed page/);
  assert.deepEqual(f.destroyed, ['original']);
});

test('unreadable page increases explicit coverage warning', async () => {
  const f = await fixtures({ original: [[], []] });
  const source = await buildBrowserSourceIndex(f.files, f.report, f.loader);
  assert.equal(source.documents[0].pagesWithText, 0);
  assert.deepEqual(source.documents[0].pagesWithoutText, [1, 2]);
  assert.ok(source.warnings.some(warning => warning.includes('does not perform OCR')));
});

test('source index exposes text only as source-attributed quotes', async () => {
  const { source } = await indexed();
  for (const passage of source.passages) {
    assert.ok(passage.textLayerOnly);
    assert.match(passage.filename, /^original|revised/);
    assert.ok([1, 2].includes(passage.page));
  }
});

test('the source-token inventory is normalized', async () => {
  const { source } = await indexed();
  assert.ok(tokensForPassage(source.passages[0]).has('application'));
  assert.ok(tokensForPassage(source.passages[0]).has('deadline'));
});

test('full-text Q&A cites the original and revised deadline excerpts', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'Compare registration application deadlines');
  assert.equal(answer.status, 'sources_found');
  assert.ok(answer.citations.some(c => c.role === 'original'));
  assert.ok(answer.citations.some(c => c.role === 'revised'));
  assert.ok(answer.citations.every(c => c.source === 'browser_text_layer'));
  assert.match(answer.warning, /multi-column tables/);
});

test('full-text Q&A for revised fee only quotes the revised PDF', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'What is the revised examination fee?');
  assert.ok(answer.citations.length > 0);
  assert.ok(answer.citations.every(c => c.role === 'revised'));
});

test('full-text Q&A can find content not represented in comparison findings', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'Where is the chemistry practical?');
  assert.equal(answer.status, 'sources_found');
  assert.match(answer.citations[0].text, /Chemistry practical/);
});

test('an unrelated question abstains', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'Can I get a scholarship for astrophysics at IIT?');
  assert.equal(answer.status, 'not_found');
  assert.equal(answer.citations.length, 0);
});

test('asking for issuer authority never returns source-text proof', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'Is this an official notice?');
  assert.equal(answer.status, 'incomplete');
  assert.equal(answer.citations.length, 0);
});

test('search answer does not hallucinate a final date', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'What is the registration application deadline?');
  assert.match(answer.sentences.join(' '), /not a generated interpretation/);
  assert.ok(!answer.sentences.join(' ').includes('20 June 2026'));
  assert.ok(answer.citations.some(citation => citation.text.includes('20 June 2026')));
});

test('a comparison with only one document matching stays explicitly uncertain', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'Compare the fee for general applicants vs physics stream');
  assert.ok(answer.status === 'not_found' || answer.sentences.some(s => s.includes('Do not assume')));
});

test('full-text comparison with matching text from only one source is incomplete', async () => {
  const { index } = await indexed({
    revised: [
      [{ str: 'Mathematics workshop starts at noon', hasEOL: true }],
      [{ str: 'Bring a blue notebook', hasEOL: true }],
    ],
  });
  const answer = answerFromFullText(index, 'Compare registration application deadlines');
  assert.deepEqual(answer.citations.map(citation => citation.role), ['original']);
  assert.equal(answer.status, 'incomplete');
  assert.match(answer.sentences.join(' '), /Do not assume/);
});

test('a two-citation comparison preserves both qualified roles despite unequal ranks', async () => {
  const { source } = await indexed();
  const original = source.passages.find(passage => passage.role === 'original');
  const revised = source.passages.find(passage => passage.role === 'revised');
  const passages = [
    { ...original, text: 'Dental registration deadline is 10 June' },
    { ...original, text: 'Dental registration deadline is 12 June' },
    { ...original, text: 'Dental registration deadline is 14 June' },
    { ...revised, text: 'Dental deadline is 20 June' },
    ...source.passages.filter(passage => /Chemistry|Examination/.test(passage.text)),
  ];
  const answer = answerFromFullText(buildFullTextIndex({ ...source, passages }),
    'Compare dental registration deadlines', 2);
  assert.equal(answer.status, 'sources_found');
  assert.deepEqual(answer.citations.map(citation => citation.role), ['original', 'revised']);
  assert.match(answer.citations[1].text, /20 June/);
});

test('a one-citation comparison discloses its evidence is incomplete', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'Compare registration application deadlines', 1);
  assert.equal(answer.citations.length, 1);
  assert.equal(answer.status, 'incomplete');
  assert.match(answer.sentences.join(' '), /shown from only one document/);
});

test('duplicates do not consume the citation limit for single-document questions', async () => {
  const { source } = await indexed();
  const original = source.passages.find(passage => passage.role === 'original');
  const passages = [
    { ...original, text: 'Examination fee is INR 400' },
    { ...original, text: 'Examination fee is INR  400' },
    { ...original, page: 2, text: 'Examination fee is INR 450' },
    ...source.passages.filter(passage => !/Examination/.test(passage.text)),
  ];
  const answer = answerFromFullText(buildFullTextIndex({ ...source, passages }),
    'What is the original examination fee?', 2);
  assert.equal(answer.status, 'sources_found');
  assert.deepEqual(answer.citations.map(citation => [citation.role, citation.page]),
    [['original', 1], ['original', 2]]);
});

test('empty source text cannot be treated as negative evidence', async () => {
  const f = await fixtures({ original: [[], []], revised: [[], []] });
  const source = await buildBrowserSourceIndex(f.files, f.report, f.loader);
  const answer = answerFromFullText(buildFullTextIndex(source), 'registration deadline');
  assert.equal(answer.status, 'not_found');
});

test('max answer citation parameter is capped', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'registration deadline', 5000);
  assert.ok(answer.citations.length <= 10);
});

test('invalid source question produces no citation', async () => {
  const { index } = await indexed();
  for (const question of ['', ' ', 'x'.repeat(501)]) {
    const answer = answerFromFullText(index, question);
    assert.equal(answer.status, 'not_found');
    assert.equal(answer.citations.length, 0);
  }
});

test('rank tie resolution is deterministic', async () => {
  const { index } = await indexed();
  const answer = answerFromFullText(index, 'registration deadline');
  for (let i = 0; i < 20; i += 1) {
    assert.deepEqual(answerFromFullText(index, 'registration deadline'), answer);
  }
});


test('per-page character limits bound text decompression and expose truncation', () => {
  const items = Array.from({ length: 100 }, (_, i) => ({ str: `${i}-` + 'x'.repeat(1000), hasEOL: true }));
  const result = extractPageLines(items);
  assert.equal(result.truncated, true);
  assert.ok(result.lines.join('').length <= 80000);
  assert.ok(result.lines.length > 0);
});

test('an oversized single text item is bounded before normalization', () => {
  const result = extractPageLines([{ str: 'A'.repeat(250000), hasEOL: true }]);
  assert.equal(result.truncated, true);
  assert.ok(result.lines.every(line => line.length <= 800));
  assert.equal(result.lines.join('').length, 80000);
});

test('browser indexing reports per-page text caps as limited coverage', async () => {
  const f = await fixtures({ original: [
    [{ str: 'x'.repeat(100000), hasEOL: true }],
    [{ str: 'fee INR 400', hasEOL: true }],
  ] });
  const index = await buildBrowserSourceIndex(f.files, f.report, f.loader);
  assert.equal(index.limited, true);
  assert.ok(index.warnings.some(warning => warning.includes('browser text extraction budget')));
  assert.ok(index.documents[0].truncatedPassages > 0);
});


test('distant columns on a shared PDF baseline cannot become one false factual quote', () => {
  const rows = [
    { str: 'Fee is INR 100', width: 88, transform: [1, 0, 0, 1, 20, 500] },
    { str: 'Deadline is 10 June', width: 90, transform: [1, 0, 0, 1, 440, 500] },
  ];
  assert.deepEqual(linesFromTextItems(rows), ['Fee is INR 100', 'Deadline is 10 June']);
});

test('ordinary adjacent glyph positions remain together with declared widths', () => {
  const rows = [
    { str: 'Application', width: 60, transform: [1, 0, 0, 1, 20, 500] },
    { str: 'deadline', width: 40, transform: [1, 0, 0, 1, 85, 500], hasEOL: true },
  ];
  assert.deepEqual(linesFromTextItems(rows), ['Application deadline']);
});

test('backward column jumps split out-of-order text into separate passages', () => {
  const rows = [
    { str: 'Revised date 12 June', width: 110, transform: [1, 0, 0, 1, 380, 500] },
    { str: 'Original date 10 June', width: 110, transform: [1, 0, 0, 1, 20, 500] },
  ];
  assert.deepEqual(linesFromTextItems(rows), ['Revised date 12 June', 'Original date 10 June']);
});

test('coordinated fee comparisons do not silently discard a requested type', async () => {
  const f = await fixtures({
    original: [[
      { str: 'Application fee INR 100', hasEOL: true },
      { str: 'Examination fee INR 200', hasEOL: true },
    ], [{ str: 'Read the rest of the notice.', hasEOL: true }]],
    revised: [[
      { str: 'Application fee INR 150', hasEOL: true },
      { str: 'Examination fee INR 250', hasEOL: true },
    ], [{ str: 'Read the rest of the notice.', hasEOL: true }]],
  });
  const index = buildFullTextIndex(await buildBrowserSourceIndex(f.files, f.report, f.loader));
  for (const question of [
    'Compare application and examination fees',
    'Compare application fee and examination fee',
    'Compare examination or application fees',
    'Compare application versus examination charges',
  ]) {
    const answer = answerFromFullText(index, question);
    assert.equal(answer.status, 'incomplete', question);
    assert.equal(answer.heading, 'Choose one fee type', question);
    assert.deepEqual(answer.citations, [], question);
  }

  const oneType = answerFromFullText(index, 'Compare application fee in original and revised notices');
  assert.equal(oneType.heading, 'Matching PDF text passages');
  assert.deepEqual(oneType.citations.map(({ role, page, text }) => [role, page, text]), [
    ['original', 1, 'Application fee INR 100'], ['revised', 1, 'Application fee INR 150'],
  ]);
});

test('completed extraction without indexable passages shows an empty search state', async () => {
  const { source } = await indexed();
  const empty = buildFullTextIndex({ ...source, passages: [] });
  const populated = buildFullTextIndex(source);
  const emptyPresentation = pdfSearchPresentation(empty.entries.length, false);
  assert.equal(emptyPresentation.canSearch, false);
  assert.equal(emptyPresentation.empty, true);
  assert.equal(emptyPresentation.blocked, true);
  assert.match(emptyPresentation.status, /No searchable PDF text/);
  const ready = pdfSearchPresentation(populated.entries.length, false);
  assert.equal(ready.canSearch, true);
  assert.equal(ready.empty, false);
  assert.equal(ready.blocked, false);
  for (const state of [pdfSearchPresentation(undefined, false), pdfSearchPresentation(0, true)]) {
    assert.equal(state.canSearch, false);
    assert.equal(state.empty, false);
  }
  assert.equal(pdfSearchPresentation(0, true).blocked, true);
});
