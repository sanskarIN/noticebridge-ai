import test from 'node:test';
import assert from 'node:assert/strict';
import { answerQuestion } from '../frontend/src/chat/answers.ts';
import { buildChatIndex } from '../frontend/src/chat/index.ts';
import { evidence, finding, report, valueChange } from './chat-fixtures.mjs';

const old = 'Application deadline: 10 February 2027.';
const date1 = 'Application deadline: 17 February 2027.';
const date2 = 'Application deadline: 24 February 2027.';
const housing = 'Housing application deadline: 25 February 2027.';
const normal = finding({ id: 'f1', category: 'deadline', original: old, revised: date1,
  fieldChanges: [valueChange('date', '10 February 2027', '17 February 2027')] });
const unmatched = finding({ id: 'f2', category: 'deadline', status: 'missing_information', original: null, revised: date2 });
const conflict = finding({ id: 'f3', category: 'deadline', status: 'contradiction', original: null, revised: null,
  supporting: [evidence('revised', date1), evidence('revised', date2)] });
const housingOnly = finding({ id: 'f4', category: 'deadline', status: 'missing_information', original: null, revised: housing });
const index = buildChatIndex(report([normal, unmatched, conflict, housingOnly]));
const revised = 'What is the application deadline in the revised notice?';
const prose = answer => [...answer.paragraphs, ...answer.bullets].join(' ');

for (const [label, limits] of [['default', {}], ['tight paired budget', { maxFindings: 1, maxCitations: 2 }]]) {
  test('same-PDF conflict beats otherwise matching single dates: ' + label, () => {
    const answer = answerQuestion(index, revised, limits);
    assert.equal(answer.certainty, 'report_finding');
    assert.deepEqual(answer.findingIds, ['f3']);
    assert.deepEqual(answer.citations.map(c => [c.documentId, c.page, c.text]), [
      ['revised', 1, date1], ['revised', 1, date2],
    ]);
    assert.match(prose(answer), /conflicting dates.*no date was selected/i);
    assert.doesNotMatch(prose(answer), /17 February|24 February/);
  });
}

for (const question of [revised, 'Compare the application deadlines', 'Explain finding f3']) {
  test('a one-citation budget abstains rather than implying one date: ' + question, () => {
    const answer = answerQuestion(index, question, { maxCitations: 1 });
    assert.equal(answer.certainty, 'not_found');
    assert.deepEqual(answer.citations, []);
    assert.deepEqual(answer.findingIds, []);
    assert.match(prose(answer), /conflict.*no date was selected/i);
  });
}

test('explicit finding lookup displays both supporting dates together', () => {
  const answer = answerQuestion(index, 'Explain finding f3 in the revised notice');
  assert.deepEqual(answer.citations.map(c => c.text), [date1, date2]);
  assert.match(prose(answer), /conflicting dates/i);
});

test('a revised conflict cannot answer an original-only or a different named-topic query', () => {
  const original = answerQuestion(index, 'What is the application deadline in the original notice?');
  assert.deepEqual(original.citations.map(c => c.text), [old]);
  const different = answerQuestion(index, 'What is the housing application deadline in the revised notice?');
  assert.deepEqual(different.citations.map(c => c.text), [housing]);
  assert.doesNotMatch(prose(different), /conflicting dates/i);
});

test('a corrupted cross-page pair cannot be promoted into an atomic same-page answer', () => {
  const wrongPage = { ...conflict, supporting_evidence: [evidence('revised', date1), evidence('revised', date2, 2)] };
  const answer = answerQuestion(buildChatIndex(report([normal, wrongPage])), revised);
  assert.equal(answer.certainty, 'not_found');
  assert.deepEqual(answer.citations, []);
  assert.match(prose(answer), /no date was selected/i);
});

test('date conflict does not become printed closing-clock evidence', () => {
  const answer = answerQuestion(index, 'What is the application closing time in the revised notice?');
  assert.ok(!answer.findingIds.includes('f3'));
});

test('a truncated pair must not display two excerpts that omit the differing dates', () => {
  const prefix = 'Application deadline ' + 'source text '.repeat(78);
  const long = { ...conflict, supporting_evidence: [
    evidence('revised', prefix + '17 February 2027.'), evidence('revised', prefix + '24 February 2027.'),
  ] };
  const answer = answerQuestion(buildChatIndex(report([normal, long])), revised);
  assert.equal(answer.certainty, 'not_found');
  assert.deepEqual(answer.citations, []);
  assert.match(prose(answer), /no date was selected/i);
});
