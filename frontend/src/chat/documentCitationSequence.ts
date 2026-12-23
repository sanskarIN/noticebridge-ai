import type { DocumentChatAnswer, DocumentChatSource } from './documentChat.ts';

type Citations = DocumentChatAnswer['citations'];
export type CitationReview = Readonly<{ source: DocumentChatSource; citations: Citations; index: number }>;

/** Preserve the answer's order and exact anchors; do not search or reinterpret the document here. */
export function beginCitationReview(source: DocumentChatSource, citations: Citations, index: number): CitationReview | null {
  if (!Number.isInteger(index) || index < 0 || index >= citations.length ||
    citations.some(c => c.filename !== source.filename || !Number.isInteger(c.page) ||
      c.page < 1 || c.page > source.totalPages)) return null;
  return { source, citations: Object.freeze([...citations]), index };
}

/** Stop at either end. Identity, not a reusable filename, fences an open review. */
export function stepCitationReview(review: CitationReview, current: DocumentChatSource | null, direction: -1 | 1): CitationReview {
  const index = review.index + direction;
  if (review.source !== current || (direction !== -1 && direction !== 1) ||
    index < 0 || index >= review.citations.length) return review;
  return { ...review, index };
}
