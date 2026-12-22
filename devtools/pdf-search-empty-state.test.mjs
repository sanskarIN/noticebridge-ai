import { test } from 'node:test';
import assert from 'node:assert/strict';
import { pdfSearchPresentation } from '../frontend/src/chat/pdfSearchPresentation.ts';

test('completed extraction with zero passages reports that text search is unavailable', () => {
  assert.deepEqual(pdfSearchPresentation(0, false), {
    action: 'PDF text search unavailable',
    status: 'No searchable PDF text was found in the pages checked.',
    canSearch: false, blocked: true, empty: true,
  });
});

test('any available text remains searchable, including a partially covered pair', () => {
  for (const count of [1, 2, 100]) {
    assert.deepEqual(pdfSearchPresentation(count, false), {
      action: 'Go to PDF text search', status: 'Ready to search the printed text.',
      canSearch: true, blocked: false, empty: false,
    });
  }
});

test('initial or failed indexing can be retried; pending indexing stays unavailable', () => {
  assert.deepEqual(pdfSearchPresentation(undefined, false), {
    action: 'Prepare both PDFs for search', status: '',
    canSearch: false, blocked: false, empty: false,
  });
  assert.deepEqual(pdfSearchPresentation(undefined, true), {
    action: 'Prepare both PDFs for search', status: 'Reading both PDFs locally\u2026',
    canSearch: false, blocked: true, empty: false,
  });
});
