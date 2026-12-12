/** Local-only, quote-free-by-default reviewer form export helpers. */
import type { PacketSession, ReviewPacket, ReviewSubmission } from './types.ts';
import { MAX_FORM_FILE_BYTES } from './types.ts';
import { loadJsonFile } from './json.ts';
import { validateReviewSubmission } from './validate.ts';

export class ReviewExportError extends Error {
  constructor(message: string) { super(message); this.name = 'ReviewExportError'; }
}

export type ExportedReview = {
  filename: string;
  contents: string;
  mediaType: 'application/json';
  complete: boolean;
  caseCount: number;
};

export function serializeReview(form: ReviewSubmission, packet: ReviewPacket,
  packetSha256: string, options: { complete: boolean }): ExportedReview;
export function serializeReview(form: ReviewSubmission, packet: ReviewPacket,
  packetSha256: string, options: { complete: boolean }): ExportedReview {
  const checked = validateReviewSubmission(form, packet, packetSha256, options.complete);
  const basename = checked.reviewer_pseudonym.replace(/[^A-Za-z0-9_.-]/gu, '_');
  const name = `noticebridge-review-${basename}-${options.complete ? 'submitted' : 'draft'}.json`;
  const contents = `${JSON.stringify(checked, null, 2)}\n`;
  if (new TextEncoder().encode(contents).length > MAX_FORM_FILE_BYTES) {
    throw new ReviewExportError('Review form exceeds the private export size limit');
  }
  return {
    filename: name,
    contents,
    mediaType: 'application/json',
    complete: options.complete,
    caseCount: checked.decisions.length,
  };
}

export async function loadReviewDraft(file: File, session: PacketSession,
  expectedReviewer: string): Promise<ReviewSubmission> {
  const { value } = await loadJsonFile(file, MAX_FORM_FILE_BYTES);
  const result = validateReviewSubmission(value, session.packet, session.packetSha256, false);
  if (result.reviewer_pseudonym !== expectedReviewer) {
    throw new ReviewExportError('Imported form belongs to another reviewer pseudonym');
  }
  return result;
}

export function reviewPublicSummary(form: ReviewSubmission): {
  caseCount: number;
  answeredCount: number;
  incomplete: boolean;
  authorityVerified: false;
  sourceContentIncluded: false;
} {
  const answered = form.decisions.filter(item => item.relation !== 'unanswered' &&
    !(item.relation === 'material_change' && item.change_kind === 'unknown')).length;
  return {
    caseCount: form.decisions.length,
    answeredCount: answered,
    incomplete: answered !== form.decisions.length || !form.independence_attested,
    authorityVerified: false,
    sourceContentIncluded: false,
  };
}
