/** Blinded review-round assignment inspection. No issuer or person authentication.
 *
 * This browser is a read-only structural and fingerprint verifier. It checks
 * source case coverage and stored canonical Python blob hashes, but does not
 * reproduce the Python reviewer's assignment optimizer or attest to a human.
 * Run the offline Python `review_rounds_cli verify` for exact replay.
 */
import type { PacketSession, ReviewPacket } from '../independent-review/types.ts';
import { loadJsonFile, sha256, unframeCanonicalJson } from '../independent-review/json.ts';
import { validateReviewPacket } from '../independent-review/validate.ts';

export type Assignment = {
  round_id: string;
  derived_packet_sha256: string;
  assigned_reviewer_pseudonyms: [string, string];
  case_ids: string[];
  case_count: number;
  ocr_reference_count: number;
  single_role_case_count: number;
  packet_source_fingerprints: { original: string; revised: string };
  reviewer_identity_authenticated: false;
  reviewer_independence_verified: false;
};

export type RoundPlan = {
  kind: 'noticebridge-private-blinded-review-rounds';
  schema_version: 1;
  root_packet_sha256: string;
  source_fingerprints: { original: string; revised: string };
  seed: string;
  max_cases_per_round: number;
  reviewer_pseudonyms: string[];
  reviewer_count: number;
  reviews_required_per_case: 2;
  original_case_count: number;
  rounds: Assignment[];
  workload_case_counts: Record<string, number>;
  workload_ocr_counts: Record<string, number>;
  machine_predictions_used_for_assignment: false;
  reviewer_identity_authenticated: false;
  source_authority_verified: false;
  release_approved: false;
  limitations: string[];
};

export type RoundFile = PacketSession & { readonly filename: string };

export type RoundProgress = {
  loaded_count: number;
  round_count: number;
  loaded_case_count: number;
  source_case_count: number;
  missing_round_ids: string[];
  unknown_case_ids: string[];
  repeated_case_ids: string[];
  uncovered_case_ids: string[];
  reviewer_workloads: { pseudonym: string; expected: number; observed: number }[];
  source_pairs_identical: boolean;
  all_canonical_packet_hashes_verified: boolean;
  all_assigned_cases_covered_once: boolean;
  exact_python_routing_replay_completed: false;
  independent_reviewers_authenticated: false;
  source_authority_verified: false;
  release_approved: false;
};

const HEX = /^[a-f0-9]{64}$/u;
const REVIEWER = /^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$/u;
const SEED = /^[A-Za-z0-9_-]{1,64}$/u;
const ROUND = /^round-[0-9]{4}$/u;
const CASE = /^case-[a-f0-9]{24}$/u;
const PLAN_KEYS = [
  'kind', 'schema_version', 'root_packet_sha256', 'source_fingerprints', 'seed',
  'max_cases_per_round', 'reviewer_pseudonyms', 'reviewer_count',
  'reviews_required_per_case', 'original_case_count', 'rounds',
  'workload_case_counts', 'workload_ocr_counts',
  'machine_predictions_used_for_assignment', 'reviewer_identity_authenticated',
  'source_authority_verified', 'release_approved', 'limitations',
];
const ROUND_KEYS = [
  'round_id', 'derived_packet_sha256', 'assigned_reviewer_pseudonyms',
  'case_ids', 'case_count', 'ocr_reference_count', 'single_role_case_count',
  'packet_source_fingerprints', 'reviewer_identity_authenticated',
  'reviewer_independence_verified',
];

export class RoundPlanError extends Error {
  constructor(message: string) { super(message); this.name = 'RoundPlanError'; }
}

function requireValue(condition: unknown, message: string): asserts condition {
  if (!condition) throw new RoundPlanError(message);
}

function object(value: unknown, keys?: readonly string[]): asserts value is Record<string, unknown> {
  requireValue(value !== null && typeof value === 'object' && !Array.isArray(value) &&
    Object.getPrototypeOf(value) === Object.prototype, 'Invalid review routing JSON object');
  if (keys) {
    requireValue(Object.keys(value).length === keys.length &&
      keys.every(key => Object.hasOwn(value, key)), 'Review routing fields are unexpected or missing');
  }
}

