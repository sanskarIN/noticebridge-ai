/** Strict untrusted JSON parser for private multi-revision exports.
 *
 * This does not inspect PDF bytes; browser data is never sent to a server.
 * The coordinator-generated source hashes provide byte identity, not authority.
 */
import { PATTERNS, type Fingerprints, type IndexStage,
  type NetDelta, type Occurrence, type Pattern,
  type RevisionAudit, type RevisionIndex, type Scope, type Transition,
  type ValueKind } from './types.ts';

const MAX_IMPORT_BYTES = 8 * 1024 * 1024;
const HEX64 = /^[a-f0-9]{64}$/u;
const SCOPE_ID = /^[a-z][a-z0-9_.:-]{2,95}$/u;
const FINDING_ID = /^[A-Za-z][A-Za-z0-9_.:-]{0,79}$/u;
const KINDS: readonly string[] = [
  'date', 'time', 'amount', 'percentage', 'age', 'count',
  'qualification', 'experience', 'modality',
];
const OUTCOMES = ['changed', 'same_value', 'uncertain'];
const TOP = ['kind', 'schema_version', 'chain_sha256', 'stage_count', 'scope_count',
  'mapped_source_fields', 'unmapped_source_fields', 'pattern_counts', 'scopes',
  'authority_verified', 'fully_independent_source_review_completed', 'latest_pdf_is_current',
  'notice_sequence_complete', 'limitations'];
const SCOPE = ['scope_id', 'scope_note_sha256', 'source_occurrences', 'timeline_event_ids',
  'source_hashes', 'value_kind', 'printed_transitions', 'net_printed_delta', 'pattern',
  'uncertainty_reasons', 'human_source_review_required', 'issuer_verified',
  'source_series_complete'];
const TRANSITION = ['original_canonical', 'revised_canonical', 'syntactically_parsed', 'outcome'];
const OCCURRENCE = ['stage', 'finding_id', 'value_index', 'value_kind'];
const SOURCE_HASHES = ['original', 'revised'];
const INDEX = ['kind', 'schema_version', 'chain_sha256', 'stage_count', 'stages',
  'manual_scope_mapping_required', 'authority_verified', 'series_completeness_verified',
  'last_notice_is_current', 'limitations'];
const STAGE = ['index', 'original_sha256', 'revised_sha256', 'original_pages',
  'revised_pages', 'finding_count', 'timeline_event_count', 'timeline_sha256'];

export class RevisionImportError extends Error {
  constructor(message: string) { super(message); this.name = 'RevisionImportError'; }
}
function assert(value: unknown, message: string): asserts value {
  if (!value) throw new RevisionImportError(message);
}
function object(value: unknown): Record<string, unknown> {
  assert(value !== null && typeof value === 'object' && !Array.isArray(value),
    'Expected JSON object');
  return value as Record<string, unknown>;
}
function exact(raw: unknown, keys: readonly string[], label: string): Record<string, unknown> {
  const data = object(raw);
  assert(Object.keys(data).length === keys.length &&
    keys.every(key => Object.prototype.hasOwnProperty.call(data, key)),
  `Malformed or additional ${label} fields`);
  return data;
}
function integer(raw: unknown, label: string, min: number, max: number): number {
  assert(typeof raw === 'number' && Number.isSafeInteger(raw) && raw >= min && raw <= max,
    `Invalid ${label} count`);
  return raw;
}
function string(raw: unknown, label: string, max = 256): string {
  assert(typeof raw === 'string' && raw.length <= max &&
    !/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/u.test(raw), `Invalid ${label}`);
  return raw;
}
function hash(raw: unknown): string {
  assert(typeof raw === 'string' && HEX64.test(raw), 'Invalid SHA-256 source reference');
  return raw;
}
function fixed(raw: unknown, expected: unknown, label: string): void {
  assert(raw === expected, `Invalid ${label}; the reviewer cannot self-certify authority`);
}
function array(raw: unknown, label: string, max = 8000): unknown[] {
  assert(Array.isArray(raw) && raw.length <= max, `Invalid ${label} list`);
  return raw;
}
function labels(raw: unknown, label: string): string[] {
  return array(raw, label, 200).map(item => string(item, label, 700));
}
function kind(raw: unknown): ValueKind {
  assert(typeof raw === 'string' && KINDS.includes(raw), 'Unsupported source field kind');
  return raw as ValueKind;
}
function pattern(raw: unknown): Pattern {
  assert(typeof raw === 'string' && PATTERNS.includes(raw as Pattern), 'Unknown source pattern');
  return raw as Pattern;
}

