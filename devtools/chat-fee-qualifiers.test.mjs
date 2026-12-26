import test from 'node:test';
import assert from 'node:assert/strict';
import { feeQualifierCases } from '../frontend/e2e/fee-source-fixtures.mjs';
import { answerFromFullText, buildFullTextIndex } from '../frontend/src/chat/sourceAnswers.ts';

for (const fixture of feeQualifierCases) {
  test('fee qualifier boundary: ' + fixture.id, () => {
    const roles = ['original', 'revised'];
    const source = { limited: false, warnings: [], documents: [],
      passages: roles.flatMap(role => fixture[role].map((text, ordinal) => ({
        role, filename: role + '.pdf', page: 1, text, ordinal, textLayerOnly: true,
      }))),
    };
    const result = answerFromFullText(buildFullTextIndex(source), fixture.question);
    const matched = roles.filter(role => fixture.matches[role].length > 0).length;
    assert.equal(result.status, ['not_found', 'incomplete', 'sources_found'][matched]);
    for (const role of roles) {
      const citations = result.citations.filter(citation => citation.role === role);
      assert.deepEqual(citations.map(citation => citation.text), fixture.matches[role]);
      assert.ok(citations.every(citation => citation.page === 1 && citation.filename === role + '.pdf'));
    }
  });
}
