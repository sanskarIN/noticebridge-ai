/** Read-only coordinator traceability; no issuer or reviewer authentication.
 *
 * All engine labels in this index are coordinator-private and MUST NOT be
 * imported into the blinded reviewer workbench. The browser checks schema,
 * bounded counts and internal consistency, not the source PDFs or independent
 * human review. Only an exact offline replay verifies the index derivation.
 */

import { loadJsonFile, sha256, unframeCanonicalJson } from '../independent-review/json.ts';

export type Resolution = 'unreviewed' | 'recorded_consensus' | 'consensus_uncertain' |
  'reviewer_disagreement' | 'adjudicated_uncertain' | 'recorded_adjudication';
export type Risk = 'awaiting_two_human_reviews' | 'unresolved_human_assessment' |
  'single_role_source_evidence' | 'ocr_transcription_must_be_checked' |
  'machine_confirmation_without_resolved_human_change' |
  'machine_positive_conflicts_with_human_review' |
  'human_change_not_identified_by_machine' | 'unverified_local_model_suggestion';
export type SourceRef = { role: 'original' | 'revised'; page: number; quote_sha256: string;
  extraction: 'native' | 'ocr'; bbox: [number, number, number, number] };
export type TraceCase = {
  case_id: string; round_id: string; coordinator_finding_id: string | null;
  machine_status: string | null; machine_category: string | null;
  machine_match_method: string | null; human_resolution: Resolution;
  resolved_relation: string | null; resolved_change_kind: string | null;
  human_review_pair_recorded: boolean; independent_adjudication_recorded: boolean;
  source_references: SourceRef[]; review_priority_signals: Risk[];
  source_authority_verified: false; human_identity_authenticated: false;
};
export type TraceRound = {
  round_id: string; case_count: number; human_pair_recorded: boolean;
  adjudication_recorded: boolean; needs_manual_review_count: number;
  reconciliation_sha256: string | null; source_packet_sha256: string;
};
export type Traceability = {
  kind: 'noticebridge-private-human-machine-traceability'; schema_version: 1;
  root_packet_sha256: string; review_plan_sha256: string;
  coordinator_key_sha256: string | null;
  source_fingerprints: { original: string; revised: string };
  source_case_count: number; round_count: number;
  completed_review_pair_count: number; completed_adjudication_count: number;
  human_resolution_counts: Record<string, number>;
  review_priority_counts: Record<string, number>;
  rounds: TraceRound[]; cases: TraceCase[];
  private_coordinator_only: boolean; source_authority_verified: false;
  human_identity_authenticated: false; real_world_accuracy_proven: false;
  release_approved: false; limitations: string[];
};
export type LoadedTraceability = {
  value: Traceability; sha256: string; filename: string; import_size: number;
};
export type TraceSummary = {
  root_packet_sha256: string; review_plan_sha256: string;
  source_fingerprints: { original: string; revised: string };
  case_count: number; round_count: number;
  complete_pairs: number; total_pairs: number; adjudications: number;
  unresolved_cases: number; unreviewed_cases: number;
  paired_role_cases: number; ocr_cases: number;
  risk_counts: Record<string, number>; resolution_counts: Record<string, number>;
  all_cases_have_two_reviews: boolean;
  coordinator_machine_labels_included: boolean;
  browser_structural_check_only: true; human_identity_authenticated: false;
  source_authority_verified: false; real_world_accuracy_proven: false;
  release_approved: false;
};
export type TraceDelta = {
  compatible: true;
  identical: boolean;
  earlier_completed_pairs: number;
  later_completed_pairs: number;
  earlier_adjudications: number;
  later_adjudications: number;
  advanced_case_ids: string[];
  regressed_case_ids: string[];
  changed_case_ids: string[];
  source_authority_verified: false;
  human_identity_authenticated: false;
  release_approved: false;
};

