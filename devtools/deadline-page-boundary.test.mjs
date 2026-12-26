import test from 'node:test';
import assert from 'node:assert/strict';
import { answerFromFullText, buildFullTextIndex } from '../frontend/src/chat/sourceAnswers.ts';

test('deadline context lookup never crosses a PDF page boundary', () => {
  const actual = answerFromFullText(buildFullTextIndex({
    documents: [], warnings: [], limited: false,
    passages: [
      { role: 'revised', filename: 'fictional-revised.pdf', page: 1, ordinal: 0,
        text: 'Application deadline: 17 February 2027.', textLayerOnly: true },
      { role: 'revised', filename: 'fictional-revised.pdf', page: 2, ordinal: 1,
        text: 'The revised deadline applies only if council approves.', textLayerOnly: true },
    ],
  }), 'What is the application deadline in the revised notice?');
  assert.equal(actual.status, 'incomplete');
  assert.match(actual.sentences.join(' '), /has not linked it to the printed date/);
  assert.equal(actual.citations.length, 1);
  assert.equal(actual.citations[0].page, 1);
  assert.equal(actual.citations[0].conditionContext, undefined);
});
