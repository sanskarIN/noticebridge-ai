import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';
import { feePdf } from '../e2e/fee-source-fixtures.mjs';
import showcase from '../src/showcase/generated.ts';
import { buildBrowserSourceIndex } from '../src/chat/pdfText.ts';
import { answerFromFullText, buildFullTextIndex } from '../src/chat/sourceAnswers.ts';

const roles = ['original', 'revised'];
const fonts = decodeURIComponent(new URL('../node_modules/pdfjs-dist/standard_fonts/', import.meta.url).pathname).replace(/^\/(?=[A-Za-z]:)/u, '');
const valid = [
  ['23 February 2026', 'Application deadline is 23 February 2026'],
  ['calendar-ordinal', 'Registration cutoff by 31st January 2026'],
  ['nonfeb-yearless', 'Applications close Jan. 31'],
  ['ISO leap', 'Applications close on 2028-02-29'],
  ['century leap', 'Closing date for registration: February 29, 2000'],
  ['month-first date preceding a closing event', 'On March 18, 2026, applications close.'],
  ['unrelated text after a date is not an alternate date', 'Applications close on March 18, 2026 and later notices describe interviews.'],
  ['date-leading ordinal with a printed clock', 'On Mar. 21st, 2026, applications will close at 6:30 pm IST.'],
  ['yearless leap possible', 'Last day to apply is 29 February'],
  ['clock remains a bridge', 'Last date to apply is at 6:30 pm IST on 30 April 2026'],
];
const invalid = [
  ['no February 31', 'Applications close on 31 February 2026'],
  ['ISO common year', 'Application deadline is 2026-02-29'],
  ['named common year', 'Applications close on February 29, 2026'],
  ['century common year', 'Registration closing date: 29 February 2100'],
  ['April maximum', 'Last day to apply is April 31'],
  ['September maximum', 'Applications close on 31 September'],
  ['no year zero', 'Applications close on January 5, 0000'],
  ['invalid month-first ordinal', 'Applications close on March 21th, 2026'],
  ['invalid ordinal on day 11', 'Applications close on March 11st, 2026'],
  ['calendar date cannot jump a sentence', 'On March 18, 2026, the council meets. Applications close later.'],
  ['opening is not closing', 'On March 18, 2026, registration opens.'],
  ['unscoped date role', 'On March 18, 2026, the interview booking period closes.'],
  ['calendar date is not a deadline when event is negated', 'On March 18, 2026, applications do not close.'],
  ['an inquiry does not state a closing date', 'On March 18, 2026, applications close? Clarification will follow.'],
  ['malformed printed clock cannot complete a leading-date clause', 'On March 18, 2026, applications close at 18:30.25.'],
  ['late fee is unrelated', 'Late application deadline is 2 June 2026'],
  ['not disclosed', 'The notice does not state the application deadline; updated 3 June 2026'],
];
const cases = [
  ...valid.map(([id, line]) => ({ id, original: [line], revised: ['Office contact is unchanged'],
    match: [line], question: 'When do applications close?', status: 'sources_found' })),
  ...invalid.map(([id, line]) => ({ id, original: [line], revised: ['Office contact is unchanged'],
    match: [], question: 'When do applications close?', status: 'not_found' })),
  ...[
    'Applications close on March 18-20, 2026.',
    'Applications close on March 18 or 20, 2026.',
    'Applications close on March 18, 2026 or April 1, 2026.',
    'Applications close on March 18, 2026 through April 1, 2026.',
  ].map(line => ({ id: 'explicit range or alternative: ' + line, original: [line],
    revised: ['Office hours were unchanged.'], match: [line],
    question: 'When do applications close?', status: 'incomplete', dateAlternatives: true })),
  { id: 'separate-line', original: ['Application deadline is being revised', '31 January 2026'],
    revised: ['New office is open'], match: [], question: 'When do applications close?', status: 'not_found' },
  { id: 'no assumed controlling notice', original: ['Applications close on 5 July 2026'],
    revised: ['Registration deadline is July 6, 2026'], match: [],
    question: 'Which application deadline is currently in force?', authority: true },
  { id: 'conflicting dates', original: ['Applications close on 5 July 2026'],
    revised: ['Registration deadline is July 6, 2026'], match: ['Applications close on 5 July 2026'],
    revisedMatch: ['Registration deadline is July 6, 2026'], question: 'Compare the application deadline',
    status: 'sources_found' },
  { id: 'revised date plus adjacent qualifier',
    original: ['Application deadline: 10 January 2027.', 'Council approval is still pending.'],
    revised: ['Application deadline: 17 February 2027.',
      'The revised deadline applies only if the council approves.', 'The cycling club meets after class.'],
    match: [], revisedMatch: ['Application deadline: 17 February 2027.'],
    revisedContext: [['The revised deadline applies only if the council approves.']],
    question: 'What is the application deadline in the revised notice?', status: 'incomplete' },
  { id: 'comparison keeps both roles with two citations',
    original: ['Application deadline: 10 January 2027.'],
    revised: ['The revised deadline is subject to council approval.',
      'Application deadline: 17 February 2027.'],
    match: ['Application deadline: 10 January 2027.'],
    revisedMatch: ['Application deadline: 17 February 2027.'],
    revisedContext: [['The revised deadline is subject to council approval.']],
    question: 'Compare the application deadlines in the original and revised notices.', status: 'incomplete', count: 2 },
  { id: 'only a deadline-linked qualifier attaches',
    original: ['Application deadline: 10 January 2027.',
      'The facilities contract applies only if the council approves.'],
    revised: ['The revised logo draft still needs council approval.',
      'Application deadline: 17 February 2027.'],
    match: ['Application deadline: 10 January 2027.'],
    revisedMatch: ['Application deadline: 17 February 2027.'],
    question: 'Compare the application deadline', status: 'sources_found' },
  { id: 'nonadjacent condition does not attach',
    original: ['Application deadline: 10 January 2027.', 'The office is open.', 'The application deadline is tentative.'],
    revised: ['The revised logo draft still needs council approval.', 'Application deadline: 17 February 2027.'],
    match: ['Application deadline: 10 January 2027.'],
    revisedMatch: ['Application deadline: 17 February 2027.'],
    question: 'Compare the application deadline', status: 'sources_found' },
  { id: 'same-line qualifier remains inside main quotation',
    original: ['Application deadline is 10 January 2027, subject to council approval.'],
    revised: ['The office is open.'],
    match: ['Application deadline is 10 January 2027, subject to council approval.'],
    question: 'When do applications close?', status: 'incomplete', inlineQualifier: true },
  { id: 'cycling query does not acquire deadline context',
    original: ['Application deadline: 10 January 2027.', 'The original deadline is tentative.'],
    revised: ['The revised deadline applies only if the council approves.', 'The cycling club meets after class.'],
    match: [], revisedMatch: ['The cycling club meets after class.'],
    question: 'Where does the cycling club meet?', status: 'sources_found' },

  { id: 'another event deadline is never treated as an application condition',
    original: ['Application deadline: 10 January 2027.'],
    revised: ['Application deadline: 17 February 2027.',
      'The interview deadline applies only if the council approves.'],
    match: ['Application deadline: 10 January 2027.'],
    revisedMatch: ['Application deadline: 17 February 2027.'],
    question: 'Compare the application deadlines in the original and revised notices.', status: 'sources_found' },
  { id: 'other source role wording is never attached',
    original: ['Application deadline: 10 January 2027.'],
    revised: ['Application deadline: 17 February 2027.',
      'The original deadline applies only if the council approves.'],
    match: [], revisedMatch: ['Application deadline: 17 February 2027.'],
    question: 'What is the application deadline in the revised notice?', status: 'sources_found' },
  { id: 'a qualifier between competing dates is not assigned to either',
    original: ['Application deadline: 10 January 2027.'],
    revised: ['Application deadline: 17 February 2027.',
      'The revised deadline is tentative.', 'Application deadline: 18 February 2027.'],
    match: [], revisedMatch: ['Application deadline: 17 February 2027.', 'Application deadline: 18 February 2027.'],
    question: 'What is the application deadline in the revised notice?', status: 'incomplete', ambiguous: true },
  ...[
    'Subject to council approval, the application deadline is 17 February 2027.',
    'Application deadline is 17 February 2027 if the council approves.',
    'Application deadline is 17 February 2027 provided that the council approves.',
  ].map(line => ({ id: 'inline wording: ' + line, original: [line], revised: ['Office hours have changed.'],
    match: [line], question: 'When do applications close?', status: 'incomplete', inlineQualifier: true })),
];

