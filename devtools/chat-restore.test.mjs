import test from 'node:test';
import assert from 'node:assert/strict';
import { File } from 'node:buffer';
import { buildChatIndex } from '../frontend/src/chat/index.ts';
import { answerQuestion } from '../frontend/src/chat/answers.ts';
import { exportQuestionsForReplay, exportTranscript, reportFingerprint } from '../frontend/src/chat/transcript.ts';
import { ChatRestoreError, restoreChatFile, restoreChatTranscript } from '../frontend/src/chat/restore.ts';
import { report } from './chat-fixtures.mjs';

function makeExport(source = report(), questions = [
  'Which registration deadline changed?',
  'What happened to the examination fee?',
]) {
  const index = buildChatIndex(source);
  const history = questions.map((question, offset) => ({
    id: offset + 1,
    question,
    answer: answerQuestion(index, question),
  }));
  return exportTranscript(source, history);
}

const source = report();
const exported = makeExport();

function mutate(edit) {
  const value = JSON.parse(exported);
  edit(value);
  return JSON.stringify(value);
}

function reject(raw, match) {
  assert.throws(() => restoreChatTranscript(source, raw), error =>
    error instanceof ChatRestoreError && match.test(error.message));
}

test('restore reads only questions and deterministically reproduces report-grounded answers', () => {
  const recovered = restoreChatTranscript(source, exported);
  assert.deepEqual(recovered.history.map(exchange => exchange.question), [
    'Which registration deadline changed?',
    'What happened to the examination fee?',
  ]);
  assert.deepEqual(recovered.history[0].answer.findingIds, ['f1']);
  assert.deepEqual(recovered.history[1].answer.findingIds, ['f2']);
  assert.equal(recovered.restoredExchangeCount, 2);
  assert.equal(recovered.originalExchangeCount, 2);
  assert.match(recovered.warnings.join(' '), /regenerated from the current comparison/);
  assert.deepEqual(recovered.history.map(item => item.id), [1, 2]);
});

test('imported answer content cannot fabricate citations or assert that an issuer verified them', () => {
  const malicious = mutate(value => {
    value.exchanges[0].answer = {
      heading: 'CONFIRMED BY THE MINISTRY',
      paragraphs: ['<script>alert(1)</script>'],
      citations: [{ filename: 'fiction.pdf', text: 'Pay into this account', page: 400 }],
      findingIds: ['f9999'],
    };
  });
  const restored = restoreChatTranscript(source, malicious);
  assert.ok(!JSON.stringify(restored.history).includes('CONFIRMED BY THE MINISTRY'));
  assert.ok(!JSON.stringify(restored.history).includes('<script>'));
  assert.ok(!JSON.stringify(restored.history).includes('fiction.pdf'));
  assert.deepEqual(restored.history[0].answer.findingIds, ['f1']);
  assert.ok(restored.history[0].answer.citations.every(item => item.page <= 2));
});

test('restoration rejects changed original SHA-256 fingerprint', () => {
  reject(mutate(value => { value.documents[0].sha256 = 'c'.repeat(64); }), /different PDFs/);
});

test('restoration rejects changed revised SHA-256 fingerprint', () => {
  reject(mutate(value => { value.documents[1].sha256 = 'd'.repeat(64); }), /different PDFs/);
});

test('restoration rejects changed filename even if source SHA matches', () => {
  reject(mutate(value => { value.documents[0].filename = 'unrelated.pdf'; }), /different PDFs/);
});

test('restoration rejects mismatched exported report fingerprint', () => {
  reject(mutate(value => { value.report_fingerprint = 'fake'; }), /fingerprints do not match/);
});

test('restoration rejects swapped source roles', () => {
  reject(mutate(value => { value.documents.reverse(); }), /different PDFs/);
});

test('restoration accepts a matching legacy export lacking optional report fingerprint', () => {
  const result = restoreChatTranscript(source, mutate(value => {
    delete value.report_fingerprint;
  }));
  assert.equal(result.restoredExchangeCount, 2);
});

test('restoration rejects an unknown schema version', () => {
  reject(mutate(value => { value.schema_version = 2; }), /not a supported/);
});

test('restoration rejects an unrelated JSON export source', () => {
  reject(mutate(value => { value.source = 'other-product'; }), /not a supported/);
});

test('restoration rejects duplicate top-level and nested source fields', () => {
  reject(exported.replace('"schema_version": 1,',
    '"schema_version": 1, "schema_version": 1,'), /ambiguous fields/);
  const sourceHash = `"sha256": "${'a'.repeat(64)}"`;
  reject(exported.replace(sourceHash, `${sourceHash}, ${sourceHash}`), /ambiguous fields/);
});

test('restoration rejects deeply nested untrusted answer metadata', () => {
  let nested = {};
  for (let i = 0; i < 40; i += 1) nested = { extra: nested };
  reject(mutate(value => { value.exchanges[0].answer = nested; }), /not valid JSON/);
});

test('restoration rejects truncated JSON', () => {
  reject(exported.slice(0, exported.length - 20), /not valid JSON/);
});

