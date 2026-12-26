import assert from 'node:assert/strict';
import test from 'node:test';
import { answerQuestion } from '../frontend/src/chat/answers.ts';
import { buildChatIndex } from '../frontend/src/chat/index.ts';
import { evidence, finding, report, valueChange } from './chat-fixtures.mjs';

const dates = { original: '10 February 2027', revised: '17 February 2027' };
const condition = 'The revised deadline applies only if the council approves.';
const qualified = finding({
  id: 'f1', category: 'deadline',
  original: 'Application deadline: ' + dates.original + '.',
  revised: 'Application deadline: ' + dates.revised + '.',
  fieldChanges: [valueChange('date', dates.original, dates.revised)],
  supporting: [evidence('revised', condition, 1, { bbox: [24, 55, 412, 76] })],
});
const index = buildChatIndex(report([qualified]));
const displayed = answer => [...answer.paragraphs, ...answer.bullets].join(' ');

for (const role of ['original', 'revised']) {
  test('report Q&A only states cited ' + role + ' facts for ordinary and exact-ID lookups', () => {
    const opposite = role === 'original' ? 'revised' : 'original';
    for (const query of [
      'What is the application deadline in the ' + role + ' notice?',
      'Explain finding f1 in the ' + role + ' notice',
    ]) {
      const result = answerQuestion(index, query);
      assert.equal(result.certainty, 'report_finding', query);
      assert.deepEqual([...new Set(result.citations.map(c => c.documentId))], [role], query);
      assert.ok(displayed(result).includes(dates[role]), query);
      assert.ok(!displayed(result).includes(dates[opposite]), query);
      assert.equal(result.citations.some(c => c.text === condition), role === 'revised', query);
    }
  });
}

test('explicit comparison still displays both printed dates and revised conditional citation', () => {
  const actual = answerQuestion(index, 'Compare the application deadline');
  assert.ok(displayed(actual).includes(dates.original));
  assert.ok(displayed(actual).includes(dates.revised));
  assert.deepEqual([...new Set(actual.citations.map(c => c.documentId))].sort(), ['original', 'revised']);
  assert.ok(actual.citations.some(c => c.text === condition && c.documentId === 'revised'));
});

test('a missing requested role returns no opposite-side prose in a finding-by-ID answer', () => {
  const oneSide = buildChatIndex(report([finding({
    id: 'f2', category: 'deadline', status: 'missing_information',
    original: 'Application deadline: 10 February 2027.', revised: null,
  })]));
  const result = answerQuestion(oneSide, 'Explain finding f2 in the revised notice');
  assert.equal(result.certainty, 'not_found');
  assert.deepEqual(result.citations, []);
  assert.deepEqual(result.bullets, []);
  assert.ok(!displayed(result).includes(dates.original));
});

test('a one-citation budget cannot render uncited role-specific findings', () => {
  const additional = finding({
    id: 'f2', category: 'deadline', original: 'Application deadline: 1 October 2027.',
    revised: 'Application deadline: 8 October 2027.',
    fieldChanges: [valueChange('date', '1 October 2027', '8 October 2027')],
  });
  const result = answerQuestion(buildChatIndex(report([qualified, additional])),
    'What is the application deadline in the revised notice?', { maxFindings: 2, maxCitations: 1 });
  assert.equal(result.inspectedFindings, 2);
  assert.equal(result.citations.length, 1);
  assert.deepEqual(result.findingIds, [result.citations[0].findingId]);
  assert.equal(result.bullets.length, 1);
  assert.match(displayed(result), /not every matching finding/i);
});
