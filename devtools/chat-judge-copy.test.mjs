import assert from 'node:assert/strict';
import { test } from 'node:test';
import generated from '../frontend/src/showcase/generated.ts';
import { answerQuestion, buildChatIndex } from '../frontend/src/chat/index_public.ts';

const index = buildChatIndex(generated.report);

test('a detail outside the comparison does not promise that the PDFs lack it', () => {
  const answer = answerQuestion(index, 'photograph');
  assert.equal(answer.kind, 'no_evidence');
  assert.equal(answer.heading, 'This comparison does not answer that');
  assert.match(answer.paragraphs.join(' '), /does not mean the PDFs omit the information/);
  assert.deepEqual(answer.citations, []);
});

test('fee answer leads with original and updated values and preserves source roles', () => {
  const answer = answerQuestion(index, 'What changed about fees?');
  assert.match(answer.bullets[0], /^amount: “Rs\. 500” → “Rs\. 350”/);
  assert.deepEqual(answer.citations.map(c => [c.documentId, c.page]), [['original', 1], ['revised', 1]]);
});

test('raw ambiguous deadline values remain explicitly uncertain', () => {
  const answer = answerQuestion(index, 'Which deadlines changed?');
  assert.ok(answer.bullets.some(b => /01\/02\/2027.*02\/01\/2027.*uncertain/.test(b)));
  assert.ok(answer.citations.length > 0);
});
