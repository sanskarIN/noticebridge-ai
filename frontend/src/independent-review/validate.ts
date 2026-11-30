/** Fail-closed independent-review packet and submission validation. */
import type {
  ReviewCase, ReviewDecision, ReviewPacket,
  ReviewSubmission, Role, SourceReference,
} from './types.ts';
import {
  CHANGE_KINDS, INSPECTION, MAX_CASE_REFERENCES, MAX_NOTE_CHARACTERS,
  MAX_REVIEW_CASES, RELATIONS, ROLES,
} from './types.ts';

export class ReviewValidationError extends Error {
  constructor(message: string) { super(message); this.name = 'ReviewValidationError'; }
}

const hex64 = /^[0-9a-f]{64}$/u;
const caseId = /^case-[0-9a-f]{24}$/u;
const reviewer = /^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$/u;
const bidi = /[\u200e\u200f\u202a-\u202e\u2066-\u2069]/u;
const controls = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/u;

function require(condition: unknown, message: string): asserts condition {
  if (!condition) throw new ReviewValidationError(message);
}

function record(value: unknown, keys: readonly string[], name: string): Record<string, unknown> {
  require(value !== null && typeof value === 'object' && !Array.isArray(value),
    `Invalid ${name}: expected an object`);
  const item = value as Record<string, unknown>;
  const actual = Object.keys(item);
  require(actual.length === keys.length && actual.every(key => keys.includes(key)),
    `Invalid ${name}: unexpected or missing fields`);
  return item;
}

function integer(value: unknown, min: number, max: number, name: string): number {
  require(typeof value === 'number' && Number.isInteger(value) &&
    value >= min && value <= max, `Invalid ${name}`);
  return value;
}

function safeString(value: unknown, max: number, name: string, allowEmpty = false): string {
  require(typeof value === 'string' && value.length <= max &&
    (allowEmpty || value.trim().length > 0) && !value.includes('\0'),
    `Invalid ${name}`);
  return value;
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[], name: string): T {
  require(typeof value === 'string' && allowed.includes(value as T), `Invalid ${name}`);
  return value as T;
}

function fingerprint(value: unknown, name: string): string {
  require(typeof value === 'string' && hex64.test(value), `Invalid ${name} SHA-256`);
  return value;
}

function displayFilename(value: unknown): string {
  const filename = safeString(value, 200, 'source PDF display name');
  require(!filename.includes('/') && !filename.includes('\\') && !filename.startsWith('.') &&
    !bidi.test(filename) && filename.toLowerCase().endsWith('.pdf'),
    'Source PDF display name is unsafe');
  return filename;
}

export function reviewerPseudonym(value: unknown): string {
  require(typeof value === 'string' && reviewer.test(value),
    'Use a reviewer pseudonym with 3–64 letters, digits, dots, underscores or hyphens');
  return value;
}

export function noteText(value: unknown): string {
  const note = safeString(value, MAX_NOTE_CHARACTERS, 'review note', true);
  require(!bidi.test(note) && !controls.test(note), 'Review note contains unsafe control characters');
  return note.trim();
}

export function validateSourceReference(value: unknown, descriptor: Record<Role, {
  filename: string; page_count: number;
}>): SourceReference {
  const item = record(value, ['role', 'filename', 'page', 'quote', 'quote_sha256',
    'bbox', 'extraction'], 'case source');
  const role = oneOf(item.role, ROLES, 'source document role');
  const filename = displayFilename(item.filename);
  require(filename === descriptor[role].filename, 'Case source PDF does not match packet role');
  const page = integer(item.page, 1, descriptor[role].page_count, 'source page');
  const quote = safeString(item.quote, 5000, 'PDF source quotation');
  const quote_sha256 = fingerprint(item.quote_sha256, 'source quote');
  require(Array.isArray(item.bbox) && item.bbox.length === 4 &&
    item.bbox.every(value => typeof value === 'number' && Number.isFinite(value)),
    'Invalid source bounding box');
  const bbox = item.bbox as [number, number, number, number];
  require(bbox[0] < bbox[2] && bbox[1] < bbox[3], 'Invalid source rectangle');
  const extraction = oneOf(item.extraction, ['native', 'ocr'] as const, 'extraction method');
  return { role, filename, page, quote, quote_sha256, bbox, extraction };
}