function sha(value: unknown): value is string {
  return typeof value === 'string' && HEX.test(value);
}

function fingerprints(value: unknown, expected: ReviewPacket['source_fingerprints']): void {
  object(value, ['original', 'revised']);
  requireValue(sha(value.original) && sha(value.revised), 'Invalid review source fingerprint');
  requireValue(value.original === expected.original && value.revised === expected.revised,
    'Review round plan belongs to different source PDF bytes');
}

function nonnegative(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

function normalizedNames(value: unknown): string[] {
  requireValue(Array.isArray(value) && value.length >= 2 && value.length <= 32 &&
    value.every(name => typeof name === 'string' && REVIEWER.test(name)),
  'Review routing requires 2–32 safe reviewer pseudonyms');
  const names: string[] = value;
  requireValue(new Set(names.map(name => name.toLowerCase())).size === names.length,
    'Reviewer pseudonyms must be distinct ignoring case');
  return names;
}

function workload(raw: unknown, allowed: string[]): Record<string, number> {
  object(raw);
  requireValue(Object.keys(raw).length <= allowed.length, 'Unknown reviewer workload entry');
  for (const [name, count] of Object.entries(raw)) {
    requireValue(allowed.includes(name) && nonnegative(count), 'Invalid reviewer workload');
  }
  return raw as Record<string, number>;
}

export function validateRoundPlan(input: unknown, root: PacketSession): RoundPlan {
  object(input, PLAN_KEYS);
  const plan = input;
  requireValue(plan.kind === 'noticebridge-private-blinded-review-rounds' &&
    plan.schema_version === 1 && Number.isSafeInteger(plan.schema_version),
  'Unsupported reviewer routing version');
  requireValue(sha(plan.root_packet_sha256) &&
    plan.root_packet_sha256 === root.packetSha256, 'Reviewer routing is bound to a different root packet');
  fingerprints(plan.source_fingerprints, root.packet.source_fingerprints);
  requireValue(typeof plan.seed === 'string' && SEED.test(plan.seed),
    'Invalid deterministic routing seed');
  requireValue(nonnegative(plan.max_cases_per_round) && plan.max_cases_per_round >= 1 &&
    plan.max_cases_per_round <= 400, 'Review batch size is out of range');
  const names = normalizedNames(plan.reviewer_pseudonyms);
  requireValue(plan.reviewer_count === names.length &&
    plan.reviews_required_per_case === 2, 'Wrong reviewer count or required reviews per case');
  requireValue(plan.original_case_count === root.packet.cases.length,
    'Reviewer routing case count does not match the source packet');
  requireValue(plan.machine_predictions_used_for_assignment === false &&
    plan.reviewer_identity_authenticated === false &&
    plan.source_authority_verified === false && plan.release_approved === false,
  'Review routing makes an unverified automation, identity or authority claim');
  requireValue(Array.isArray(plan.limitations) && plan.limitations.length === 3 &&
    plan.limitations.every(item => typeof item === 'string' && item.length > 0 &&
      item.length <= 300), 'Review routing must preserve limitations');
  requireValue(Array.isArray(plan.rounds) && plan.rounds.length <= 4000,
    'Review routing exceeds the round-count budget');
  const rootIds = new Set(root.packet.cases.map(item => item.case_id));
  const covered = new Set<string>();
  const loads = new Map<string, number>();
  const ocrLoads = new Map<string, number>();
  for (let index = 0; index < plan.rounds.length; index++) {
    const round: unknown = plan.rounds[index];
    object(round, ROUND_KEYS);
    requireValue(typeof round.round_id === 'string' && ROUND.test(round.round_id) &&
      round.round_id === `round-${String(index + 1).padStart(4, '0')}`,
    'Unexpected or reordered blinded review round ID');
    requireValue(sha(round.derived_packet_sha256), 'Invalid blinded round digest');
    requireValue(Array.isArray(round.assigned_reviewer_pseudonyms) &&
      round.assigned_reviewer_pseudonyms.length === 2 &&
      round.assigned_reviewer_pseudonyms.every(name => names.includes(name)) &&
      round.assigned_reviewer_pseudonyms[0] !== round.assigned_reviewer_pseudonyms[1],
    'Round must be assigned to two distinct known reviewer pseudonyms');
    requireValue(Array.isArray(round.case_ids) && round.case_ids.length > 0 &&
      round.case_ids.length <= plan.max_cases_per_round &&
      round.case_ids.every(id => typeof id === 'string' && CASE.test(id) && rootIds.has(id)),
    'Round includes unknown source cases or exceeds the batch budget');
    requireValue(round.case_count === round.case_ids.length &&
      nonnegative(round.ocr_reference_count) &&
      nonnegative(round.single_role_case_count) &&
      round.single_role_case_count <= round.case_count,
    'Round source structure counters are inconsistent');
    fingerprints(round.packet_source_fingerprints, root.packet.source_fingerprints);
    requireValue(round.reviewer_identity_authenticated === false &&
      round.reviewer_independence_verified === false,
    'Review assignment cannot certify human identity or independence');
    for (const id of round.case_ids) {
      requireValue(!covered.has(id), 'A source case is assigned more than once');
      covered.add(id);
    }
    for (const name of round.assigned_reviewer_pseudonyms) {
      loads.set(name, (loads.get(name) ?? 0) + round.case_count);
      ocrLoads.set(name, (ocrLoads.get(name) ?? 0) + round.ocr_reference_count);
    }
  }
  requireValue(covered.size === rootIds.size, 'Review routing omitted source cases');
  requireValue(plan.rounds.length > 0 || rootIds.size === 0,
    'Nonempty source packet was not assigned to any round');
  const caseLoads = workload(plan.workload_case_counts, names);
  const ocrCounts = workload(plan.workload_ocr_counts, names);
  for (const name of names) {
    requireValue((caseLoads[name] ?? 0) === (loads.get(name) ?? 0) &&
      (ocrCounts[name] ?? 0) === (ocrLoads.get(name) ?? 0),
      'Review plan workload ledger does not match assigned cases');
  }
  requireValue(Object.values(caseLoads).reduce((a, b) => a + b, 0) === 2 * rootIds.size,
    'Review plan does not allocate two reviews per source case');
  return plan as unknown as RoundPlan;
}

function sameCase(a: ReviewPacket['cases'][number], b: ReviewPacket['cases'][number]): boolean {
  // Every case has already been structurally validated. Ignore property-key
  // insertion order from Python or browser serialization; compare typed fields.
  if (a.case_id !== b.case_id || a.review_instruction !== b.review_instruction ||
      a.source_references.length !== b.source_references.length) return false;
  for (let i = 0; i < a.source_references.length; i++) {
    const x = a.source_references[i], y = b.source_references[i];
    if (x.role !== y.role || x.filename !== y.filename || x.page !== y.page ||
        x.quote !== y.quote || x.quote_sha256 !== y.quote_sha256 ||
        x.extraction !== y.extraction || x.bbox.length !== y.bbox.length ||
        x.bbox.some((v, k) => v !== y.bbox[k])) return false;
  }
  return true;
}

export function inspectRoundFile(file: RoundFile, root: PacketSession,
  plan: RoundPlan): Assignment {
  const assignment = plan.rounds.find(row => row.derived_packet_sha256 === file.packetSha256);
  requireValue(assignment !== undefined, 'Round packet digest is absent from routing plan');
  const batch = validateReviewPacket(file.packet);
  fingerprints(batch.source_fingerprints, root.packet.source_fingerprints);
  requireValue(batch.scope === root.packet.scope &&
    batch.source_roles.original.filename === root.packet.source_roles.original.filename &&
    batch.source_roles.revised.filename === root.packet.source_roles.revised.filename &&
    batch.source_roles.original.page_count === root.packet.source_roles.original.page_count &&
    batch.source_roles.revised.page_count === root.packet.source_roles.revised.page_count,
  'Derived round packet changes original source descriptors');
  requireValue(batch.cases.length === assignment.case_count &&
    batch.cases.every((item, index) => item.case_id === assignment.case_ids[index]),
  'Blinded round contains changed case IDs or ordering');
  const lookup = new Map(root.packet.cases.map(item => [item.case_id, item]));
  requireValue(batch.cases.every(item => {
    const source = lookup.get(item.case_id);
    return source && sameCase(item, source);
  }), 'Blinded round contains altered source quotation or review instruction');
  const ocr = batch.cases.reduce((total, item) => total +
    item.source_references.filter(ref => ref.extraction === 'ocr').length, 0);
  const oneRole = batch.cases.filter(item => new Set(
    item.source_references.map(ref => ref.role)).size === 1).length;
  requireValue(ocr === assignment.ocr_reference_count &&
    oneRole === assignment.single_role_case_count,
    'Blinded round source difficulty counters differ');
  return assignment;
}

export async function loadRoundFile(file: File): Promise<RoundFile> {
  const { raw, value } = await loadJsonFile(file, 16 * 1024 * 1024);
  const packet = validateReviewPacket(value);
  // Python writers emit canonical UTF-8 sorted-key JSON with a final LF.
  // Read the original bytes without reserializing PDF page rectangles.
  const packetSha256 = await sha256(unframeCanonicalJson(raw));
  return { packet, packetSha256, source: 'imported_packet', canonicalBytes: raw.byteLength,
    filename: file.name };
}

export function roundProgress(plan: RoundPlan, root: PacketSession,
  loaded: readonly RoundFile[]): RoundProgress {
  const missing = new Set(plan.rounds.map(row => row.round_id));
  const seen = new Set<string>();
  const repeated = new Set<string>();
  const unknown = new Set<string>();
  const known = new Set(root.packet.cases.map(row => row.case_id));
  const perUser = new Map<string, number>();
  let sourcePairsIdentical = true;
  let allValid = true;
  let loadedCases = 0;
  for (const file of loaded) {
    let round: Assignment;
    try {
      round = inspectRoundFile(file, root, plan);
    } catch {
      allValid = false;
      continue;
    }
    if (!missing.has(round.round_id)) {
      allValid = false;
      continue;
    }
    missing.delete(round.round_id);
    sourcePairsIdentical = sourcePairsIdentical &&
      file.packet.source_fingerprints.original === root.packet.source_fingerprints.original &&
      file.packet.source_fingerprints.revised === root.packet.source_fingerprints.revised;
    for (const id of round.case_ids) {
      loadedCases += 1;
      if (!known.has(id)) unknown.add(id);
      if (seen.has(id)) repeated.add(id);
      seen.add(id);
    }
    for (const name of round.assigned_reviewer_pseudonyms) {
      perUser.set(name, (perUser.get(name) ?? 0) + round.case_count);
    }
  }
  const uncovered = [...known].filter(id => !seen.has(id));
  const allAssigned = allValid && missing.size === 0 && repeated.size === 0 &&
    unknown.size === 0 && uncovered.length === 0 && loadedCases === root.packet.cases.length;
  return {
    loaded_count: loaded.length, round_count: plan.rounds.length,
    loaded_case_count: loadedCases, source_case_count: root.packet.cases.length,
    missing_round_ids: [...missing], unknown_case_ids: [...unknown],
    repeated_case_ids: [...repeated], uncovered_case_ids: uncovered,
    reviewer_workloads: plan.reviewer_pseudonyms.map(name => ({
      pseudonym: name, expected: plan.workload_case_counts[name] ?? 0,
      observed: perUser.get(name) ?? 0,
    })),
    source_pairs_identical: sourcePairsIdentical && allValid,
    all_canonical_packet_hashes_verified: allValid,
    all_assigned_cases_covered_once: allAssigned,
    exact_python_routing_replay_completed: false,
    independent_reviewers_authenticated: false,
    source_authority_verified: false,
    release_approved: false,
  };
}