/** A linear scanner rejects duplicated JSON properties before JSON.parse silently wins last.
 * Untrusted source passages are *never* interpolated into parser errors.
 */
export function strictParse(raw: string): unknown {
  assert(typeof raw === 'string' && raw.length > 0 &&
    new TextEncoder().encode(raw).byteLength <= MAX_IMPORT_BYTES,
    'The imported JSON exceeds the 8 MiB local limit');
  let cursor = 0;
  let depth = 0;
  let nodes = 0;
  const skip = () => { while (/\s/u.test(raw[cursor] ?? '')) cursor++; };
  function word(): string {
    const beginning = cursor;
    assert(raw[cursor] === '"', 'Expected JSON object key');
    cursor++;
    let escaped = false;
    while (cursor < raw.length) {
      const char = raw[cursor++];
      if (escaped) { escaped = false; continue; }
      if (char === '\\') { escaped = true; continue; }
      if (char === '"') return JSON.parse(raw.slice(beginning, cursor)) as string;
    }
    throw new RevisionImportError('Unterminated JSON string');
  }
  function node(): void {
    nodes++;
    assert(nodes < 100_000, 'Import exceeds the structural node budget');
    depth++;
    assert(depth <= 40, 'Imported JSON nesting exceeds the safety budget');
    skip();
    if (raw[cursor] === '{') {
      cursor++;
      const seen = new Set<string>();
      skip();
      while (raw[cursor] !== '}') {
        skip();
        const key = word();
        assert(!seen.has(key), 'Duplicate object property in imported JSON');
        seen.add(key);
        skip();
        assert(raw[cursor++] === ':', 'Expected JSON object property delimiter');
        node();
        skip();
        if (raw[cursor] === '}') break;
        assert(raw[cursor++] === ',', 'Expected JSON object member delimiter');
      }
      cursor++;
    } else if (raw[cursor] === '[') {
      cursor++;
      skip();
      while (raw[cursor] !== ']') {
        node();
        skip();
        if (raw[cursor] === ']') break;
        assert(raw[cursor++] === ',', 'Expected JSON list delimiter');
      }
      cursor++;
    } else if (raw[cursor] === '"') {
      word();
    } else {
      const start = cursor;
      while (cursor < raw.length && !/[\s,}\]]/u.test(raw[cursor])) cursor++;
      assert(cursor > start, 'Missing JSON scalar value');
      const scalar = raw.slice(start, cursor);
      assert(/^(?:true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+\-]?\d+)?)$/u.test(scalar),
        'Invalid JSON scalar token');
      if (/^-?\d/u.test(scalar)) {
        assert(Number.isFinite(Number(scalar)), 'Nonfinite JSON numeric value');
      }
    }
    depth--;
  }
  try {
    skip(); node(); skip();
    assert(cursor === raw.length, 'Unexpected data after the JSON value');
    return JSON.parse(raw) as unknown;
  } catch (error) {
    if (error instanceof RevisionImportError) throw error;
    throw new RevisionImportError('Malformed private revision JSON');
  }
}

