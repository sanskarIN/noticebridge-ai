/** Append-only, locally stored reviewer history bound to blinded PDF sources.
 *
 * A chained digest detects accidental changes relative to an independently
 * retained trusted head. It is not a signature or proof of a person's identity,
 * the issuer's authenticity, or the correctness of a review conclusion.
 */
import { reviewerPseudonym, validateDecision, validateReviewSubmission } from
  '../independent-review/validate.ts';
import { blankForm } from '../independent-review/forms.ts';
import { canonicalReviewDigest } from '../independent-review/json.ts';
import type { ReviewDecision, ReviewPacket, ReviewSubmission, SourceFingerprints } from
  '../independent-review/types.ts';

export type JournalAction = 'decide' | 'clear' | 'note' | 'attest' | 'revoke';
export type JournalPayload = Partial<Pick<ReviewDecision,
  'relation' | 'change_kind' | 'inspection' | 'note'>>;

export type JournalEvent = {
  sequence: number;
  previous_sha256: string;
  action: JournalAction;
  case_id: string | null;
  payload: JournalPayload;
  event_sha256: string;
};

export type ReviewJournal = {
  kind: 'noticebridge-private-review-journal';
  schema_version: 1;
  packet_sha256: string;
  source_fingerprints: SourceFingerprints;
  reviewer_pseudonym: string;
  genesis_sha256: string;
  head_sha256: string;
  events: JournalEvent[];
  human_review_only: true;
  authority_verified: false;
  reviewer_identity_authenticated: false;
  journal_chain_is_a_signature: false;
};

export type JournalContext = {
  packet: ReviewPacket;
  packetSha256: string;
};

export type JournalState = {
  journal: ReviewJournal;
  submission: ReviewSubmission;
};

export type JournalSummary = {
  total_cases: number;
  answered_cases: number;
  event_count: number;
  relation_counts: Record<string, number>;
  inspection_counts: Record<string, number>;
  independence_attested: boolean;
  authority_verified: false;
  reviewer_authenticated: false;
};

const HEX = /^[a-f0-9]{64}$/u;
const CASE = /^case-[0-9a-f]{24}$/u;
const ACTIONS: JournalAction[] = ['decide', 'clear', 'note', 'attest', 'revoke'];
const MAX_EVENTS = 16000;
const MAX_NOTE = 1000;
const KEYS = [
  'kind', 'schema_version', 'packet_sha256', 'source_fingerprints',
  'reviewer_pseudonym', 'genesis_sha256', 'head_sha256', 'events',
  'human_review_only', 'authority_verified', 'reviewer_identity_authenticated',
  'journal_chain_is_a_signature',
];
const EVENT_KEYS = [
  'sequence', 'previous_sha256', 'action', 'case_id', 'payload', 'event_sha256',
];
const DECISION_KEYS = ['relation', 'change_kind', 'inspection', 'note'];

export class JournalError extends Error {
  constructor(message: string) { super(message); this.name = 'JournalError'; }
}

function requireValue(condition: unknown, message: string): asserts condition {
  if (!condition) throw new JournalError(message);
}

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' &&
    !Array.isArray(value) && Object.getPrototypeOf(value) === Object.prototype;
}

function shape(value: unknown, keys: string[], name: string): asserts value is Record<string, unknown> {
  requireValue(record(value), `Invalid ${name}`);
  requireValue(Object.keys(value).length === keys.length &&
    keys.every(key => Object.hasOwn(value, key)), `Invalid ${name} fields`);
}

function isHash(raw: unknown): raw is string {
  return typeof raw === 'string' && HEX.test(raw);
}

async function digest(value: unknown): Promise<string> {
  return canonicalReviewDigest(value);
}

function copy<T>(value: T): T {
  return structuredClone(value);
}

function contextCheck(context: JournalContext): void {
  requireValue(isHash(context.packetSha256), 'Invalid imported packet digest');
  requireValue(context.packet.kind === 'noticebridge-independent-review-packet' &&
    context.packet.authority_verified === false &&
    context.packet.human_review_only === true, 'Review packet protocol is invalid');
  requireValue(isHash(context.packet.source_fingerprints.original) &&
    isHash(context.packet.source_fingerprints.revised), 'Invalid source PDF fingerprints');
  requireValue(Array.isArray(context.packet.cases) &&
    context.packet.cases.length <= 4000, 'Packet case count exceeds review budget');
}

export async function journalGenesis(context: JournalContext, reviewer: string): Promise<string> {
  contextCheck(context);
  const pseudonym = reviewerPseudonym(reviewer);
  return await digest({
    purpose: 'noticebridge-private-review-journal',
    schema_version: 1,
    packet_sha256: context.packetSha256,
    source_fingerprints: context.packet.source_fingerprints,
    reviewer_pseudonym: pseudonym,
  });
}

