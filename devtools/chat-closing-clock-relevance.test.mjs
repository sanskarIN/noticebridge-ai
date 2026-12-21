import test from 'node:test';
import assert from 'node:assert/strict';
import { answerQuestion } from '../frontend/src/chat/answers.ts';
import { buildChatIndex } from '../frontend/src/chat/index.ts';
import { evidence, finding, report, valueChange } from './chat-fixtures.mjs';

const ask = (q, match, opts) => answerQuestion(buildChatIndex(match ? report([match]) : report()), q, opts);
const clock = (overrides = {}) => finding({
  id: 'f1', category: 'deadline', original: 'Registration closes at 17:00 IST.',
  revised: 'Registration closes at 6 p.m. IST.',
  fieldChanges: [valueChange('time', '17:00', '18:00')], ...overrides,
});
const roles = result => result.citations.map(c => c.documentId);

test('an explicit clock request cannot return a date-only finding, including by ID', () => {
  for (const q of ['What is the closing time?', 'What is the closing time in finding f1?']) {
    assert.equal(ask(q).kind, 'no_evidence');
  }
  assert.equal(ask('Compare the deadlines').kind, 'findings');
});

test('typed and printed clocks match canonical time, and explicit comparison needs both roles', () => {
  assert.deepEqual(roles(ask('Compare the closing time', clock())), ['original', 'revised']);
  assert.deepEqual(roles(ask('What is the revised closing time in finding f1?', clock())), ['revised']);
  const mixed = clock({ revised: 'Deadline: 20 June 2026.' });
  assert.equal(ask('Compare the closing time', mixed).kind, 'no_evidence');
  assert.equal(ask('What is the revised closing time?', mixed).kind, 'no_evidence');
  assert.deepEqual(roles(ask('What is the closing time?', mixed)), ['original']);
});

test('calendar date with a different event, competing clock values and unmatched metadata do not count', () => {
  for (const revised of ['Registration deadline: 20 June 2026. Help desk opens at 18:00.',
                        'Registration closes at 18:00 to 19:00.', 'Registration closes at 19:00.']) {
    assert.equal(ask('What is the revised closing time?', clock({ revised })).kind, 'no_evidence');
  }
  assert.equal(ask('What is the revised apprentice closing time?', clock({
    supporting: [evidence('revised', 'Apprentice applications are reviewed separately.', 2)],
  })).kind, 'no_evidence');
});

test('clock and same-role qualification are atomic; previous date conflict branch is not reused', () => {
  const qualified = clock({
    revised: 'Application deadline: 14 January 2027 at 6 p.m. IST.',
    supporting: [evidence('revised', 'The cutoff applies only if the board approves.', 2)],
  });
  const roleQuery = 'What is the revised closing time?';
  assert.deepEqual(roles(ask(roleQuery, qualified)), ['revised','revised']);
  assert.equal(ask(roleQuery, qualified, { maxCitations: 1 }).kind, 'no_evidence');
  assert.equal(ask(roleQuery, clock({ status: 'contradiction' })).kind, 'no_evidence');
  assert.equal(ask(roleQuery, clock({ status: 'possible_change' })).kind, 'no_evidence');
  assert.equal(ask(roleQuery, clock({
    fieldChanges: [valueChange('time', '17:00', '18:00', 'uncertain')],
  })).kind, 'no_evidence');
});

test('a returned clock warns the report can miss conditions elsewhere, but abstention does not suggest a time', () => {
  const timed = clock({
    original: 'Registration closes at 14:20 IST.',
    revised: 'Registration closes at 16:35 IST.',
    fieldChanges: [valueChange('time', '14:20', '16:35')],
  });
  const scope = /comparison findings, which may omit conditions printed elsewhere.*complete notice/iu;
  const answer = ask('What is the revised closing time?', timed);
  assert.equal(answer.kind, 'findings');
  assert.deepEqual(roles(answer), ['revised']);
  assert.deepEqual(answer.citations.map(citation => citation.text), ['Registration closes at 16:35 IST.']);
  assert.match(answer.paragraphs.join(' '), scope);
  assert.match(answer.bullets.join(' '), /no effective cutoff was selected/iu);

  for (const miss of [
    ask('What is the revised scholarship closing time?', timed),
    ask('Compare the closing time', timed, { maxCitations: 1 }),
  ]) {
    assert.equal(miss.kind, 'no_evidence');
    assert.deepEqual(miss.citations, []);
    assert.doesNotMatch(miss.paragraphs.join(' '), scope);
  }
});
