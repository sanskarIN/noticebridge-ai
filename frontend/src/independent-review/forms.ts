/** Reviewer-only draft state. No machine findings are ever imported. */
import type {
  ChangeKind, ExportMode, Filter, Inspection, Progress, Relation,
  ReviewCase, ReviewDecision, ReviewPacket, ReviewSubmission,
} from './types.ts';
import { MAX_REVIEW_CASES } from './types.ts';
import {
  normalizeDecision, noteText, reviewerPseudonym,
  validateDecision, validateReviewSubmission,
} from './validate.ts';

export type Draft = {
  form: ReviewSubmission;
  visited: ReadonlySet<string>;
  revision: number;
};

export class DraftError extends Error {
  constructor(message: string) { super(message); this.name = 'DraftError'; }
}

export function blankForm(packet: ReviewPacket, packetHash: string,
  reviewerName: string): ReviewSubmission {
  const reviewer_pseudonym = reviewerPseudonym(reviewerName);
  return {
    schema_version: 1,
    kind: 'noticebridge-review-submission',
    source_fingerprints: { ...packet.source_fingerprints },
    authority_verified: false,
    packet_sha256: packetHash,
    reviewer_pseudonym,
    method: 'independent_manual_pdf_inspection',
    independence_attested: false,
    decisions: packet.cases.map(({ case_id }) => ({
      case_id, relation: 'unanswered', change_kind: 'unknown',
      inspection: 'not_checked', note: '',
    })),
  };
}

export function createDraft(form: ReviewSubmission): Draft {
  return { form, visited: new Set(), revision: 0 };
}

export function markVisited(draft: Draft, id: string, packet: ReviewPacket): Draft {
  if (!packet.cases.some(item => item.case_id === id)) {
    throw new DraftError('Unknown source case');
  }
  if (draft.visited.has(id)) return draft;
  return { ...draft, visited: new Set([...draft.visited, id]), revision: draft.revision + 1 };
}

export function editDecision(draft: Draft, packet: ReviewPacket,
  caseId: string, changes: Partial<Pick<ReviewDecision,
    'relation' | 'change_kind' | 'inspection' | 'note'>>): Draft {
  const packetCase = packet.cases.find(item => item.case_id === caseId);
  if (!packetCase) throw new DraftError('Unknown source review case');
  const index = draft.form.decisions.findIndex(row => row.case_id === caseId);
  if (index < 0) throw new DraftError('Missing review case in draft');
  const previous = draft.form.decisions[index];
  const updated = { ...previous, ...changes };
  if (typeof changes.note === 'string') updated.note = noteText(changes.note);
  const normalized = normalizeDecision(updated, packetCase);
  // Intermediate edits can be incomplete (e.g. relation selected but category
  // not yet assigned); reject only state that misrepresents a completed review.
  if (normalized.relation === 'material_change' && normalized.change_kind === 'unknown') {
    if (normalized.inspection !== 'both_pages_checked') {
      throw new DraftError('Material change requires both source pages');
    }
  } else {
    validateDecision(normalized, packetCase);
  }
  const decisions = draft.form.decisions.map((row, position) =>
    position === index ? normalized : row);
  return {
    ...draft, form: { ...draft.form, decisions },
    visited: new Set([...draft.visited, caseId]), revision: draft.revision + 1,
  };
}

export function setAttestation(draft: Draft, checked: boolean): Draft {
  if (draft.form.independence_attested === checked) return draft;
  return {
    ...draft, form: { ...draft.form, independence_attested: checked },
    revision: draft.revision + 1,
  };
}

export function restoreDraft(raw: unknown, packet: ReviewPacket,
  packetHash: string, reviewerName: string): Draft {
  const form = validateReviewSubmission(raw, packet, packetHash, false);
  if (form.reviewer_pseudonym !== reviewerPseudonym(reviewerName)) {
    throw new DraftError('This draft belongs to a different reviewer pseudonym');
  }
  const recorded = new Map(form.decisions.map(item => [item.case_id, item]));
  const complete = packet.cases.map(item => recorded.get(item.case_id) ?? {
    case_id: item.case_id, relation: 'unanswered' as Relation,
    change_kind: 'unknown' as ChangeKind, inspection: 'not_checked' as Inspection,
    note: '',
  });
  return {
    form: { ...form, decisions: complete },
    visited: new Set(form.decisions.map(item => item.case_id)),
    revision: 0,
  };
}