export async function newJournal(context: JournalContext, reviewer: string): Promise<ReviewJournal> {
  const pseudonym = reviewerPseudonym(reviewer);
  const seed = await journalGenesis(context, pseudonym);
  return {
    kind: 'noticebridge-private-review-journal', schema_version: 1,
    packet_sha256: context.packetSha256,
    source_fingerprints: { ...context.packet.source_fingerprints },
    reviewer_pseudonym: pseudonym,
    genesis_sha256: seed, head_sha256: seed, events: [],
    human_review_only: true, authority_verified: false,
    reviewer_identity_authenticated: false, journal_chain_is_a_signature: false,
  };
}

function applyFormEvent(form: ReviewSubmission, packet: ReviewPacket,
  event: Pick<JournalEvent, 'action' | 'case_id' | 'payload'>): void {
  requireValue(ACTIONS.includes(event.action), 'Unknown review journal action');
  if (event.action === 'decide' || event.action === 'clear' || event.action === 'note') {
    requireValue(typeof event.case_id === 'string' && CASE.test(event.case_id),
      'Invalid source case reference');
    const entry = packet.cases.find(item => item.case_id === event.case_id);
    const decision = form.decisions.find(item => item.case_id === event.case_id);
    requireValue(entry && decision, 'Review journal references an unknown case');
    if (event.action === 'decide') {
      shape(event.payload, DECISION_KEYS, 'decision event');
      const data = event.payload as ReviewDecision;
      const next: ReviewDecision = {
        case_id: event.case_id, relation: data.relation,
        change_kind: data.change_kind, inspection: data.inspection,
        note: data.note,
      };
      validateDecision(next, entry);
      Object.assign(decision, next);
    } else if (event.action === 'clear') {
      shape(event.payload, [], 'clear event');
      Object.assign(decision, {
        relation: 'unanswered', change_kind: 'unknown', inspection: 'not_checked', note: '',
      });
    } else {
      shape(event.payload, ['note'], 'note event');
      requireValue(typeof event.payload.note === 'string' &&
        event.payload.note.length <= MAX_NOTE &&
        !/[\u0000-\u0008\u000B-\u001F\u202A-\u202E\u2066-\u2069]/u.test(event.payload.note),
      'Invalid reviewer note');
      decision.note = event.payload.note.trim();
    }
    form.independence_attested = false;
  } else {
    requireValue(event.case_id === null, 'Review attestation must not reference a case');
    shape(event.payload, [], 'attestation event');
    form.independence_attested = event.action === 'attest';
    if (event.action === 'attest') {
      validateReviewSubmission(form, packet, form.packet_sha256, true);
    }
  }
  validateReviewSubmission(form, packet, form.packet_sha256, false);
}

function headerCheck(value: unknown, context: JournalContext): asserts value is ReviewJournal {
  shape(value, KEYS, 'review journal');
  requireValue(value.kind === 'noticebridge-private-review-journal' &&
    value.schema_version === 1, 'Unsupported journal protocol');
  requireValue(value.packet_sha256 === context.packetSha256,
    'Journal belongs to a different blinded source packet');
  requireValue(record(value.source_fingerprints) &&
    value.source_fingerprints.original === context.packet.source_fingerprints.original &&
    value.source_fingerprints.revised === context.packet.source_fingerprints.revised,
  'Journal belongs to different source PDF bytes');
  requireValue(value.human_review_only === true && value.authority_verified === false &&
    value.reviewer_identity_authenticated === false &&
    value.journal_chain_is_a_signature === false, 'Journal attempts to assert authority');
  requireValue(typeof value.reviewer_pseudonym === 'string' &&
    reviewerPseudonym(value.reviewer_pseudonym) === value.reviewer_pseudonym,
  'Invalid reviewer pseudonym');
  requireValue(isHash(value.genesis_sha256) && isHash(value.head_sha256),
    'Invalid journal chain hash');
  requireValue(Array.isArray(value.events) && value.events.length <= MAX_EVENTS,
    'Review journal event limit exceeded');
}