export function validateReviewPacket(value: unknown): ReviewPacket {
  const packet = record(value, [
    'schema_version', 'kind', 'source_fingerprints', 'authority_verified',
    'batch_key', 'scope', 'cases', 'excluded_findings', 'source_roles',
    'human_review_only', 'limitations',
  ], 'review packet');
  require(packet.schema_version === 1 && packet.kind === 'noticebridge-independent-review-packet',
    'Unsupported independent-review packet schema');
  require(packet.authority_verified === false && packet.human_review_only === true,
    'Review packet cannot claim official or automated verification');
  safeString(packet.batch_key, 64, 'batch identifier');
  oneOf(packet.scope, ['all_findings', 'requires_review'] as const, 'packet scope');
  integer(packet.excluded_findings, 0, 20000, 'excluded case count');
  const rawHashes = record(packet.source_fingerprints, ROLES, 'PDF fingerprints');
  const hashes = {
    original: fingerprint(rawHashes.original, 'original PDF'),
    revised: fingerprint(rawHashes.revised, 'revised PDF'),
  };
  const rawRoles = record(packet.source_roles, ROLES, 'source document descriptors');
  const descriptors = {} as Record<Role, { filename: string; page_count: number }>;
  for (const role of ROLES) {
    const doc = record(rawRoles[role], ['filename', 'page_count'], `${role} descriptor`);
    descriptors[role] = {
      filename: displayFilename(doc.filename),
      page_count: integer(doc.page_count, 1, 80, `${role} page count`),
    };
  }
  require(Array.isArray(packet.cases) && packet.cases.length <= MAX_REVIEW_CASES,
    'Review packet contains too many cases');
  require(Array.isArray(packet.limitations) && packet.limitations.length > 0 &&
    packet.limitations.length <= 8 && packet.limitations.every(item =>
      typeof item === 'string' && item.length > 0 && item.length <= 300),
    'Review packet must disclose its limitations');
  const seenIds = new Set<string>();
  let references = 0;
  const cases: ReviewCase[] = packet.cases.map(value => {
    const rawCase = record(value, ['case_id', 'source_references', 'review_instruction'],
      'review case');
    require(typeof rawCase.case_id === 'string' && caseId.test(rawCase.case_id) &&
      !seenIds.has(rawCase.case_id), 'Duplicate or invalid review case ID');
    seenIds.add(rawCase.case_id);
    const review_instruction = safeString(rawCase.review_instruction, 800, 'review instruction');
    require(Array.isArray(rawCase.source_references) &&
      rawCase.source_references.length > 0 &&
      rawCase.source_references.length <= MAX_CASE_REFERENCES,
      'Invalid case source collection');
    const source_references = rawCase.source_references.map(ref =>
      validateSourceReference(ref, descriptors));
    require(source_references.reduce((length, ref) => length + ref.quote.length, 0) <= 20000,
      'Case source quotation budget exceeded');
    references += source_references.length;
    require(references <= 16000, 'Review packet exceeds its total source budget');
    return {
      case_id: rawCase.case_id as string, review_instruction, source_references,
    };
  });
  return {
    schema_version: 1,
    kind: 'noticebridge-independent-review-packet',
    source_fingerprints: hashes,
    authority_verified: false,
    batch_key: packet.batch_key as string,
    scope: packet.scope as ReviewPacket['scope'],
    cases,
    excluded_findings: packet.excluded_findings as number,
    source_roles: descriptors,
    human_review_only: true,
    limitations: packet.limitations as string[],
  };
}

export function validateDecision(value: unknown, packetCase: ReviewCase): ReviewDecision {
  const item = record(value, ['case_id', 'relation', 'change_kind', 'inspection', 'note'],
    'review decision');
  require(item.case_id === packetCase.case_id, 'Review decision does not belong to this case');
  const relation = oneOf(item.relation, RELATIONS, 'review relation');
  const change_kind = oneOf(item.change_kind, CHANGE_KINDS, 'review change kind');
  const inspection = oneOf(item.inspection, INSPECTION, 'source inspection');
  const note = noteText(item.note);
  const roles = new Set(packetCase.source_references.map(ref => ref.role));
  if (roles.size < 2) {
    require(['unanswered', 'insufficient_context', 'unreadable_source'].includes(relation),
      'Single-sided evidence cannot confirm a paired source comparison');
    require(inspection !== 'both_pages_checked',
      'Single-sided evidence cannot establish both source pages inspected');
  }
  if (relation === 'unanswered') {
    require(change_kind === 'unknown' && inspection === 'not_checked',
      'Unanswered cases must not claim a source review');
  } else if (relation === 'material_change') {
    require(change_kind !== 'none' && change_kind !== 'unknown' &&
      inspection === 'both_pages_checked',
      'A material change requires both source pages and a specific category');
  } else if (relation === 'same_requirement' || relation === 'unrelated_passages') {
    require((change_kind === 'none' || change_kind === 'unknown') &&
      inspection === 'both_pages_checked',
      'A same/unrelated decision must be based on both source passages');
  } else {
    require(change_kind === 'unknown', 'Uncertain source review cannot claim a change category');
  }
  return { case_id: packetCase.case_id, relation, change_kind, inspection, note };
}