export function exportableDraft(draft: Draft, packet: ReviewPacket,
  packetHash: string, mode: ExportMode): ReviewSubmission {
  const checked = validateReviewSubmission(draft.form, packet, packetHash, false);
  if (mode === 'complete') {
    return validateReviewSubmission(checked, packet, packetHash, true);
  }
  // A partial form is deliberately a draft; the reviewer must separately
  // attest before a downstream reconciliation can treat it as submitted.
  return checked;
}

export function progress(draft: Draft, packet: ReviewPacket): Progress {
  const decisions = new Map(draft.form.decisions.map(row => [row.case_id, row]));
  let answered = 0;
  let uncertain = 0;
  let material = 0;
  let nonchange = 0;
  let needsBothPages = 0;
  for (const row of packet.cases) {
    const decision = decisions.get(row.case_id);
    if (new Set(row.source_references.map(ref => ref.role)).size < 2) needsBothPages += 1;
    if (!decision || decision.relation === 'unanswered') continue;
    if (decision.relation === 'material_change' && decision.change_kind === 'unknown') continue;
    answered += 1;
    if (decision.relation === 'material_change') material += 1;
    else if (decision.relation === 'same_requirement' ||
      decision.relation === 'unrelated_passages') nonchange += 1;
    else uncertain += 1;
  }
  const count = packet.cases.length;
  return {
    cases: count, answered, unanswered: count - answered, uncertain,
    material, nonchange, visited: draft.visited.size, needsBothPages,
    readyToSubmit: count <= MAX_REVIEW_CASES && answered === count &&
      draft.form.independence_attested,
  };
}

export function filteredCases(packet: ReviewPacket, draft: Draft, filter: Filter,
  search: string): ReviewCase[] {
  const choices = new Map(draft.form.decisions.map(item => [item.case_id, item]));
  const query = search.normalize('NFKC').toLowerCase().trim().slice(0, 150);
  return packet.cases.filter(item => {
    const decision = choices.get(item.case_id);
    const relation = decision?.relation ?? 'unanswered';
    const incomplete = relation === 'unanswered' ||
      (relation === 'material_change' && decision?.change_kind === 'unknown');
    if (filter === 'unanswered' && !incomplete) return false;
    if (filter === 'uncertain' && !['insufficient_context', 'unreadable_source'].includes(relation)) {
      return false;
    }
    if (filter === 'answered' && incomplete) return false;
    if (!query) return true;
    // The search is local, never sent to a server. It works over the packet's
    // citations, not an external model or an inferred embedding index.
    return item.case_id.includes(query) || item.source_references.some(ref =>
      ref.quote.normalize('NFKC').toLowerCase().includes(query) ||
      ref.filename.normalize('NFKC').toLowerCase().includes(query));
  });
}

export function reviewWarning(decision: ReviewDecision, packetCase: ReviewCase): string[] {
  const warnings: string[] = [];
  const roles = new Set(packetCase.source_references.map(item => item.role));
  if (roles.size < 2) {
    warnings.push('Only one PDF role has a quoted passage. A confirmed pairwise change is unsupported.');
  }
  if (packetCase.source_references.some(item => item.extraction === 'ocr')) {
    warnings.push('At least one passage comes from OCR. Inspect the original page pixels and wording.');
  }
  if (decision.relation === 'material_change' && decision.change_kind === 'unknown') {
    warnings.push('Select a specific change category before marking this review complete.');
  }
  if (decision.relation === 'unanswered') {
    warnings.push('This case still needs a manual review decision.');
  }
  if (!decision.note) warnings.push('Optional: note ambiguity, table headings or later amendment context.');
  return warnings;
}