const CASE = /^case-[a-f0-9]{24}$/u;
const ROUND = /^round-[0-9]{4}$/u;
const SHA = /^[a-f0-9]{64}$/u;
const KNOWN_RESOLUTIONS: readonly Resolution[] = [
  'unreviewed', 'recorded_consensus', 'consensus_uncertain',
  'reviewer_disagreement', 'adjudicated_uncertain', 'recorded_adjudication',
];
const MACHINE_STATUSES = [
  'confirmed_change','possible_change','contradiction','missing_information',
] as const;
const MACHINE_CATEGORIES = [
  'deadline','fee','eligibility','time','instruction','general',
] as const;
const MACHINE_MATCHES = ['deterministic','semantic_proposal','explicit_amendment'] as const;
const HUMAN_RELATIONS = [
  'material_change','same_requirement','unrelated_passages',
  'insufficient_context','unreadable_source',
] as const;
const HUMAN_CHANGE_KINDS = [
  'deadline','fee','eligibility','time','instruction','other','none','unknown',
] as const;

function expectedSignals(row: TraceCase): Risk[] {
  const signals: Risk[]=[];
  if (row.human_resolution==='unreviewed')signals.push('awaiting_two_human_reviews');
  else if (['reviewer_disagreement','consensus_uncertain','adjudicated_uncertain']
    .includes(row.human_resolution)) signals.push('unresolved_human_assessment');
  if(new Set(row.source_references.map(ref=>ref.role)).size<2)
    signals.push('single_role_source_evidence');
  if(row.source_references.some(ref=>ref.extraction==='ocr'))
    signals.push('ocr_transcription_must_be_checked');
  if(row.machine_status!==null){
    if(row.machine_status==='confirmed_change'&&row.resolved_relation!=='material_change')
      signals.push('machine_confirmation_without_resolved_human_change');
    if(MACHINE_STATUSES.slice(0,3).includes(row.machine_status as typeof MACHINE_STATUSES[number])&&
      (row.resolved_relation==='same_requirement'||row.resolved_relation==='unrelated_passages'))
      signals.push('machine_positive_conflicts_with_human_review');
    if(row.machine_status==='missing_information'&&row.resolved_relation==='material_change')
      signals.push('human_change_not_identified_by_machine');
    if(row.machine_match_method==='semantic_proposal')signals.push('unverified_local_model_suggestion');
  }
  return signals;
}
const KNOWN_RISKS: readonly Risk[] = [
  'awaiting_two_human_reviews', 'unresolved_human_assessment',
  'single_role_source_evidence', 'ocr_transcription_must_be_checked',
  'machine_confirmation_without_resolved_human_change',
  'machine_positive_conflicts_with_human_review',
  'human_change_not_identified_by_machine', 'unverified_local_model_suggestion',
];
const FIELDS = [
  'kind', 'schema_version', 'root_packet_sha256', 'review_plan_sha256',
  'coordinator_key_sha256', 'source_fingerprints', 'source_case_count',
  'round_count', 'completed_review_pair_count', 'completed_adjudication_count',
  'human_resolution_counts', 'review_priority_counts', 'rounds', 'cases',
  'private_coordinator_only', 'source_authority_verified',
  'human_identity_authenticated', 'real_world_accuracy_proven', 'release_approved',
  'limitations',
];
const CASE_FIELDS = [
  'case_id', 'round_id', 'coordinator_finding_id',
  'machine_status', 'machine_category', 'machine_match_method',
  'human_resolution', 'resolved_relation', 'resolved_change_kind',
  'human_review_pair_recorded', 'independent_adjudication_recorded',
  'source_references', 'review_priority_signals',
  'source_authority_verified', 'human_identity_authenticated',
];
const ROUND_FIELDS = [
  'round_id', 'case_count', 'human_pair_recorded', 'adjudication_recorded',
  'needs_manual_review_count', 'reconciliation_sha256', 'source_packet_sha256',
];
const SOURCE_FIELDS = ['role', 'page', 'quote_sha256', 'extraction', 'bbox'];

export class TraceabilityError extends Error {
  constructor(message: string) { super(message); this.name = 'TraceabilityError'; }
}

function requireValue(value: unknown, message: string): asserts value {
  if (!value) throw new TraceabilityError(message);
}