function occurrence(raw: unknown, stageCount: number): Occurrence {
  const data = exact(raw, OCCURRENCE, 'source occurrence');
  const stage = integer(data.stage, 'occurrence stage', 0, stageCount - 1);
  const id = string(data.finding_id, 'finding ID', 80);
  assert(FINDING_ID.test(id), 'Invalid source finding ID');
  return {
    stage, finding_id: id, value_index: integer(data.value_index, 'field index', 0, 15),
    value_kind: kind(data.value_kind),
  };
}
function hashes(raw: unknown): Fingerprints {
  const data = exact(raw, SOURCE_HASHES, 'source fingerprints');
  return { original: hash(data.original), revised: hash(data.revised) };
}
function transition(raw: unknown): Transition {
  const data = exact(raw, TRANSITION, 'value transition');
  const old = data.original_canonical === null ? null : string(data.original_canonical, 'value', 64);
  const revised = data.revised_canonical === null ? null :
    string(data.revised_canonical, 'value', 64);
  assert(typeof data.syntactically_parsed === 'boolean', 'Invalid parsed-status flag');
  assert(typeof data.outcome === 'string' && OUTCOMES.includes(data.outcome),
    'Invalid transition status');
  if (data.syntactically_parsed) assert(old !== null && revised !== null,
    'Parsed transition must contain both canonical values');
  return { original_canonical: old, revised_canonical: revised,
    syntactically_parsed: data.syntactically_parsed,
    outcome: data.outcome as Transition['outcome'] };
}
function net(raw: unknown, scopeKind: ValueKind): NetDelta | null {
  if (raw === null) return null;
  const data = object(raw);
  let keys = ['kind', 'first_printed', 'last_printed', 'same_syntactic_value',
    'manually_mapped_and_verified'];
  if (scopeKind === 'date') keys = [...keys, 'calendar_day_delta'];
  if (scopeKind === 'amount') keys = [...keys, 'printed_inr_delta'];
  if (scopeKind === 'time') keys = [...keys, 'calendar_day_delta', 'clock_time_zone_known'];
  if (scopeKind === 'percentage') keys = [...keys, 'printed_percentage_point_delta'];
  if (scopeKind === 'age') keys = [...keys, 'printed_age_year_delta'];
  if (scopeKind === 'count') keys = [...keys, 'printed_position_delta'];
  if (scopeKind === 'experience') keys = [...keys, 'printed_experience_month_delta'];
  if (scopeKind === 'qualification') keys = [...keys, 'qualification_equivalence_inferred'];
  if (scopeKind === 'modality') keys = [...keys, 'policy_effect_inferred'];
  exact(data, keys, 'net transition');
  fixed(data.kind, scopeKind, 'source value kind');
  fixed(data.manually_mapped_and_verified, false, 'mapped source status');
  const old = string(data.first_printed, 'original printed value', 64);
  const revised = string(data.last_printed, 'revised printed value', 64);
  fixed(data.same_syntactic_value, old === revised, 'equal-value flag');
  const parsed: NetDelta = { kind: scopeKind, first_printed: old,
    last_printed: revised, same_syntactic_value: old === revised,
    manually_mapped_and_verified: false };
  if (scopeKind === 'date') {
    parsed.calendar_day_delta = integer(data.calendar_day_delta, 'calendar day delta', -2_000_000, 2_000_000);
  }
  if (scopeKind === 'amount') {
    const value = string(data.printed_inr_delta, 'printed fee delta', 128);
    assert(/^-?\d{1,20}\.\d{2}$/u.test(value), 'Invalid monetary delta');
    parsed.printed_inr_delta = value;
  }
  if (scopeKind === 'time') {
    fixed(data.calendar_day_delta, null, 'time calendar delta');
    fixed(data.clock_time_zone_known, false, 'time-zone status');
    parsed.calendar_day_delta = null;
    parsed.clock_time_zone_known = false;
  }
  if (scopeKind === 'percentage') {
    const value = string(data.printed_percentage_point_delta, 'printed percentage delta', 128);
    assert(/^-?\d{1,3}(?:\.\d+)?$/u.test(value), 'Invalid percentage-point delta');
    parsed.printed_percentage_point_delta = value;
  }
  if (scopeKind === 'age') {
    parsed.printed_age_year_delta = integer(data.printed_age_year_delta, 'printed age delta', -150, 150);
  }
  if (scopeKind === 'count') {
    parsed.printed_position_delta = integer(
      data.printed_position_delta, 'printed vacancy delta', -100_000_000, 100_000_000);
  }
  if (scopeKind === 'experience') {
    parsed.printed_experience_month_delta = integer(
      data.printed_experience_month_delta, 'printed experience delta', -1200, 1200);
  }
  if (scopeKind === 'qualification') {
    fixed(data.qualification_equivalence_inferred, false, 'qualification equivalence');
    parsed.qualification_equivalence_inferred = false;
  }
  if (scopeKind === 'modality') {
    fixed(data.policy_effect_inferred, false, 'policy-effect inference');
    parsed.policy_effect_inferred = false;
  }
  return parsed;
}

