import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';
import { feeCases, feePdf } from '../e2e/fee-source-fixtures.mjs';
import showcase from '../src/showcase/generated.ts';
import { buildBrowserSourceIndex } from '../src/chat/pdfText.ts';
import { answerFromFullText, buildFullTextIndex } from '../src/chat/sourceAnswers.ts';

const roles = ['original', 'revised'];
const standardFontDataUrl = decodeURIComponent(new URL('../node_modules/pdfjs-dist/standard_fonts/', import.meta.url).pathname).replace(/^\/(?=[A-Za-z]:)/u, '');
async function openPdf(data) {
  const task = getDocument({ data, isEvalSupported: false, enableXfa: false, disableAutoFetch: true,
    disableStream: true, standardFontDataUrl });
  const pdf = await task.promise;
  return { numPages: pdf.numPages, getPage: page => pdf.getPage(page), destroy: () => task.destroy() };
}

for (const fixture of feeCases) {
  test(`PDF.js extracted fee evidence: ${fixture.id}`, async () => {
    const generated = roles.map(role => ({ role, name: `${fixture.id}-${role}.pdf`, bytes: feePdf(fixture, role) }));
    const files = generated.map(({ role, name, bytes }) => ({
      role, file: new File([bytes], name, { type: 'application/pdf' }),
    }));
    const report = {
      ...showcase.report,
      documents: showcase.report.documents.map((doc, i) => ({
        ...doc, filename: generated[i].name, sha256: createHash('sha256').update(generated[i].bytes).digest('hex'),
      })),
    };
    const source = await buildBrowserSourceIndex(files, report, openPdf);
    assert.deepEqual(source.documents.map(doc => [doc.role, doc.pagesWithText]), [['original', 1], ['revised', 1]]);
    for (const role of roles) {
      for (const text of fixture[role]) {
        assert.ok(source.passages.some(passage => passage.role === role && passage.text === text),
          `PDF.js did not actually extract ${JSON.stringify(text)} from ${role}`);
      }
    }
    const answer = answerFromFullText(buildFullTextIndex(source), fixture.question);
    for (const role of roles) {
      const citations = answer.citations.filter(citation => citation.role === role);
      assert.deepEqual(citations.map(citation => citation.text), fixture.matches[role]);
      assert.ok(citations.every(citation => citation.page === 1 && citation.filename === `${fixture.id}-${role}.pdf`));
    }
    const matched = roles.filter(role => fixture.matches[role].length > 0).length;
    assert.equal(answer.status, ['not_found', 'incomplete', 'sources_found'][matched]);
    if (matched === 2) {
      assert.match(answer.sentences.join(' '), /do not establish which amount applies/);
      assert.doesNotMatch(answer.sentences.join(' '), /(?:INR|Rs\.) \d/u);
    }
  });
}
