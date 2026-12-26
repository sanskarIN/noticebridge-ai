import test from 'node:test';
import assert from 'node:assert/strict';
import { answerDocumentChat, describeDocumentChatReadFailure, loadDocumentChat, releaseDocumentChat } from '../src/chat/documentChat.ts';

const file = (name = 'notice.pdf', value = '%PDF-1.7 test fixture') =>
  new File([value], name, { type: 'application/pdf' });
const deadline = 'Applications close on March 18, 2026.';
const fee = 'Application fee: USD 45.';
const question = 'When do applications close?';

function fake(pages, tracking = {}) {
  return async () => {
    tracking.opens = (tracking.opens ?? 0) + 1;
    return {
      numPages: pages.length,
      getPage: async number => ({
        getTextContent: async () => ({
          items: pages[number - 1].map(str => ({ str, hasEOL: true })),
        }),
      }),
      destroy: () => { tracking.closes = (tracking.closes ?? 0) + 1; },
    };
  };
}

test('no attachment, spoofed metadata, and released source cannot answer', async () => {
  const tracking = {};
  const source = await loadDocumentChat(file(), undefined, fake([[deadline]], tracking));
  assert.equal(tracking.opens, 1);
  assert.equal(tracking.closes, 1);
  for (const absent of [null, undefined, { ...source }]) {
    const answer = answerDocumentChat(absent, question);
    assert.equal(answer.heading, 'Attach a PDF first');
    assert.deepEqual(answer.citations, []);
  }
  releaseDocumentChat(source);
  assert.equal(answerDocumentChat(source, question).heading, 'Attach a PDF first');
});

test('one PDF returns exact page/quote for supported deadline and fee, without comparison role', async () => {
  const source = await loadDocumentChat(file('City.pdf'), undefined, fake([[fee], [deadline]]));
  assert.equal(source.totalPages, 2);
  assert.match(source.sha256, /^[a-f0-9]{64}$/u);
  const answer = answerDocumentChat(source, question);
  assert.equal(answer.status, 'sources_found');
  assert.equal(answer.citations.length, 1);
  assert.equal(answer.citations[0].filename, 'City.pdf');
  assert.equal(answer.citations[0].page, 2);
  assert.equal(answer.citations[0].text, deadline);
  assert.equal('role' in answer.citations[0], false);
  assert.equal(answerDocumentChat(source, 'What is the application fee?').citations[0]?.text, fee);
});

test('unrelated, authority and comparison questions do not invent answers', async () => {
  const source = await loadDocumentChat(file(), undefined, fake([[deadline]]));
  for (const query of ['Where is the aquarium?', 'Which application deadline is currently in force?',
    'Compare the application deadlines in the original and revised notices.']) {
    assert.deepEqual(answerDocumentChat(source, query).citations, [], query);
  }
});

test('unreadable and scanned PDFs are distinct; mixed text is incomplete', async () => {
  await assert.rejects(loadDocumentChat(file(), undefined, fake([[]])), /No selectable text/u);
  const bad = async () => { throw new Error('internal read detail'); };
  await assert.rejects(loadDocumentChat(file(), undefined, bad), /could not be read/u);
  const password = async () => { const error = new Error('private detail'); error.name = 'PasswordException'; throw error; };
  await assert.rejects(loadDocumentChat(file(), undefined, password), /password-protected/u);
  const mixed = await loadDocumentChat(file(), undefined, fake([[deadline], []]));
  assert.deepEqual(mixed.pagesWithoutText, [2]);
  assert.equal(answerDocumentChat(mixed, question).status, 'incomplete');
});

test('attachment bounds and header validation reject before opening', async () => {
  const tracking = {};
  const loader = fake([[deadline]], tracking);
  await assert.rejects(loadDocumentChat(file('wrong.txt'), undefined, loader), /Other document formats/u);
  await assert.rejects(loadDocumentChat(file('fake.pdf', 'not a PDF'), undefined, loader), /PDF header/u);
  await assert.rejects(loadDocumentChat(file('large.pdf', new Uint8Array(10 * 1024 * 1024 + 1)), undefined, loader), /10 MiB/u);
  assert.equal(tracking.opens, undefined);
});