export async function restoreJournal(raw: unknown, context: JournalContext): Promise<JournalState> {
  contextCheck(context);
  headerCheck(raw, context);
  const journal = raw;
  const expected = await journalGenesis(context, journal.reviewer_pseudonym);
  requireValue(journal.genesis_sha256 === expected,
    'Journal genesis does not match its source packet');
  const form = blankForm(context.packet, context.packetSha256, journal.reviewer_pseudonym);
  let previous = expected;
  for (let index = 0; index < journal.events.length; index += 1) {
    const event = journal.events[index] as unknown;
    shape(event, EVENT_KEYS, 'journal event');
    requireValue(Number.isSafeInteger(event.sequence) && event.sequence === index + 1,
      'Journal event sequence is invalid');
    requireValue(event.previous_sha256 === previous, 'Journal predecessor differs');
    requireValue(typeof event.action === 'string' &&
      ACTIONS.includes(event.action as JournalAction), 'Invalid journal action');
    requireValue(event.case_id === null || typeof event.case_id === 'string',
      'Invalid case reference');
    requireValue(record(event.payload) && isHash(event.event_sha256),
      'Invalid event payload or digest');
    const body = {
      sequence: event.sequence,
      previous_sha256: event.previous_sha256,
      action: event.action,
      case_id: event.case_id,
      payload: event.payload,
    };
    requireValue(event.event_sha256 === await digest(body), 'Journal event digest differs');
    applyFormEvent(form, context.packet, body as JournalEvent);
    previous = event.event_sha256;
  }
  requireValue(journal.head_sha256 === previous, 'Journal head does not match its event chain');
  return { journal: copy(journal), submission: form };
}

export async function appendJournalEvent(journal: ReviewJournal,
  context: JournalContext, action: JournalAction, caseId: string | null = null,
  payload: JournalPayload = {}, expectedHead?: string): Promise<ReviewJournal> {
  const state = await restoreJournal(journal, context);
  if (expectedHead !== undefined) requireValue(expectedHead === journal.head_sha256,
    'Journal changed since this draft was opened');
  requireValue(journal.events.length < MAX_EVENTS, 'Review journal event budget reached');
  const body = {
    sequence: journal.events.length + 1,
    previous_sha256: journal.head_sha256,
    action, case_id: caseId, payload: copy(payload),
  };
  applyFormEvent(state.submission, context.packet, body);
  const event_sha256 = await digest(body);
  return { ...copy(journal), events: [...journal.events.map(copy),
    { ...body, event_sha256 }], head_sha256: event_sha256 };
}

export async function mergeJournalForks(base: ReviewJournal,
  first: ReviewJournal, second: ReviewJournal, context: JournalContext): Promise<ReviewJournal> {
  const [a,b,c] = await Promise.all([
    restoreJournal(base, context), restoreJournal(first, context),
    restoreJournal(second, context),
  ]);
  requireValue(a.journal.reviewer_pseudonym === b.journal.reviewer_pseudonym &&
    a.journal.reviewer_pseudonym === c.journal.reviewer_pseudonym,
  'Offline journal forks belong to different reviewer pseudonyms');
  const count = a.journal.events.length;
  const prefix = a.journal.events.map(event => event.event_sha256);
  requireValue(
    b.journal.events.slice(0, count).every((row, index) => row.event_sha256 === prefix[index]) &&
    c.journal.events.slice(0, count).every((row, index) => row.event_sha256 === prefix[index]) &&
    b.journal.events.length >= count && c.journal.events.length >= count,
  'Offline review branches have no shared verified base');
  const left = b.journal.events.slice(count);
  const right = c.journal.events.slice(count);
  const touched = new Set(left.map(row => row.case_id).filter(Boolean));
  requireValue(!right.some(row => row.case_id && touched.has(row.case_id)),
    'Both offline branches edited one case; manual resolution required');
  let merged = copy(base);
  for (const event of [...left, ...right]) {
    if (event.case_id && (event.action === 'decide' || event.action === 'clear' ||
      event.action === 'note')) {
      merged = await appendJournalEvent(merged, context, event.action,
        event.case_id, event.payload);
    }
  }
  return merged;
}

export async function completedJournalSubmission(journal: ReviewJournal,
  context: JournalContext): Promise<ReviewSubmission> {
  const {submission} = await restoreJournal(journal, context);
  requireValue(journal.events.at(-1)?.action === 'attest' &&
    submission.independence_attested === true,
    'A final explicit human attestation is required');
  return validateReviewSubmission(submission, context.packet, context.packetSha256, true);
}

export async function journalSummary(journal: ReviewJournal,
  context: JournalContext): Promise<JournalSummary> {
  const {submission} = await restoreJournal(journal, context);
  const relations: Record<string, number> = {};
  const inspections: Record<string, number> = {};
  for (const decision of submission.decisions) {
    relations[decision.relation] = (relations[decision.relation] ?? 0) + 1;
    inspections[decision.inspection] = (inspections[decision.inspection] ?? 0) + 1;
  }
  return {
    total_cases: submission.decisions.length,
    answered_cases: submission.decisions.filter(row => row.relation !== 'unanswered').length,
    event_count: journal.events.length,
    relation_counts: Object.fromEntries(Object.entries(relations).sort()),
    inspection_counts: Object.fromEntries(Object.entries(inspections).sort()),
    independence_attested: submission.independence_attested,
    authority_verified: false,
    reviewer_authenticated: false,
  };
}