function scope(raw: unknown, stageCount: number): Scope {
  const data = exact(raw, SCOPE, 'review scope');
  const name = string(data.scope_id, 'review scope label', 96);
  assert(SCOPE_ID.test(name), 'Invalid scope label');
  const occurrences = array(data.source_occurrences, 'scope occurrences', 80)
    .map(item => occurrence(item, stageCount));
  assert(occurrences.length >= 2, 'A source trend needs two comparison stages');
  const stages = occurrences.map(item => item.stage);
  assert(stages.every((value, index) => index === 0 || value > stages[index - 1]),
    'Source stages must be strictly increasing');
  const valueKind = kind(data.value_kind);
  assert(occurrences.every(item => item.value_kind === valueKind),
    'Mixed value kinds cannot be linked');
  const ids = array(data.timeline_event_ids, 'timeline IDs', 80)
    .map(item => string(item, 'source event ID', 128));
  assert(ids.every(item => item.length > 0), 'Timeline event IDs cannot be empty');
  const sourceHashes = array(data.source_hashes, 'scope source hashes', 80).map(hashes);
  const transitions = array(data.printed_transitions, 'field transitions', 80).map(transition);
  assert(occurrences.length === ids.length && ids.length === sourceHashes.length &&
    ids.length === transitions.length, 'Scope source arrays must align');
  const uncertainty = labels(data.uncertainty_reasons, 'uncertainty reason');
  assert(new Set(uncertainty).size === uncertainty.length,
    'Duplicate uncertainty reasons were recorded');
  const sourcePattern = pattern(data.pattern);
  const delta = net(data.net_printed_delta, valueKind);
  if (uncertainty.length) assert(delta === null && sourcePattern === 'unresolved',
    'Uncertain transitions cannot claim a computed net change');
  fixed(data.human_source_review_required, true, 'human review requirement');
  fixed(data.issuer_verified, false, 'issuer verification');
  fixed(data.source_series_complete, false, 'source-series completion');
  return {
    scope_id: name, scope_note_sha256: hash(data.scope_note_sha256),
    source_occurrences: occurrences, timeline_event_ids: ids,
    source_hashes: sourceHashes, value_kind: valueKind,
    printed_transitions: transitions, net_printed_delta: delta,
    pattern: sourcePattern, uncertainty_reasons: uncertainty,
    human_source_review_required: true, issuer_verified: false, source_series_complete: false,
  };
}

export function importRevisionAudit(raw: string): RevisionAudit {
  const data = exact(strictParse(raw), TOP, 'revision audit');
  fixed(data.kind, 'noticebridge-non-authoritative-revision-chain-audit', 'audit schema');
  fixed(data.schema_version, 1, 'audit schema version');
  const stageCount = integer(data.stage_count, 'comparison stages', 1, 80);
  const scopes = array(data.scopes, 'mapped scopes', 2000)
    .map(item => scope(item, stageCount));
  const totalMapped = scopes.reduce((sum, value) => sum + value.source_occurrences.length, 0);
  assert(new Set(scopes.map(item => item.scope_id)).size === scopes.length,
    'The audit contains duplicate scope labels');
  const identifiers = scopes.flatMap(item => item.source_occurrences.map(occurrence =>
    `${occurrence.stage}:${occurrence.finding_id}:${occurrence.value_index}:${occurrence.value_kind}`));
  assert(new Set(identifiers).size === identifiers.length,
    'The same finding field appears in multiple mapped scopes');
  fixed(data.scope_count, scopes.length, 'mapped scope count');
  fixed(data.mapped_source_fields, totalMapped, 'mapped source-field count');
  const unmapped = integer(data.unmapped_source_fields, 'unmapped field count', 0, 800_000);
  const patterns = exact(data.pattern_counts, PATTERNS, 'pattern counters');
  const counts = Object.fromEntries(PATTERNS.map(key =>
    [key, integer(patterns[key], 'pattern count', 0, 2000)])) as Record<Pattern, number>;
  for (const key of PATTERNS) fixed(counts[key],
    scopes.filter(item => item.pattern === key).length, 'source-pattern total');
  fixed(data.authority_verified, false, 'official authority');
  fixed(data.fully_independent_source_review_completed, false, 'source review completion');
  fixed(data.latest_pdf_is_current, false, 'latest notice currentness');
  fixed(data.notice_sequence_complete, false, 'notice series completeness');
  const limitations = labels(data.limitations, 'source limitation');
  return { kind: 'noticebridge-non-authoritative-revision-chain-audit', schema_version: 1,
    chain_sha256: hash(data.chain_sha256), stage_count: stageCount,
    scope_count: scopes.length, mapped_source_fields: totalMapped,
    unmapped_source_fields: unmapped, pattern_counts: counts, scopes,
    authority_verified: false, fully_independent_source_review_completed: false,
    latest_pdf_is_current: false, notice_sequence_complete: false, limitations };
}

