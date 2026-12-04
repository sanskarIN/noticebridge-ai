import assert from 'node:assert/strict';
import test from 'node:test';
import { packet } from './fixtures.mjs';
import { validateReviewPacket } from '../../frontend/src/independent-review/validate.ts';
import {
  blankForm, createDraft, editDecision, exportableDraft, filteredCases,
  markVisited, progress, restoreDraft, reviewWarning, setAttestation,
} from '../../frontend/src/independent-review/forms.ts';

const HASH = 'f'.repeat(64);

async function initial(options = {}) {
  const p = validateReviewPacket(await packet(options));
  return { p, draft: createDraft(blankForm(p, HASH, 'Reviewer_001')) };
}

test('blank forms have no invented human decisions or attestation', async () => {
  const {p,draft} = await initial();
  assert.equal(draft.form.decisions.length, p.cases.length);
  assert.equal(draft.form.independence_attested, false);
  assert.equal(draft.form.authority_verified, false);
  assert.equal(draft.revision, 0);
  assert.ok(draft.form.decisions.every(row => row.relation === 'unanswered'));
});

test('editing a relationship does not mutate the previous snapshot', async () => {
  const {p,draft} = await initial();
  const original = draft.form.decisions[0];
  const edited = editDecision(draft, p, p.cases[0].case_id,
    {relation: 'material_change'});
  assert.equal(draft.form.decisions[0], original);
  assert.equal(draft.form.decisions[0].relation, 'unanswered');
  assert.equal(edited.form.decisions[0].relation, 'material_change');
  assert.equal(edited.form.decisions[0].inspection, 'both_pages_checked');
  assert.equal(edited.form.decisions[0].change_kind, 'unknown');
  assert.equal(edited.revision, 1);
});

test('a fully categorized material-change decision counts toward progress', async () => {
  const {p,draft} = await initial();
  let next = editDecision(draft, p, p.cases[0].case_id,
    {relation: 'material_change'});
  assert.equal(progress(next, p).answered, 0);
  next = editDecision(next, p, p.cases[0].case_id, {change_kind: 'deadline'});
  assert.equal(progress(next, p).answered, 1);
  assert.equal(progress(next, p).material, 1);
});

test('changing a confirmed change into uncertainty clears stale category', async () => {
  const {p,draft} = await initial();
  let next = editDecision(draft, p, p.cases[0].case_id,
    {relation: 'material_change', change_kind: 'deadline'});
  next = editDecision(next, p, p.cases[0].case_id,
    {relation: 'insufficient_context'});
  const row = next.form.decisions[0];
  assert.equal(row.change_kind, 'unknown');
  assert.equal(row.relation, 'insufficient_context');
  assert.equal(row.inspection, 'partially_checked');
});

test('changing uncertain into no-change marks both pages inspected', async () => {
  const {p,draft} = await initial();
  let next = editDecision(draft,p,p.cases[0].case_id,
    {relation: 'insufficient_context'});
  next = editDecision(next,p,p.cases[0].case_id, {relation: 'same_requirement'});
  assert.equal(next.form.decisions[0].inspection, 'both_pages_checked');
  assert.equal(next.form.decisions[0].change_kind, 'none');
});

test('switching to unanswered clears old inspection claims', async () => {
  const {p,draft} = await initial();
  let next = editDecision(draft,p,p.cases[0].case_id,
    {relation: 'same_requirement'});
  next = editDecision(next,p,p.cases[0].case_id,
    {relation: 'unanswered'});
  assert.equal(next.form.decisions[0].inspection, 'not_checked');
  assert.equal(next.form.decisions[0].change_kind, 'unknown');
});

test('single-sided evidence cannot be normalized to a false paired change', async () => {
  const {p,draft} = await initial({single:true});
  const id = p.cases.at(-1).case_id;
  const next = editDecision(draft, p, id,
    {relation:'material_change',change_kind:'deadline'});
  const row = next.form.decisions.at(-1);
  assert.equal(row.relation, 'insufficient_context');
  assert.equal(row.change_kind, 'unknown');
  assert.equal(row.inspection, 'partially_checked');
});

test('source page visits are tracked locally and deduplicated', async () => {
  const {p,draft} = await initial();
  const id = p.cases[0].case_id;
  const first = markVisited(draft,id,p);
  assert.equal(first.visited.size,1);
  assert.equal(markVisited(first,id,p),first);
  assert.equal(draft.visited.size,0);
  assert.equal(first.revision,1);
});

test('unknown case cannot be marked visited or edited', async () => {
  const {p,draft} = await initial();
  assert.throws(() => markVisited(draft,'case-'+ 'a'.repeat(24),p));
  assert.throws(() => editDecision(draft,p,'case-'+ 'a'.repeat(24),{note:'x'}));
});

