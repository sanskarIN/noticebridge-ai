import test from 'node:test';
import assert from 'node:assert/strict';
import { answerDocumentChat, loadDocumentChat, releaseDocumentChat } from '../src/chat/documentChat.ts';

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