async function openPdf(data) {
  const task = getDocument({ data, isEvalSupported: false, enableXfa: false,
    disableAutoFetch: true, disableStream: true, standardFontDataUrl: fonts });
  const pdf = await task.promise;
  return { numPages: pdf.numPages, getPage: page => pdf.getPage(page), destroy: () => task.destroy() };
}

for (const [i, fixture] of cases.entries()) {
  test(`PDF.js application deadlines: ${fixture.id}`, async () => {
    const generated = roles.map(role => ({ role, name: `fictional-${i}-${role}.pdf`,
      bytes: feePdf({ ...fixture, title: 'Fictional notice evidence test' }, role) }));
    const files = generated.map(({ role, name, bytes }) => ({
      role, file: new File([bytes], name, { type: 'application/pdf' }),
    }));
    const report = { ...showcase.report, documents: showcase.report.documents.map((doc, j) => ({
      ...doc, filename: generated[j].name, sha256: createHash('sha256').update(generated[j].bytes).digest('hex'),
    })) };
    const index = await buildBrowserSourceIndex(files, report, openPdf);
    for (const role of roles) {
      for (const line of fixture[role]) {
        assert.ok(index.passages.some(p => p.role === role && p.text === line),
          `missing PDF extraction: ${role} ${line}`);
      }
    }
    const actual = answerFromFullText(buildFullTextIndex(index), fixture.question, fixture.count);
    if (fixture.authority) {
      assert.equal(actual.heading, 'Official publication verification');
      assert.deepEqual(actual.citations, []);
      return;
    }
    assert.equal(actual.status, fixture.status);
    for (const role of roles) {
      const citations = actual.citations.filter(c => c.role === role);
      assert.deepEqual(citations.map(c => c.text), role === 'original' ? fixture.match : fixture.revisedMatch ?? []);
      assert.deepEqual(citations.map(c => c.conditionContext ?? []),
        role === 'revised' && fixture.revisedContext ? fixture.revisedContext : citations.map(() => []));
      assert.ok(citations.every(c => c.page === 1 && c.filename === generated.find(d => d.role === role).name));
    }
    if (fixture.ambiguous) assert.match(actual.sentences.join(' '), /more than one printed date/);
    if (fixture.dateAlternatives) assert.match(actual.sentences.join(' '), /date range or alternatives/i);
    if (fixture.revisedContext || fixture.inlineQualifier) {
      assert.match(actual.sentences.join(' '), /deadline.*(?:condition|provisional)/i);
    }
    if (fixture.match.length > 0) assert.match(actual.sentences.join(' '), /does not decide which notice is current/);
  });
}