test('changing attestation is immutable and idempotent', async () => {
  const {draft} = await initial();
  const next = setAttestation(draft,true);
  assert.equal(next.form.independence_attested,true);
  assert.equal(draft.form.independence_attested,false);
  assert.equal(setAttestation(next,true),next);
});

test('no submission can be complete with outstanding decisions', async () => {
  const {p,draft} = await initial();
  const next = setAttestation(draft,true);
  assert.equal(progress(next,p).readyToSubmit,false);
  assert.throws(() => exportableDraft(next,p,HASH,'complete'));
});

test('all source assessments can be exported after human attestation', async () => {
  const {p,draft} = await initial();
  let next = draft;
  for (const row of p.cases) {
    next = editDecision(next,p,row.case_id, {relation:'same_requirement'});
  }
  next = setAttestation(next,true);
  const done = progress(next,p);
  assert.equal(done.answered,p.cases.length);
  assert.equal(done.readyToSubmit,true);
  assert.equal(exportableDraft(next,p,HASH,'complete').decisions.length,p.cases.length);
});

test('unattested completed answers only produce a draft', async () => {
  const {p,draft} = await initial();
  let next = draft;
  for (const row of p.cases) next = editDecision(next,p,row.case_id,
    {relation:'same_requirement'});
  assert.equal(exportableDraft(next,p,HASH,'draft').decisions.length,4);
  assert.throws(() => exportableDraft(next,p,HASH,'complete'));
});

test('draft restoration fills omitted unanswered cases but not invented answers', async () => {
  const {p,draft} = await initial();
  const partial = {...draft.form, decisions: draft.form.decisions.slice(0,2)};
  const restored = restoreDraft(partial,p,HASH,'Reviewer_001');
  assert.equal(restored.form.decisions.length,4);
  assert.ok(restored.form.decisions.every(row => row.relation === 'unanswered'));
});

test('draft restoration is bound to the expected reviewer pseudonym', async () => {
  const {p,draft} = await initial();
  assert.throws(() => restoreDraft(draft.form,p,HASH,'Different_Reviewer'),
    /different reviewer/i);
});

test('draft restoration rejects another packet SHA even if case IDs remain stable', async () => {
  const {p,draft} = await initial();
  assert.throws(() => restoreDraft(draft.form,p,'a'.repeat(64),'Reviewer_001'),
    /packet/i);
});

test('progress counts visited and uncertain independently of whether response is answered', async () => {
  const {p,draft} = await initial();
  let next = editDecision(draft,p,p.cases[0].case_id,
    {relation:'insufficient_context'});
  const value = progress(next,p);
  assert.equal(value.visited,1);
  assert.equal(value.uncertain,1);
  assert.equal(value.answered,1);
  assert.equal(value.unanswered,3);
});

test('filters select only pending, answered and uncertain cases respectively', async () => {
  const {p,draft} = await initial();
  let next = editDecision(draft,p,p.cases[0].case_id,
    {relation:'same_requirement'});
  next = editDecision(next,p,p.cases[1].case_id,
    {relation:'unreadable_source'});
  assert.equal(filteredCases(p,next,'all','').length,4);
  assert.equal(filteredCases(p,next,'answered','').length,2);
  assert.equal(filteredCases(p,next,'unanswered','').length,2);
  assert.equal(filteredCases(p,next,'uncertain','').length,1);
});

test('search filters locally by quoted text and case id', async () => {
  const {p,draft} = await initial();
  assert.equal(filteredCases(p,draft,'all','Case 2 registration').length,1);
  assert.equal(filteredCases(p,draft,'all',p.cases[3].case_id).length,1);
  assert.equal(filteredCases(p,draft,'all','no such source').length,0);
});

test('review warnings flag OCR transcriptions and one-sided evidence', async () => {
  const {p,draft} = await initial({single:true,ocr:true});
  const firstWarnings = reviewWarning(draft.form.decisions[0],p.cases[0]);
  assert.ok(firstWarnings.some(s => s.includes('OCR')));
  const lastWarnings = reviewWarning(draft.form.decisions.at(-1),p.cases.at(-1));
  assert.ok(lastWarnings.some(s => s.includes('Only one PDF role')));
});

for (const relation of ['same_requirement','unrelated_passages','insufficient_context',
  'unreadable_source','material_change']) {
  test(`normalize ${relation} keeps valid review category/inspection combinations`, async () => {
    const {p,draft} = await initial();
    let next = editDecision(draft,p,p.cases[0].case_id,{relation});
    if (relation==='material_change') next=editDecision(next,p,p.cases[0].case_id,
      {change_kind:'fee'});
    assert.equal(next.form.decisions[0].relation,relation);
    assert.ok(progress(next,p).answered>=1);
  });
}
