import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { answerQuestion, exportableAnswer } from '../frontend/src/chat/answers.ts';
import { buildChatIndex } from '../frontend/src/chat/index.ts';
import bundle from '../frontend/src/showcase/generated.ts';

test('fictional fee evidence points to the exact embedded source bytes', () => {
  for (const source of bundle.sources) {
    const document = bundle.report.documents.find(({ id }) => id === source.role);
    assert.ok(document, source.role);
    assert.equal(document.filename, source.name);
    assert.equal(document.page_count, 1);
    assert.equal(createHash('sha256').update(Buffer.from(source.base64, 'base64')).digest('hex'), document.sha256);
  }

  const answer = answerQuestion(buildChatIndex(bundle.report), 'What changed about fees?');
  assert.deepEqual(answer.findingIds, ['f2']);
  assert.deepEqual(answer.citations.map(({ documentId, filename, page, text }) =>
    [documentId, filename, page, text]), [
    ['original', 'original-fictional-notice.pdf', 1, 'Application fee: Rs. 500'],
    ['revised', 'revised-fictional-notice.pdf', 1, 'Application fee: Rs. 350'],
  ]);
});

test('an unsupported topic after a cited fee answer does not inherit its citations', () => {
  const index = buildChatIndex(bundle.report);
  const question = 'What changed about fees?';
  const answer = answerQuestion(index, question);
  assert.equal(answer.citations.length, 2);
  const before = structuredClone(exportableAnswer(answer));

  const next = answerQuestion(index, 'What is the applicant helpline phone number?', {
    previous: { id: 1, question, answer },
  });
  assert.equal(next.kind, 'no_evidence');
  assert.equal(next.certainty, 'not_found');
  assert.deepEqual(next.findingIds, []);
  assert.deepEqual(next.citations, []);
  assert.match(next.limitation, /abstention, not a negative conclusion/);
  assert.deepEqual(exportableAnswer(answer), before);
});