function shape(value: unknown, keys: readonly string[], label: string): asserts value is Record<string, unknown> {
  requireValue(value !== null && typeof value === 'object' && !Array.isArray(value) &&
    Object.getPrototypeOf(value) === Object.prototype, `Invalid ${label} object`);
  requireValue(Object.keys(value).length === keys.length &&
    keys.every(key => Object.hasOwn(value, key)), `Unsupported ${label} fields`);
}

function sha(raw: unknown): raw is string { return typeof raw === 'string' && SHA.test(raw); }
function natural(raw: unknown): raw is number {
  return typeof raw === 'number' && Number.isSafeInteger(raw) && raw >= 0;
}
function safeCount(raw: unknown, upper: number, label: string): number {
  requireValue(natural(raw) && raw <= upper, `Invalid ${label} count`);
  return raw;
}
function counter(raw: unknown, values: readonly string[]): Record<string, number> {
  requireValue(raw !== null && typeof raw === 'object' && !Array.isArray(raw) &&
    Object.getPrototypeOf(raw) === Object.prototype, 'Invalid traceability counter');
  const record = raw as Record<string, unknown>;
  requireValue(Object.keys(record).every(key => values.includes(key) &&
    natural(record[key])), 'Unexpected traceability counter value');
  return record as Record<string, number>;
}
function total(counts: Record<string, number>): number {
  return Object.values(counts).reduce((a, b) => a + b, 0);
}
function equalsCounts(a: Record<string, number>, b: Record<string, number>): boolean {
  return Object.keys(a).length === Object.keys(b).length &&
    Object.entries(a).every(([key, value]) => value === b[key]);
}
function increment(counts: Record<string, number>, name: string): void {
  counts[name] = (counts[name] ?? 0) + 1;
}

function sourceReference(raw: unknown): SourceRef {
  shape(raw, SOURCE_FIELDS, 'source quote reference');
  requireValue(raw.role === 'original' || raw.role === 'revised', 'Unknown source role');
  requireValue(natural(raw.page) && raw.page >= 1 && raw.page <= 80,
    'Source page is outside PDF bounds');
  requireValue(sha(raw.quote_sha256), 'Invalid PDF quote fingerprint');
  requireValue(raw.extraction === 'native' || raw.extraction === 'ocr',
    'Source extraction method is unsupported');
  requireValue(Array.isArray(raw.bbox) && raw.bbox.length === 4 &&
    raw.bbox.every(n => typeof n === 'number' && Number.isFinite(n)) &&
    raw.bbox[0] < raw.bbox[2] && raw.bbox[1] < raw.bbox[3],
    'Source quotation page coordinates are invalid');
  return raw as SourceRef;
}