test('restoration rejects arrays, null, and primitive JSON payloads', () => {
  for (const raw of ['[]', '{}', 'null', '4', 'true', '"hello"']) {
    reject(raw, /not a supported/);
  }
});

test('restoration rejects empty or oversized input before parsing', () => {
  reject('', /nonempty/);
  reject(' '.repeat(256 * 1024 + 1), /at most 256 KiB/);
});

test('restoration rejects missing or more than the maximum questions', () => {
  reject(mutate(value => { value.exchanges = []; }), /1 to 20 questions/);
  reject(mutate(value => {
    value.exchanges = Array.from({ length: 21 }, (_, index) => ({ question: `Question ${index}` }));
  }), /1 to 20 questions/);
});

test('restoration rejects non-string and empty questions', () => {
  for (const invalid of [null, 42, false, {}, '', '\t  ']) {
    reject(mutate(value => { value.exchanges[0].question = invalid; }), /missing or oversized question/);
  }
});

test('restoration rejects overly long individual questions rather than truncating', () => {
  reject(mutate(value => { value.exchanges[0].question = 'x'.repeat(501); }), /missing or oversized question/);
});

test('restoration does not execute or interpret HTML within user questions', () => {
  const result = restoreChatTranscript(source, mutate(value => {
    value.exchanges[0].question = '<script>alert("unsafe")</script>';
  }));
  assert.equal(result.history[0].question, '<script>alert("unsafe")</script>');
  assert.equal(result.history[0].answer.kind, 'no_evidence');
});

test('the transcript is source-bound even when two reports have the same finding IDs', () => {
  const changed = report();
  changed.documents[1].sha256 = '9'.repeat(64);
  assert.throws(() => restoreChatTranscript(changed, exported), ChatRestoreError);
});

test('restoration uses current report source text rather than stale exported answers', () => {
  const changed = report();
  changed.findings[0].revised.text = 'Registration application deadline: 30 June 2026.';
  const result = restoreChatTranscript(changed, exported);
  assert.ok(result.history[0].answer.citations.some(item => item.text.includes('30 June 2026')));
});

test('report fingerprint encodes role and SHA of both sources', () => {
  assert.equal(reportFingerprint(source), `original:${'a'.repeat(64)}|revised:${'b'.repeat(64)}`);
});

test('file restoration rejects non-JSON filenames before reading bytes', async () => {
  const file = new File([exported], 'export.txt', { type: 'text/plain' });
  await assert.rejects(restoreChatFile(source, file), /Select a NoticeBridge JSON/);
});

test('file restoration rejects a PDF masquerading as an upload', async () => {
  const file = new File(['%PDF-1.7'], 'export.pdf', { type: 'application/pdf' });
  await assert.rejects(restoreChatFile(source, file), /Select a NoticeBridge JSON/);
});

test('file restoration rejects files exceeding 256 KiB', async () => {
  const file = new File(['x'.repeat(256 * 1024 + 1)], 'export.json');
  await assert.rejects(restoreChatFile(source, file), /at most 256 KiB/);
});

test('valid JSON file restoration returns exactly the report-backed exchange set', async () => {
  const file = new File([exported], 'export.json', { type: 'application/json' });
  const restored = await restoreChatFile(source, file);
  assert.deepEqual(restored.history.map(exchange => exchange.answer.kind), ['findings', 'findings']);
});

test('import can process maximum bounded history without extra entries', () => {
  const many = makeExport(source, Array.from({ length: 20 }, (_, index) =>
    index % 2 ? 'How much is the examination fee?' : 'Which registration deadline changed?'));
  const restored = restoreChatTranscript(source, many);
  assert.equal(restored.history.length, 20);
  assert.equal(restored.history[19].id, 20);
});

test('questions export carries only bounded chat questions and report identity, not answer evidence', () => {
  const history = restoreChatTranscript(source, exported).history;
  const replay = JSON.parse(exportQuestionsForReplay(source, history));
  assert.deepEqual(replay.documents, JSON.parse(exported).documents);
  assert.equal(replay.report_fingerprint, reportFingerprint(source));
  assert.deepEqual(replay.exchanges, history.map(({ question }) => ({ question })));
  assert.ok(JSON.parse(exported).exchanges.every(row => row.answer));
  assert.ok(!JSON.stringify(replay).includes('"citations"'));
});

test('questions-only export replays through the same report-bound JSON file importer', async () => {
  const expected = restoreChatTranscript(source, exported);
  const text = exportQuestionsForReplay(source, expected.history);
  const file = new File([text], 'noticebridge-chat-questions.json', { type: 'application/json' });
  const actual = await restoreChatFile(source, file);
  assert.deepEqual(actual.history, expected.history);
  assert.equal(actual.restoredExchangeCount, 2);
});

test('questions-only export still refuses a report with different document identity', () => {
  const history = restoreChatTranscript(source, exported).history;
  const altered = structuredClone(source);
  altered.documents[0].filename = 'different-fictional-report.pdf';
  assert.throws(
    () => restoreChatTranscript(altered, exportQuestionsForReplay(source, history)),
    ChatRestoreError,
  );
});