test('abort destroys the reader and a replacement cannot inherit citations', async () => {
  const controller = new AbortController();
  const tracking = {};
  await assert.rejects(loadDocumentChat(file('stale.pdf'), controller.signal, async bytes => {
    const reader = await fake([[deadline]], tracking)(bytes);
    controller.abort();
    return reader;
  }), { name: 'AbortError' });
  assert.equal(tracking.closes, 1);
  const old = await loadDocumentChat(file('old.pdf'), undefined, fake([[deadline]]));
  const next = await loadDocumentChat(file('new.pdf', '%PDF-1.7 replacement'), undefined, fake([[fee]]));
  releaseDocumentChat(old);
  assert.notEqual(old.sha256, next.sha256);
  assert.deepEqual(answerDocumentChat(next, question).citations, []);
  assert.deepEqual(answerDocumentChat(old, question).citations, []);
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

test('abort returns while loader is still pending and destroys a late reader exactly once', async () => {
  const controller = new AbortController();
  const entered = deferred();
  const open = deferred();
  const disposed = deferred();
  let count = 0;
  const result = loadDocumentChat(file(), controller.signal, (_data, activeSignal) => {
    assert.equal(activeSignal, controller.signal);
    entered.resolve();
    return open.promise;
  });
  await entered.promise;
  controller.abort();
  await assert.rejects(result, { name: 'AbortError' });
  open.resolve({ numPages: 1, getPage: async () => assert.fail('stale page'), destroy: () => { count++; disposed.resolve(); } });
  await disposed.promise;
  assert.equal(count, 1);
});

test('abort tears down a reader before pending text extraction settles', async () => {
  const controller = new AbortController();
  const entered = deferred();
  const pendingText = deferred();
  const disposed = deferred();
  let count = 0;
  const result = loadDocumentChat(file(), controller.signal, async () => ({
    numPages: 1,
    getPage: async () => ({ getTextContent: () => { entered.resolve(); return pendingText.promise; } }),
    destroy: () => { count++; disposed.resolve(); return Promise.reject(new Error('late teardown error')); },
  }));
  await entered.promise;
  controller.abort();
  await assert.rejects(result, { name: 'AbortError' });
  await disposed.promise;
  pendingText.reject(new Error('late worker shutdown error'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(count, 1);
});

test('different attachment bytes with the same name cannot revive released evidence', async () => {
  const first = await loadDocumentChat(file('Notice.pdf'), undefined, fake([[deadline]]));
  releaseDocumentChat(first);
  const second = await loadDocumentChat(file('Notice.pdf', '%PDF-1.7 completely different'), undefined, fake([[fee]]));
  assert.equal(first.filename, second.filename);
  assert.notEqual(first.sha256, second.sha256);
  assert.equal(answerDocumentChat(first, question).heading, 'Attach a PDF first');
  assert.deepEqual(answerDocumentChat(second, question).citations, []);
  assert.equal(answerDocumentChat(second, 'What is the application fee?').citations[0]?.text, fee);
});

test('colloquial overview cites the actual opening of the current PDF', async () => {
  const title = 'Alder Creek River Monitoring Plan';
  const purpose = 'Abstract: This plan describes how volunteers measure water quality in Alder Creek.';
  const source = await loadDocumentChat(file('unrelated-filename.pdf'), undefined, fake([[title, purpose], [fee]]));
  for (const q of ['What inside this?', 'What is this about?', 'Summarize it.', 'What is this PDF about?']) {
    const answer = answerDocumentChat(source, q);
    assert.equal(answer.heading, 'Document overview', q);
    assert.deepEqual(answer.citations.map(x => [x.page, x.text]), [[1, title], [1, purpose]]);
  }
  assert.deepEqual(answerDocumentChat(source, 'Who will pay for my housing?').citations, []);
  releaseDocumentChat(source);
  const replacement = await loadDocumentChat(file('unrelated-filename.pdf', '%PDF-1.7 changed content'),
    undefined, fake([[deadline], [fee]]));
  assert.equal(answerDocumentChat(source, 'What inside this?').heading, 'Attach a PDF first');
  assert.equal(answerDocumentChat(replacement, 'What inside this?').heading, 'No supported overview found');
});

test('overview refuses ambiguous same-page columns instead of joining them or picking a subject', async () => {
  const source = await loadDocumentChat(file(), undefined, async () => ({
    numPages: 1,
    getPage: async () => ({ getTextContent: async () => ({ items: [
      { str: 'Abstract: This document covers river water testing.', transform: [1, 0, 0, 1, 48, 720], width: 135 },
      { str: 'Purpose: This notice covers railway maintenance.', transform: [1, 0, 0, 1, 320, 720], width: 100, hasEOL: true },
    ] }) }),
    destroy() {},
  }));
  const answer = answerDocumentChat(source, 'What is inside this PDF?');
  assert.equal(answer.heading, 'No supported overview found');
  assert.deepEqual(answer.citations, []);
});

test('overview preserves scope, refuses malformed labels, and never follows contents', async () => {
  const irrelevant = 'The following section provides general administrative information about filing documents.';
  for (const pages of [
    [['Table of contents', irrelevant]],
    [['Abstract: See the appendix for the actual project description.', irrelevant]],
    [['Purpose: This preserves incomplete proof…', irrelevant]],
    [['Abstract: Water sampling schedule', 'Overview: Railway maintenance scope']],
    [[fee], [deadline], ['Purpose: This discusses a third page only.']],
  ]) {
    const source = await loadDocumentChat(file(), undefined, fake(pages));
    assert.deepEqual(answerDocumentChat(source, 'What is this document about?').citations, []);
  }
  const text = 'Purpose: This notice describes relocation grants for affected tenants.';
  const source = await loadDocumentChat(file(), undefined, fake([[], [text]]));
  const answer = answerDocumentChat(source, 'Please give me a brief overview of this PDF.');
  assert.equal(answer.status, 'incomplete');
  assert.deepEqual(answer.citations.map(x => [x.page, x.text]), [[2, text]]);
  for (const q of ['What is this PDF about housing?', 'Summarize this and compare the updated version.']) {
    assert.notEqual(answerDocumentChat(source, q).heading, 'Document overview');
  }
});

test('overview can cite a coherent first body line but does not mine later lines for an answer', async () => {
  const title = 'Alder Creek River Monitoring Plan';
  const opening = 'This monitoring plan describes how local volunteers can sample river water each month.';
  const plain = await loadDocumentChat(file(), undefined, fake([[title, opening]]));
  const answer = answerDocumentChat(plain, 'What does this file cover?');
  assert.deepEqual(answer.citations.map(x => x.text), [title, opening]);
  const narrow = await loadDocumentChat(file(), undefined, fake([[title, fee, opening]]));
  assert.deepEqual(answerDocumentChat(narrow, 'What inside this?').citations, []);
});


test('later opening pages can veto early excerpts without extending the selection budget', async () => {
  const label = 'Abstract: This document covers river water testing.';
  const competing = 'Purpose: This notice covers railway maintenance.';
  const filler = Array.from({ length: 15 }, (_, i) => 'Filing entry number ' + (i + 1));
  const plain = 'This monitoring plan describes how local volunteers can sample river water each month.';
  for (const [pages, expected] of [
    [[[label, ...filler], [competing]], []],
    [[[...filler, 'Filing entry number 16'], [label]], []],
    [[[plain, ...filler, 'Table of contents']], []],
    [[[label, ...filler], ['End of opening details']], [label]],
  ]) {
    const source = await loadDocumentChat(file(), undefined, fake(pages));
    assert.deepEqual(answerDocumentChat(source, 'What inside this?').citations.map(x => x.text), expected);
  }
});

test('read failure presentation has distinct actions without raw loader details', async () => {
  const issue = async loader => {
    try { await loadDocumentChat(file(), undefined, loader); }
    catch (error) { return describeDocumentChatReadFailure(error); }
    assert.fail('expected a read failure');
  };
  const empty = await issue(fake([[]]));
  const unreadable = await issue(async () => { throw new Error('private loader details'); });
  const locked = await issue(async () => { const e = new Error('private password detail'); e.name = 'PasswordException'; throw e; });
  assert.equal(empty.kind, 'no_selectable_text');
  assert.match(empty.nextStep, /text-selectable PDF.*does not|text-selectable PDF.*cannot/u);
  assert.equal(unreadable.kind, 'unreadable_pdf');
  assert.match(unreadable.nextStep, /viewer/u);
  assert.equal(locked.kind, 'password_required');
  assert.match(locked.nextStep, /unlocked/u);
  assert.doesNotMatch(JSON.stringify([empty, unreadable, locked]), /private/u);
});

test('searchable PDF with no match provides a next action, not a false absence or attachment warning', async () => {
  const source = await loadDocumentChat(file(), undefined, fake([[deadline]]));
  const answer = answerDocumentChat(source, 'Where is the aquarium?');
  assert.equal(answer.heading, 'No matching source passage');
  assert.equal(answer.status, 'not_found');
  assert.deepEqual(answer.citations, []);
  assert.match(answer.sentences.join(' '), /Try asking about one detail.*does not prove the information is absent/u);
  assert.equal(answerDocumentChat(source, question).citations[0]?.text, deadline);
});