function stage(raw: unknown, index: number): IndexStage {
  const data = exact(raw, STAGE, 'chain stage');
  fixed(data.index, index, 'stage ordering');
  return { index,
    original_sha256: hash(data.original_sha256), revised_sha256: hash(data.revised_sha256),
    original_pages: integer(data.original_pages, 'original page count', 1, 80),
    revised_pages: integer(data.revised_pages, 'revised page count', 1, 80),
    finding_count: integer(data.finding_count, 'source finding count', 0, 100_000),
    timeline_event_count: integer(data.timeline_event_count, 'field count', 0, 24_000),
    timeline_sha256: hash(data.timeline_sha256),
  };
}
export function importRevisionIndex(raw: string): RevisionIndex {
  const data = exact(strictParse(raw), INDEX, 'revision index');
  fixed(data.kind, 'noticebridge-private-revision-chain-index', 'index schema');
  fixed(data.schema_version, 1, 'index schema version');
  const stages = array(data.stages, 'comparison stages', 80)
    .map((item, index) => stage(item, index));
  assert(stages.length > 0, 'At least one comparison stage is required');
  fixed(data.stage_count, stages.length, 'stage count');
  for (let i = 1; i < stages.length; i++) {
    fixed(stages[i - 1].revised_sha256, stages[i].original_sha256,
      'adjacent source continuity');
    fixed(stages[i - 1].revised_pages, stages[i].original_pages,
      'adjacent source page count');
  }
  fixed(data.manual_scope_mapping_required, true, 'manual mapping requirement');
  fixed(data.authority_verified, false, 'source authority');
  fixed(data.series_completeness_verified, false, 'source-series completeness');
  fixed(data.last_notice_is_current, false, 'latest source currentness');
  return {
    kind: 'noticebridge-private-revision-chain-index', schema_version: 1,
    chain_sha256: hash(data.chain_sha256), stage_count: stages.length, stages,
    manual_scope_mapping_required: true, authority_verified: false,
    series_completeness_verified: false, last_notice_is_current: false,
    limitations: labels(data.limitations, 'index limitations'),
  };
}

export function reconcileIndex(audit: RevisionAudit, index: RevisionIndex): void {
  fixed(audit.chain_sha256, index.chain_sha256, 'chain digest consistency');
  fixed(audit.stage_count, index.stage_count, 'revision stage count');
  let mapped = 0;
  for (const scope of audit.scopes) {
    for (let i = 0; i < scope.source_occurrences.length; i++) {
      const occurrence = scope.source_occurrences[i];
      const source = scope.source_hashes[i];
      const stageData = index.stages[occurrence.stage];
      fixed(stageData.original_sha256, source.original, 'mapped original source');
      fixed(stageData.revised_sha256, source.revised, 'mapped revised source');
      mapped++;
    }
  }
  fixed(mapped, audit.mapped_source_fields, 'mapped source count');
  const sourceEvents = index.stages.reduce((total, stage) => total + stage.timeline_event_count, 0);
  fixed(sourceEvents, audit.mapped_source_fields + audit.unmapped_source_fields,
    'unmatched source fields');
}