export function validateReviewSubmission(value: unknown, packet: ReviewPacket,
  packetSha256: string, complete = false): ReviewSubmission {
  const item = record(value, [
    'schema_version', 'kind', 'source_fingerprints', 'authority_verified',
    'packet_sha256', 'reviewer_pseudonym', 'method',
    'independence_attested', 'decisions',
  ], 'reviewer submission');
  require(item.schema_version === 1 && item.kind === 'noticebridge-review-submission' &&
    item.authority_verified === false,
    'Unsupported or misleading human review submission');
  const fileHashes = record(item.source_fingerprints, ROLES, 'submission source pair');
  require(fileHashes.original === packet.source_fingerprints.original &&
    fileHashes.revised === packet.source_fingerprints.revised,
    'Review source files differ from packet');
  require(item.packet_sha256 === packetSha256 && hex64.test(packetSha256),
    'Saved review does not match the current packet');
  const reviewer_pseudonym = reviewerPseudonym(item.reviewer_pseudonym);
  require(item.method === 'independent_manual_pdf_inspection',
    'Only manually inspected PDF evidence is accepted');
  require(typeof item.independence_attested === 'boolean',
    'Invalid independence attestation');
  if (complete) require(item.independence_attested, 'Independent inspection attestation required');
  require(Array.isArray(item.decisions) && item.decisions.length <= MAX_REVIEW_CASES,
    'Invalid submission decision count');
  const cases = new Map(packet.cases.map(row => [row.case_id, row]));
  const seen = new Set<string>();
  const decisions: ReviewDecision[] = item.decisions.map(candidate => {
    require(candidate && typeof candidate === 'object' && !Array.isArray(candidate),
      'Invalid review answer');
    const id = (candidate as Record<string, unknown>).case_id;
    require(typeof id === 'string' && cases.has(id) && !seen.has(id),
      'Unknown or duplicate case in human review');
    seen.add(id);
    return validateDecision(candidate, cases.get(id)!);
  });
  if (complete) {
    require(decisions.length === packet.cases.length &&
      decisions.every(row => row.relation !== 'unanswered'),
      'Complete submission must answer every review case');
  }
  return {
    schema_version: 1, kind: 'noticebridge-review-submission',
    source_fingerprints: { ...packet.source_fingerprints }, authority_verified: false,
    packet_sha256: packetSha256,
    reviewer_pseudonym, method: 'independent_manual_pdf_inspection',
    independence_attested: item.independence_attested as boolean,
    decisions,
  };
}

export function normalizeDecision(decision: ReviewDecision, packetCase: ReviewCase): ReviewDecision {
  // Editing a relation must not accidentally preserve a positive label from
  // another relation, particularly after switching to uncertainty.
  const roles = new Set(packetCase.source_references.map(ref => ref.role));
  if (roles.size < 2 && !['unanswered', 'insufficient_context', 'unreadable_source'].includes(
    decision.relation)) {
    return { ...decision, relation: 'insufficient_context',
      change_kind: 'unknown', inspection: 'partially_checked' };
  }
  if (decision.relation === 'unanswered') {
    return { ...decision, change_kind: 'unknown', inspection: 'not_checked' };
  }
  if (decision.relation === 'material_change') {
    return { ...decision,
      change_kind: decision.change_kind === 'none' ? 'unknown' : decision.change_kind,
      inspection: 'both_pages_checked' };
  }
  if (['same_requirement', 'unrelated_passages'].includes(decision.relation)) {
    return { ...decision, change_kind: 'none', inspection: 'both_pages_checked' };
  }
  return { ...decision, change_kind: 'unknown',
    inspection: decision.inspection === 'both_pages_checked'
      ? 'partially_checked' : decision.inspection };
}
