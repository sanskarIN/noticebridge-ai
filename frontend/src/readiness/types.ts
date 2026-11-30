/** Local analytical view only; no publication approvals, remote calls or persistence. */
export const GATE_NAMES = [
  'frozen_source_registry',
  'independent_heldout_cohort',
  'distinct_source_issuers',
  'explicit_source_permissions',
  'cross_cohort_near_duplicates',
  'minimum_reviewed_cases',
  'review_disagreement_limit',
  'independent_review_pairing',
  'minimum_confirmed_pair_precision',
  'minimum_material_change_recall',
  'unsupported_confirmed_changes',
  'question_answering_precision',
  'question_answering_recall',
  'question_source_citations',
  'local_source_search_precision',
  'local_source_search_recall',
  'local_source_search_wrong_pages',
  'required_ci_jobs',
  'manual_windows_smoke_test',
  'threat_model_review',
  'demo_permissions',
] as const;
export type GateName = typeof GATE_NAMES[number];

export const GATE_GROUPS = {
  corpus: [
    'frozen_source_registry', 'independent_heldout_cohort',
    'distinct_source_issuers', 'explicit_source_permissions',
    'cross_cohort_near_duplicates',
  ],
  human: [
    'minimum_reviewed_cases', 'review_disagreement_limit',
    'independent_review_pairing', 'minimum_confirmed_pair_precision',
    'minimum_material_change_recall', 'unsupported_confirmed_changes',
  ],
  answer: [
    'question_answering_precision', 'question_answering_recall',
    'question_source_citations', 'local_source_search_precision',
    'local_source_search_recall', 'local_source_search_wrong_pages',
  ],
  operations: [
    'required_ci_jobs', 'manual_windows_smoke_test',
    'threat_model_review', 'demo_permissions',
  ],
} as const satisfies Record<string, readonly GateName[]>;
export type GateGroup = keyof typeof GATE_GROUPS;

export const GATE_LABELS: Record<GateName, string> = {
  frozen_source_registry: 'Frozen source corpus',
  independent_heldout_cohort: 'Held-out event families',
  distinct_source_issuers: 'Distinct issuer labels',
  explicit_source_permissions: 'Document reuse permission',
  cross_cohort_near_duplicates: 'Cross-cohort near-duplicates',
  minimum_reviewed_cases: 'Resolved independent review cases',
  review_disagreement_limit: 'Unresolved human disagreements',
  independent_review_pairing: 'Coordinator source mappings',
  minimum_confirmed_pair_precision: 'Confirmed-change precision',
  minimum_material_change_recall: 'Material-change recall',
  unsupported_confirmed_changes: 'Unsupported confirmed changes',
  question_answering_precision: 'Question-answer precision',
  question_answering_recall: 'Question-answer recall',
  question_source_citations: 'Question-answer citation precision',
  local_source_search_precision: 'Local PDF search precision',
  local_source_search_recall: 'Local PDF search recall',
  local_source_search_wrong_pages: 'Wrong or unsupported source pages',
  required_ci_jobs: 'Required CI job statuses',
  manual_windows_smoke_test: 'Windows manual review',
  threat_model_review: 'Threat-model manual review',
  demo_permissions: 'Demonstration source permission',
};

export type GateEvidenceValue = number | boolean | null;
export type Gate = {
  gate: GateName;
  passed: boolean;
  observed: GateEvidenceValue;
  required: number | boolean;
  explanation: string;
};

export type PairMetrics = {
  evaluated: number;
  human_material_changes: number;
  machine_confirmed_changes: number;
  true_positive: number;
  false_positive: number;
  false_negative: number;
  true_negative: number;
  machine_abstentions: number;
  ambiguous_excluded: number;
  precision: number | null;
  recall: number | null;
  reviewer_identity_verified: false;
  official_source_authenticated: false;
};

export type Assessment = {
  kind: 'noticebridge-release-gate-assessment';
  schema_version: 1;
  plan_sha256: string;
  corpus_sha256: string;
  candidate_reference: string;
  evaluated_review_batches: number;
  human_review_cases: number;
  pair_metrics: PairMetrics;
  gates: Gate[];
  passed_engineering_gates: boolean;
  failed_gates: GateName[];
  release_approved: false;
  issuer_authority_verified: false;
  independent_human_identity_verified: false;
  real_world_accuracy_established: false;
  ci_results_independently_verified: false;
  restrictions: string[];
};

export type ImportedAssessment = {
  name: string;
  bytes: number;
  digest: string;
  assessment: Assessment;
};

export type CategoryStatus = {
  group: GateGroup;
  total: number;
  passed: number;
  failed: number;
  failing: Gate[];
};

export type GateDelta = {
  gate: GateName;
  previous: boolean;
  current: boolean;
  state: 'improved' | 'regressed' | 'unchanged_pass' | 'unchanged_fail';
  prior_observed: GateEvidenceValue;
  current_observed: GateEvidenceValue;
};

export type AssessmentComparison = {
  comparable: boolean;
  reason: string;
  prior: string;
  current: string;
  improved: GateName[];
  regressed: GateName[];
  unchanged: GateName[];
  deltas: GateDelta[];
};