export function validateTraceability(input: unknown): Traceability {
  shape(input, FIELDS, 'traceability index');
  const raw = input;
  requireValue(raw.kind === 'noticebridge-private-human-machine-traceability' &&
    raw.schema_version === 1, 'Unsupported traceability protocol version');
  requireValue(sha(raw.root_packet_sha256) && sha(raw.review_plan_sha256),
    'Traceability is missing canonical source references');
  requireValue(raw.coordinator_key_sha256 === null || sha(raw.coordinator_key_sha256),
    'Private coordinator reference must be a real SHA-256');
  shape(raw.source_fingerprints, ['original', 'revised'], 'source PDF fingerprints');
  requireValue(sha(raw.source_fingerprints.original) && sha(raw.source_fingerprints.revised),
    'Traceability has invalid source PDF hashes');
  requireValue(raw.private_coordinator_only === (raw.coordinator_key_sha256 !== null),
    'Private coordinator disclosure flag is inconsistent');
  requireValue(raw.source_authority_verified === false &&
    raw.human_identity_authenticated === false && raw.real_world_accuracy_proven === false &&
    raw.release_approved === false, 'Traceability attempts to assert unverified authority');
  const cases = safeCount(raw.source_case_count, 4000, 'source case');
  const rounds = safeCount(raw.round_count, 4000, 'review round');
  const pairs = safeCount(raw.completed_review_pair_count, rounds, 'completed human pair');
  const adjudications = safeCount(raw.completed_adjudication_count, pairs, 'adjudication');
  requireValue(Array.isArray(raw.limitations) && raw.limitations.length === 3 &&
    raw.limitations.every(line => typeof line === 'string' && line.length > 0 && line.length <= 300),
    'Traceability limitations must be preserved');
  requireValue(Array.isArray(raw.cases) && raw.cases.length === cases &&
    Array.isArray(raw.rounds) && raw.rounds.length === rounds,
    'Traceability is missing source cases or assigned review rounds');
  const counts: Record<string, number> = {};
  const riskCounts: Record<string, number> = {};
  const seen = new Set<string>();
  const byRound: Record<string, TraceCase[]> = {};
  raw.cases.forEach(item => {
    shape(item, CASE_FIELDS, 'traceability case');
    requireValue(typeof item.case_id === 'string' && CASE.test(item.case_id) &&
      !seen.has(item.case_id), 'Duplicate or invalid source case ID');
    seen.add(item.case_id);
    requireValue(typeof item.round_id === 'string' && ROUND.test(item.round_id),
      'Unknown source review round identifier');
    requireValue(KNOWN_RESOLUTIONS.includes(item.human_resolution as Resolution),
      'Unknown human-review resolution');
    requireValue(typeof item.human_review_pair_recorded === 'boolean' &&
      typeof item.independent_adjudication_recorded === 'boolean',
      'Human-review completion markers are invalid');
    requireValue(item.source_authority_verified === false &&
      item.human_identity_authenticated === false, 'Case attempts to certify an issuer or reviewer');
    requireValue(Array.isArray(item.source_references) && item.source_references.length > 0 &&
      item.source_references.length <= 16, 'Source case has no valid PDF references');
    const refs = item.source_references.map(sourceReference);
    requireValue(Array.isArray(item.review_priority_signals) &&
      item.review_priority_signals.length <= KNOWN_RISKS.length &&
      item.review_priority_signals.every(signal => KNOWN_RISKS.includes(signal as Risk)) &&
      new Set(item.review_priority_signals).size === item.review_priority_signals.length,
      'Unknown or duplicated review priority signal');
    requireValue(item.human_review_pair_recorded || item.human_resolution === 'unreviewed',
      'Source cannot have a human conclusion without two completed reviews');
    requireValue(item.human_resolution !== 'unreviewed' ||
      (item.resolved_relation === null && item.resolved_change_kind === null &&
        item.independent_adjudication_recorded === false),
      'Unreviewed source cannot have a recorded adjudication or resolved relation');
    requireValue(item.independent_adjudication_recorded === false ||
      item.human_review_pair_recorded === true,
      'Adjudication cannot precede two human reviews');
    requireValue(item.coordinator_finding_id === null || typeof item.coordinator_finding_id === 'string',
      'Invalid coordinator finding ID');
    for (const key of ['machine_status','machine_category','machine_match_method'] as const) {
      requireValue(item[key] === null || typeof item[key] === 'string',
        'Machine label has an unsupported type');
    }
    if (raw.coordinator_key_sha256 === null) {
      requireValue(item.coordinator_finding_id === null && item.machine_status === null &&
        item.machine_category === null && item.machine_match_method === null,
        'Machine labels cannot appear without a private coordinator key');
    } else {
      requireValue(typeof item.coordinator_finding_id === 'string' &&
        item.coordinator_finding_id.length > 0 && item.coordinator_finding_id.length <= 64,
        'A private traceability row must have an engine finding ID');
      requireValue(MACHINE_STATUSES.includes(item.machine_status as typeof MACHINE_STATUSES[number]) &&
        MACHINE_CATEGORIES.includes(item.machine_category as typeof MACHINE_CATEGORIES[number]) &&
        MACHINE_MATCHES.includes(item.machine_match_method as typeof MACHINE_MATCHES[number]),
        'Private traceability contains an invalid engine status, category or match method');
    }
    requireValue(item.resolved_relation === null ||
      HUMAN_RELATIONS.includes(item.resolved_relation as typeof HUMAN_RELATIONS[number]),
      'Human source relation is invalid');
    requireValue(item.resolved_change_kind === null ||
      HUMAN_CHANGE_KINDS.includes(item.resolved_change_kind as typeof HUMAN_CHANGE_KINDS[number]),
      'Human source change category is invalid');
    requireValue(item.human_resolution==='unreviewed' ||
      (item.resolved_relation!==null && item.resolved_change_kind!==null),
      'A recorded human assessment must retain its relation and change kind');
    const should = expectedSignals(item as TraceCase);
    requireValue(should.length === (item.review_priority_signals as Risk[]).length &&
      should.every((signal,index)=>signal===(item.review_priority_signals as Risk[])[index]),
      'Traceability risk signals differ from the source and human assessment');
    if (item.human_resolution === 'unreviewed') {
      requireValue(item.review_priority_signals.includes('awaiting_two_human_reviews'),
        'Missing-review case was not flagged');
    }
    if (refs.some(ref => ref.extraction === 'ocr')) {
      requireValue(item.review_priority_signals.includes('ocr_transcription_must_be_checked'),
        'OCR evidence must be explicitly marked for manual verification');
    }
    if (new Set(refs.map(ref => ref.role)).size === 1) {
      requireValue(item.review_priority_signals.includes('single_role_source_evidence'),
        'Single-source cases cannot be represented as two-sided evidence');
    }
    increment(counts, item.human_resolution as string);
    for (const signal of item.review_priority_signals) increment(riskCounts, signal as string);
    (byRound[item.round_id] ??= []).push(item as TraceCase);
  });
  const suppliedCounts = counter(raw.human_resolution_counts, KNOWN_RESOLUTIONS);
  const suppliedRisks = counter(raw.review_priority_counts, KNOWN_RISKS);
  requireValue(equalsCounts(suppliedCounts, counts) && total(suppliedCounts) === cases &&
    equalsCounts(suppliedRisks, riskCounts),
    'Traceability counters are inconsistent with source cases');
  let completedRounds = 0, adjudicatedRounds = 0;
  const seenRounds = new Set<string>();
  for (const round of raw.rounds) {
    shape(round, ROUND_FIELDS, 'review round');
    requireValue(typeof round.round_id === 'string' && ROUND.test(round.round_id) &&
      !seenRounds.has(round.round_id), 'Duplicate or invalid review round ID');
    seenRounds.add(round.round_id);
    const rows = byRound[round.round_id] ?? [];
    requireValue(rows.length === round.case_count && safeCount(round.case_count, 4000,'round case')
      >= 0, 'Round case count does not match source rows');
    requireValue(sha(round.source_packet_sha256) &&
      (round.reconciliation_sha256 === null || sha(round.reconciliation_sha256)),
      'Invalid review packet or reconciliation fingerprint');
    requireValue(typeof round.human_pair_recorded === 'boolean' &&
      typeof round.adjudication_recorded === 'boolean', 'Invalid round completion flag');
    requireValue(round.adjudication_recorded === false || round.human_pair_recorded === true,
      'Cannot adjudicate an unfinished review round');
    requireValue(round.human_pair_recorded === (round.reconciliation_sha256 !== null) &&
      rows.every(item => item.human_review_pair_recorded === round.human_pair_recorded &&
        item.independent_adjudication_recorded === round.adjudication_recorded),
      'Case-level review completion differs from the round ledger');
    const risks = rows.filter(item => item.review_priority_signals.length > 0).length;
    requireValue(round.needs_manual_review_count === risks,
      'Round review-priority counter does not match source cases');
    completedRounds += Number(round.human_pair_recorded);
    adjudicatedRounds += Number(round.adjudication_recorded);
  }
  requireValue(Object.keys(byRound).every(name => seenRounds.has(name)),
    'Traceability contains a case assigned to an unknown round');
  requireValue(completedRounds === pairs && adjudicatedRounds === adjudications,
    'Traceability review-round completion totals differ');
  return raw as unknown as Traceability;
}

