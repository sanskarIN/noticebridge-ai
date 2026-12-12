export type RiskLevel = 'critical' | 'high' | 'medium' | 'low' | 'review';
export type LifecycleEventKind =
  | 'application_open' | 'application_close' | 'correction_open' | 'correction_close'
  | 'fee_payment_close' | 'admit_card_release' | 'exam' | 'answer_key_release'
  | 'answer_key_objection_close' | 'interview' | 'document_verification' | 'medical_exam'
  | 'result' | 'counselling' | 'joining' | 'training_start';
export type PolicyKind =
  | 'age_relaxation' | 'fee_exemption' | 'reservation' | 'attempt_limit'
  | 'domicile' | 'nationality' | 'disability' | 'certificate_requirement'
  | 'category_requirement';
export type Evidence = {
  document_id: 'original' | 'revised'; filename: string; page: number; text: string;
  bbox: [number, number, number, number]; extraction_method: 'native' | 'ocr';
  page_width: number; page_height: number; page_rotation: 0 | 90 | 180 | 270;
};
export type LifecycleValue = { raw: string; canonical: string | null; confidence: 'parsed'|'ambiguous'|'invalid' };
export type LifecycleEvent = {
  id: string; kind: LifecycleEventKind; risk: RiskLevel; priority: number; subject: string;
  evidence: Evidence; date: LifecycleValue | null; time: LifecycleValue | null;
  status: 'parsed'|'ambiguous'|'review_only'|'negated'; review_reasons: string[];
  authority_verified: false;
};
export type LifecycleChange = {
  id: string; kind: LifecycleEventKind; risk: RiskLevel; priority: number;
  change: 'added'|'removed'|'date_changed'|'time_changed'|'date_time_changed'|'wording_changed'|'same_value'|'ambiguous';
  original: LifecycleEvent | null; revised: LifecycleEvent | null;
  date_delta_days: number | null; time_delta_minutes: number | null;
  summary: string; review_required: boolean; authority_verified: false;
};
export type PolicyValue = { kind: 'years'|'attempts'|'percentage'|'amount'|'boolean'|'text'; raw: string; canonical: string|null; confidence: 'parsed'|'ambiguous'|'invalid' };
export type PolicyRule = {
  id: string; kind: PolicyKind; risk: RiskLevel; priority: number; scope: string[];
  evidence: Evidence; value: PolicyValue | null; status: 'parsed'|'ambiguous'|'review_only'|'negated';
  review_reasons: string[]; authority_verified: false; eligibility_determined: false;
};
export type PolicyChange = {
  id: string; kind: PolicyKind; risk: RiskLevel; priority: number;
  change: 'added'|'removed'|'value_changed'|'scope_changed'|'same_value'|'wording_changed'|'ambiguous';
  original: PolicyRule | null; revised: PolicyRule | null; numeric_delta: string | null;
  summary: string; review_required: boolean; authority_verified: false; eligibility_determined: false;
};
export type PriorityItem = {
  id: string; source: 'lifecycle'|'policy'; level: RiskLevel; rank: number; title: string; detail: string;
  original_filename: string|null; original_page: number|null; revised_filename: string|null;
  revised_page: number|null; authority_verified: false; action_determined: false;
};
export type IntelligenceSummary = {
  original_lifecycle_events: number; revised_lifecycle_events: number; lifecycle_changes: number;
  original_policy_rules: number; revised_policy_rules: number; policy_changes: number;
  critical_review_items: number; high_review_items: number; ambiguous_items: number;
  unchanged_structured_items: number;
};
export type IntelligenceReport = {
  kind: 'noticebridge-notice-intelligence'; schema_version: 1;
  source_fingerprints: { original: string; revised: string };
  lifecycle: { original_events: LifecycleEvent[]; revised_events: LifecycleEvent[]; changes: LifecycleChange[]; warnings: string[]; authority_verified: false };
  policy: { original_rules: PolicyRule[]; revised_rules: PolicyRule[]; changes: PolicyChange[]; warnings: string[]; authority_verified: false; eligibility_determined: false };
  priorities: PriorityItem[]; summary: IntelligenceSummary; warnings: string[];
  authority_verified: false; legal_effect_determined: false; eligibility_determined: false; release_approved: false;
};
