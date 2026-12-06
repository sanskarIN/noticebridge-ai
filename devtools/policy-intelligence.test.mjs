import test from 'node:test';
import assert from 'node:assert/strict';

import { answerQuestion } from '../frontend/src/chat/answers.ts';
import { buildChatIndex } from '../frontend/src/chat/index.ts';
import { parseIntent } from '../frontend/src/chat/intent.ts';
import { finding, report, valueChange } from './chat-fixtures.mjs';

test('examination-date questions map to the first-class category', () => {
  const intent = parseIntent('Which examination dates changed?');
  assert.equal(intent.category, 'exam_date');
  assert.equal(intent.valueRequested, 'date');
});

test('eligibility percentage and age questions request structured values', () => {
  const percentage = parseIntent('Did the minimum percentage change?');
  assert.equal(percentage.category, 'eligibility');
  assert.equal(percentage.valueRequested, 'percentage');

  const age = parseIntent('What changed in the age limit?');
  assert.equal(age.category, 'eligibility');
  assert.equal(age.valueRequested, 'age');
});

test('qualification and experience questions request structured eligibility values', () => {
  const qualification = parseIntent('Did the required qualification change?');
  assert.equal(qualification.category, 'eligibility');
  assert.equal(qualification.valueRequested, 'qualification');

  const experience = parseIntent('Did the work experience requirement change?');
  assert.equal(experience.category, 'eligibility');
  assert.equal(experience.valueRequested, 'experience');
});

test('qualification and experience answers expose source-linked values', () => {
  const source = report([
    finding({
      id: 'f1',
      category: 'eligibility',
      original: 'Required qualification: B.Tech',
      revised: 'Required qualification: M.Tech',
      fieldChanges: [valueChange('qualification', 'B.Tech', 'M.Tech')],
    }),
    finding({
      id: 'f2',
      category: 'eligibility',
      original: 'Minimum experience: 2 years',
      revised: 'Minimum experience: 3 years',
      fieldChanges: [valueChange('experience', '2 years', '3 years')],
    }),
  ]);
  const qualification = answerQuestion(
    buildChatIndex(source),
    'What changed in the qualification?',
  );
  assert.deepEqual(qualification.findingIds, ['f1']);
  assert.match(qualification.bullets[0], /educational qualification: original/);
  assert.equal(qualification.citations.length, 2);

  const experience = answerQuestion(
    buildChatIndex(source),
    'What changed in the work experience?',
  );
  assert.deepEqual(experience.findingIds, ['f2']);
  assert.match(experience.bullets[0], /experience requirement: original/);
  assert.equal(experience.citations.length, 2);
});

test('structured-value counts do not include sibling eligibility fields', () => {
  const source = report([
    finding({
      id: 'f1',
      category: 'eligibility',
      original: 'Required qualification: B.Tech',
      revised: 'Required qualification: M.Tech',
      fieldChanges: [valueChange('qualification', 'B.Tech', 'M.Tech')],
    }),
    finding({
      id: 'f2',
      category: 'eligibility',
      original: 'Minimum experience: 2 years',
      revised: 'Minimum experience: 3 years',
      fieldChanges: [valueChange('experience', '2 years', '3 years')],
    }),
  ]);
  const qualification = answerQuestion(
    buildChatIndex(source),
    'How many qualification changes are recorded?',
  );
  assert.match(qualification.paragraphs[0], /^1 finding\b/);

  const experience = answerQuestion(
    buildChatIndex(source),
    'How many experience changes are recorded?',
  );
  assert.match(experience.paragraphs[0], /^1 finding\b/);
});

test('instruction modality questions remain instruction-scoped', () => {
  const intent = parseIntent('Did the instruction become optional?');
  assert.equal(intent.category, 'instruction');
  assert.equal(intent.valueRequested, 'modality');
});

test('compulsory wording is recognized as an instruction modality question', () => {
  const intent = parseIntent('Did the certificate become compulsory?');
  assert.equal(intent.category, 'instruction');
  assert.equal(intent.valueRequested, 'modality');
});

test('eligibility answers label percentage values instead of generic amounts', () => {
  const source = report([
    finding({
      id: 'f1',
      category: 'eligibility',
      original: 'Eligibility: minimum percentage 60%.',
      revised: 'Eligibility: minimum percentage 65%.',
      fieldChanges: [valueChange('percentage', '60%', '65%')],
    }),
  ]);
  const answer = answerQuestion(
    buildChatIndex(source),
    'What changed about the minimum percentage?',
  );
  assert.deepEqual(answer.findingIds, ['f1']);
  assert.match(answer.bullets[0], /percentage: original/);
  assert.doesNotMatch(answer.bullets[0], /amount: original/);
  assert.equal(answer.citations.length, 2);
});

test('instruction answers expose modality syntax without authority claims', () => {
  const source = report([
    finding({
      id: 'f1',
      category: 'instruction',
      original: 'Candidates must upload the certificate.',
      revised: 'Candidates may upload the certificate.',
      fieldChanges: [valueChange('modality', 'must', 'may')],
    }),
  ]);
  const answer = answerQuestion(
    buildChatIndex(source),
    'Did the instruction become permitted?',
  );
  assert.deepEqual(answer.findingIds, ['f1']);
  assert.match(answer.bullets[0], /instruction modality: original/);
  assert.match(answer.limitation, /not a verified official notice/);
});


test('vacancy questions map to structured count intelligence', () => {
  const intent = parseIntent('Did the total vacancies change?');
  assert.equal(intent.category, 'vacancy');
  assert.equal(intent.valueRequested, 'count');
});

test('vacancy answers expose source-linked counts without authority claims', () => {
  const source = report([
    finding({
      id: 'f1',
      category: 'vacancy',
      original: 'Total vacancies: 120.',
      revised: 'Total vacancies: 150.',
      fieldChanges: [valueChange('count', '120', '150')],
    }),
  ]);
  const answer = answerQuestion(
    buildChatIndex(source),
    'Did the vacancy count change?',
  );
  assert.deepEqual(answer.findingIds, ['f1']);
  assert.match(answer.bullets[0], /vacancy count: original/);
  assert.equal(answer.citations.length, 2);
  assert.match(answer.limitation, /not a verified official notice/);
});


test('correction-window questions map to first-class temporal intelligence', () => {
  const intent = parseIntent('Did the correction window change?');
  assert.equal(intent.category, 'correction_window');
  assert.equal(intent.valueRequested, 'date');
});

test('correction-window answers stay source-linked and evidence-grounded', () => {
  const source = report([
    finding({
      id: 'f1',
      category: 'correction_window',
      original: 'Correction window closes: 28 May 2026.',
      revised: 'Correction window closes: 30 May 2026.',
      fieldChanges: [valueChange('date', '28 May 2026', '30 May 2026')],
    }),
  ]);
  const answer = answerQuestion(
    buildChatIndex(source),
    'Did the correction window change?',
  );
  assert.deepEqual(answer.findingIds, ['f1']);
  assert.match(answer.bullets[0], /date: original/);
  assert.equal(answer.citations.length, 2);
  assert.match(answer.limitation, /not a verified official notice/);
});