export function summarizeTraceability(input: Traceability): TraceSummary {
  const value = validateTraceability(input);
  const resolutions = value.human_resolution_counts;
  const unreviewed = resolutions.unreviewed ?? 0;
  const unresolved = (resolutions.consensus_uncertain ?? 0) +
    (resolutions.reviewer_disagreement ?? 0) + (resolutions.adjudicated_uncertain ?? 0);
  return {
    root_packet_sha256: value.root_packet_sha256,
    review_plan_sha256: value.review_plan_sha256,
    source_fingerprints: { ...value.source_fingerprints },
    case_count: value.source_case_count, round_count: value.round_count,
    complete_pairs: value.completed_review_pair_count,
    total_pairs: value.round_count,
    adjudications: value.completed_adjudication_count,
    unresolved_cases: unresolved, unreviewed_cases: unreviewed,
    paired_role_cases: value.cases.filter(item =>
      new Set(item.source_references.map(ref => ref.role)).size === 2).length,
    ocr_cases: value.cases.filter(item => item.source_references.some(ref =>
      ref.extraction === 'ocr')).length,
    risk_counts: { ...value.review_priority_counts },
    resolution_counts: { ...value.human_resolution_counts },
    all_cases_have_two_reviews: value.source_case_count > 0 && unreviewed === 0,
    coordinator_machine_labels_included: value.private_coordinator_only,
    browser_structural_check_only: true,
    human_identity_authenticated: false, source_authority_verified: false,
    real_world_accuracy_proven: false, release_approved: false,
  };
}

