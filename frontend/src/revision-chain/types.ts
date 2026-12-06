/** Publicly documented wire contract of the local, non-authoritative revision audit. */
export type ValueKind =
  | 'date' | 'time' | 'amount' | 'percentage' | 'age' | 'count'
  | 'qualification' | 'experience' | 'modality';
export type Pattern =
  | 'printed_value_reversion_candidate'
  | 'oscillating_printed_value_candidate'
  | 'changed_printed_value'
  | 'unchanged_printed_value'
  | 'unresolved';
export type Outcome = 'changed' | 'same_value' | 'uncertain';
export const PATTERNS: Pattern[] = [
  'printed_value_reversion_candidate', 'oscillating_printed_value_candidate',
  'changed_printed_value', 'unchanged_printed_value', 'unresolved',
];
export const PATTERN_LABELS: Record<Pattern, string> = {
  printed_value_reversion_candidate: 'Possible printed-value reversal',
  oscillating_printed_value_candidate: 'Repeated earlier printed value',
  changed_printed_value: 'Different printed value',
  unchanged_printed_value: 'Unchanged printed value',
  unresolved: 'Unresolved source continuity',
};
export type Fingerprints = { original: string; revised: string };
export type Occurrence = {
  stage: number;
  finding_id: string;
  value_index: number;
  value_kind: ValueKind;
};
export type Transition = {
  original_canonical: string | null;
  revised_canonical: string | null;
  syntactically_parsed: boolean;
  outcome: Outcome;
};
export type NetDelta = {
  kind: ValueKind;
  first_printed: string;
  last_printed: string;
  same_syntactic_value: boolean;
  manually_mapped_and_verified: false;
  calendar_day_delta?: number | null;
  printed_inr_delta?: string;
  printed_percentage_point_delta?: string;
  printed_age_year_delta?: number;
  printed_position_delta?: number;
  printed_experience_month_delta?: number;
  qualification_equivalence_inferred?: false;
  policy_effect_inferred?: false;
  clock_time_zone_known?: false;
};
export type Scope = {
  scope_id: string;
  scope_note_sha256: string;
  source_occurrences: Occurrence[];
  timeline_event_ids: string[];
  source_hashes: Fingerprints[];
  value_kind: ValueKind;
  printed_transitions: Transition[];
  net_printed_delta: NetDelta | null;
  pattern: Pattern;
  uncertainty_reasons: string[];
  human_source_review_required: true;
  issuer_verified: false;
  source_series_complete: false;
};
export type RevisionAudit = {
  kind: 'noticebridge-non-authoritative-revision-chain-audit';
  schema_version: 1;
  chain_sha256: string;
  stage_count: number;
  scope_count: number;
  mapped_source_fields: number;
  unmapped_source_fields: number;
  pattern_counts: Record<Pattern, number>;
  scopes: Scope[];
  authority_verified: false;
  fully_independent_source_review_completed: false;
  latest_pdf_is_current: false;
  notice_sequence_complete: false;
  limitations: string[];
};
export type IndexStage = {
  index: number;
  original_sha256: string;
  revised_sha256: string;
  original_pages: number;
  revised_pages: number;
  finding_count: number;
  timeline_event_count: number;
  timeline_sha256: string;
};
export type RevisionIndex = {
  kind: 'noticebridge-private-revision-chain-index';
  schema_version: 1;
  chain_sha256: string;
  stage_count: number;
  stages: IndexStage[];
  manual_scope_mapping_required: true;
  authority_verified: false;
  series_completeness_verified: false;
  last_notice_is_current: false;
  limitations: string[];
};
export type ImportedChain = {
  name: string;
  audit: RevisionAudit;
  index: RevisionIndex | null;
  reconciled: boolean;
};