test('cross-page deadline conditions are uncertainty only, without cross-page citations', () => {
  for (const role of ['original', 'revised']) {
    const filename = `fictional-${role}.pdf`;
    const date = 'Application deadline: 17 February 2027.';
    const adjacent = `The ${role} deadline applies only if council approves.`;
    const other = role === 'original' ? 'revised' : 'original';
    const quote = { role, filename, page: 1, ordinal: 0, text: date, textLayerOnly: true };
    const peer = { ...quote, page: 2, ordinal: 1, text: adjacent };
    const ask = (passages, requested = role) => answerFromFullText(buildFullTextIndex({
      documents: [], warnings: [], limited: false, passages,
    }), `What is the application deadline in the ${requested} notice?`);
    const maybe = ask([quote, peer]);
    assert.equal(maybe.status, 'incomplete');
    assert.match(maybe.sentences.join(' '), /page boundary/i);
    assert.equal(maybe.citations.length, 1);
    assert.deepEqual(maybe.citations[0], {
      role, filename, page: 1, text: date, source: 'browser_text_layer',
    });
    assert.doesNotMatch(JSON.stringify(maybe), /council approves/i);
    for (const unrelated of [
      [{ ...peer, role: other }],
      [{ ...peer, filename: 'different.pdf' }],
      [{ ...peer, page: 3 }],
      [{ ...peer, text: `The ${other} deadline applies only if council approves.` }],
      [{ ...peer, text: 'Workshop dinner admission is subject to approval.' }],
      [{ ...peer, text: 'NOTICE: Independent Cedar Hill event' }, { ...peer, ordinal: 2 }],
    ]) {
      const result = ask([quote, ...unrelated]);
      assert.equal(result.status, 'sources_found');
      assert.doesNotMatch(result.sentences.join(' '), /page boundary/i);
      assert.equal(result.citations.length, 1);
      assert.equal(result.citations[0].page, 1);
      assert.equal(result.citations[0].conditionContext, undefined);
    }
    for (const none of [ask([peer]), ask([quote, peer], other)]) {
      assert.equal(none.citations.length, 0);
      assert.doesNotMatch(none.sentences.join(' '), /page boundary/i);
    }
  }
});