export function compareTraceability(first: Traceability, second: Traceability): TraceDelta {
  validateTraceability(first);
  validateTraceability(second);
  requireValue(first.root_packet_sha256 === second.root_packet_sha256 &&
    first.review_plan_sha256 === second.review_plan_sha256 &&
    first.source_fingerprints.original === second.source_fingerprints.original &&
    first.source_fingerprints.revised === second.source_fingerprints.revised &&
    first.source_case_count === second.source_case_count &&
    first.round_count === second.round_count &&
    first.coordinator_key_sha256 === second.coordinator_key_sha256,
    'Traceability snapshots use different source PDFs, review plans or coordinator mapping');
  const earlier = new Map(first.cases.map(item => [item.case_id,item]));
  const advanced:string[] = [], regressed:string[] = [], changed:string[] = [];
  const progress = (item: TraceCase): number => !item.human_review_pair_recorded ? 0 :
    item.independent_adjudication_recorded ? 2 : 1;
  for (const item of second.cases) {
    const previous = earlier.get(item.case_id);
    requireValue(previous && previous.round_id === item.round_id &&
      JSON.stringify(previous.source_references) === JSON.stringify(item.source_references) &&
      previous.coordinator_finding_id === item.coordinator_finding_id &&
      previous.machine_status === item.machine_status &&
      previous.machine_category === item.machine_category &&
      previous.machine_match_method === item.machine_match_method,
      'Traceability snapshots alter source case identity or evidence');
    const a = progress(previous), b = progress(item);
    if (b > a) advanced.push(item.case_id);
    if (b < a) regressed.push(item.case_id);
    if (previous.human_resolution !== item.human_resolution ||
        previous.resolved_relation !== item.resolved_relation || a !== b) {
      changed.push(item.case_id);
    }
  }
  return {
    compatible: true,
    identical: changed.length === 0,
    earlier_completed_pairs: first.completed_review_pair_count,
    later_completed_pairs: second.completed_review_pair_count,
    earlier_adjudications: first.completed_adjudication_count,
    later_adjudications: second.completed_adjudication_count,
    advanced_case_ids: advanced, regressed_case_ids: regressed,
    changed_case_ids: changed, source_authority_verified: false,
    human_identity_authenticated: false, release_approved: false,
  };
}

export async function importTraceability(file: File): Promise<LoadedTraceability> {
  const {raw,value} = await loadJsonFile(file, 16 * 1024 * 1024);
  const verified = validateTraceability(value);
  return {value: verified, filename: file.name,
    sha256: await sha256(unframeCanonicalJson(raw)),import_size: raw.byteLength};
}
