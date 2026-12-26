import test from 'node:test';
import assert from 'node:assert/strict';
import { answerQuestion } from '../frontend/src/chat/answers.ts';
import { buildChatIndex } from '../frontend/src/chat/index.ts';
import { evidence, finding, report, valueChange } from './chat-fixtures.mjs';

const old = 'Application deadline: 10 February 2027 at 17:00 IST.';
const revised = 'Application deadline: 17 February 2027 at 18:00 IST.';
const competing = 'Application deadline: 24 February 2027 at 18:00 IST.';
const matched = finding({ id: 'f1', category: 'deadline', original: old, revised,
  fieldChanges: [valueChange('date', '10 February 2027', '17 February 2027'), valueChange('time', '17:00', '18:00')] });
const conflict = finding({ id: 'f3', category: 'deadline', status: 'contradiction', original: null, revised: null,
  supporting: [evidence('revised', revised), evidence('revised', competing)] });
const index = buildChatIndex(report([matched, conflict]));
const prose = answer => [...answer.paragraphs, ...answer.bullets].join(' ');

for (const query of [
  'What is the application closing time in the revised notice?',
  'What is the revised closing time in finding f1?',
  'What is the closing time in finding f3?',
  'Compare the application closing time',
]) {
  test('clock is withheld when its source pair conflicts: ' + query, () => {
    const answer = answerQuestion(index, query);
    assert.equal(answer.certainty, 'not_found');
    assert.deepEqual(answer.citations, []);
    assert.match(prose(answer), /conflicting dates.*no closing time or date was selected/i);
    assert.doesNotMatch(prose(answer), /17:00|18:00|February/);
  });
}

test('date lookup keeps atomic original citations without turning source clocks into values in prose', () => {
  const question = 'What is the application deadline in the revised notice?';
  const pair = answerQuestion(index, question, { maxFindings: 1, maxCitations: 2 });
  assert.deepEqual(pair.findingIds, ['f3']);
  assert.deepEqual(pair.citations.map(c => c.text), [revised, competing]);
  assert.doesNotMatch(prose(pair), /17:00|18:00/);
  assert.match(prose(pair), /no date was selected/i);
  assert.deepEqual(answerQuestion(index, question, { maxCitations: 1 }).citations, []);
});

test('a revised conflict cannot block an original-only clock or a different named topic', () => {
  const original = answerQuestion(index, 'What is the original application closing time?');
  assert.deepEqual(original.citations.map(c => [c.documentId, c.text]), [['original', old]]);
  const housing = finding({ id: 'f4', category: 'deadline',
    original: 'Housing application deadline: 10 February 2027 at 15:00 IST.',
    revised: 'Housing application deadline: 11 February 2027 at 16:00 IST.',
    fieldChanges: [valueChange('time', '15:00', '16:00')] });
  const local = buildChatIndex(report([matched, conflict, housing]));
  const other = answerQuestion(local, 'What is the revised housing application closing time?');
  assert.deepEqual(other.findingIds, ['f4']);
  assert.deepEqual(answerQuestion(local, 'What is the revised closing time in finding f4?').findingIds, ['f4']);
});

test('without a conflict the requested two-role clock comparison remains atomic', () => {
  const ordinary = buildChatIndex(report([matched]));
  const paired = answerQuestion(ordinary, 'Compare the application closing time', { maxCitations: 2 });
  assert.deepEqual(paired.citations.map(c => c.documentId), ['original', 'revised']);
  assert.deepEqual(answerQuestion(ordinary, 'Compare the application closing time', { maxCitations: 1 }).citations, []);
});
