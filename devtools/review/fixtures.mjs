import { webcrypto } from 'node:crypto';
import { File } from 'node:buffer';

export const subtle = globalThis.crypto?.subtle ?? webcrypto.subtle;
export const encode = value => new TextEncoder().encode(value);
export const digest = async value => {
  const bytes = typeof value === 'string' ? encode(value) : value;
  return [...new Uint8Array(await subtle.digest('SHA-256', bytes))]
    .map(b => b.toString(16).padStart(2, '0')).join('');
};
export const clone = value => JSON.parse(JSON.stringify(value));

export function fileFromBytes(bytes, filename = 'test.json') {
  return new File([bytes], filename, { type: filename.endsWith('.pdf')
    ? 'application/pdf' : 'application/json' });
}

export async function source(role, text, page = 1, extraction = 'native') {
  return {
    role,
    filename: `${role}.pdf`,
    page,
    quote: text,
    quote_sha256: await digest(text),
    bbox: [10, 20, 430, 37],
    extraction,
  };
}

export async function packet({ count = 4, single = false, ocr = false } = {}) {
  const cases = [];
  for (let i = 0; i < count; i += 1) {
    const original = await source('original', `Case ${i} registration deadline 2 June 2026`,
      i % 3 + 1, ocr && i === 0 ? 'ocr' : 'native');
    const updated = await source('revised', `Case ${i} registration deadline 9 June 2026`,
      i % 3 + 1);
    cases.push({
      case_id: `case-${(i + 1).toString(16).padStart(24, '0')}`,
      source_references: single && i === count - 1 ? [original] : [original, updated],
      review_instruction: 'Review both printed PDF pages independently.',
    });
  }
  return {
    schema_version: 1,
    kind: 'noticebridge-independent-review-packet',
    source_fingerprints: { original: 'a'.repeat(64), revised: 'b'.repeat(64) },
    authority_verified: false,
    batch_key: 'synthetic',
    scope: 'all_findings',
    cases,
    excluded_findings: 0,
    source_roles: {
      original: { filename: 'original.pdf', page_count: 3 },
      revised: { filename: 'revised.pdf', page_count: 3 },
    },
    human_review_only: true,
    limitations: ['Synthetic sources require manual review.', 'No issuer authentication.'],
  };
}

export function decision(caseId, relation = 'unanswered',
  changeKind = 'unknown', inspection = 'not_checked', note = '') {
  return {
    case_id: caseId, relation, change_kind: changeKind,
    inspection, note,
  };
}
