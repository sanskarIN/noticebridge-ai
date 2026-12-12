/** Independent, offline reviewer protocol. No engine verdicts belong in this UI. */
export type Role = 'original' | 'revised';
export type Extraction = 'native' | 'ocr';
export type Relation =
  | 'unanswered' | 'material_change' | 'same_requirement'
  | 'unrelated_passages' | 'insufficient_context' | 'unreadable_source';
export type ChangeKind =
  | 'deadline' | 'exam_date' | 'correction_window' | 'fee' | 'eligibility' | 'vacancy' | 'time'
  | 'instruction' | 'other' | 'none' | 'unknown';
export type Inspection = 'both_pages_checked' | 'partially_checked' | 'not_checked';

export type SourceReference = {
  role: Role;
  filename: string;
  page: number;
  quote: string;
  quote_sha256: string;
  bbox: [number, number, number, number];
  extraction: Extraction;
};

export type ReviewCase = {
  case_id: string;
  source_references: SourceReference[];
  review_instruction: string;
};

export type SourceDescriptor = { filename: string; page_count: number };

export type SourceFingerprints = Record<Role, string>;

export type ReviewPacket = {
  schema_version: 1;
  kind: 'noticebridge-independent-review-packet';
  source_fingerprints: SourceFingerprints;
  authority_verified: false;
  batch_key: string;
  scope: 'all_findings' | 'requires_review';
  cases: ReviewCase[];
  excluded_findings: number;
  source_roles: Record<Role, SourceDescriptor>;
  human_review_only: true;
  limitations: string[];
};

export type ReviewDecision = {
  case_id: string;
  relation: Relation;
  change_kind: ChangeKind;
  inspection: Inspection;
  note: string;
};

export type ReviewSubmission = {
  schema_version: 1;
  kind: 'noticebridge-review-submission';
  source_fingerprints: SourceFingerprints;
  authority_verified: false;
  packet_sha256: string;
  reviewer_pseudonym: string;
  method: 'independent_manual_pdf_inspection';
  independence_attested: boolean;
  decisions: ReviewDecision[];
};

export type PacketSession = {
  packet: ReviewPacket;
  packetSha256: string;
  source: 'imported_packet';
  canonicalBytes: number;
};

export type DocumentFile = {
  role: Role;
  file: File;
  sha256: string;
  pageCountVerified: boolean;
};

export type Filter = 'all' | 'unanswered' | 'uncertain' | 'answered';

export type Progress = {
  cases: number;
  answered: number;
  unanswered: number;
  uncertain: number;
  material: number;
  nonchange: number;
  visited: number;
  needsBothPages: number;
  readyToSubmit: boolean;
};

export type ExportMode = 'draft' | 'complete';

export type PacketLoadResult = {
  session: PacketSession;
  count: number;
  sourceRoles: Role[];
  limitations: string[];
};

export const ROLES: readonly Role[] = ['original', 'revised'];
export const RELATIONS: readonly Relation[] = [
  'unanswered', 'material_change', 'same_requirement',
  'unrelated_passages', 'insufficient_context', 'unreadable_source',
];
export const CHANGE_KINDS: readonly ChangeKind[] = [
  'deadline', 'exam_date', 'correction_window', 'fee', 'eligibility', 'vacancy', 'time',
  'instruction', 'other', 'none', 'unknown',
];
export const INSPECTION: readonly Inspection[] = [
  'both_pages_checked', 'partially_checked', 'not_checked',
];

export const RELATION_HELP: Record<Relation, string> = {
  unanswered: 'No human decision recorded yet.',
  material_change: 'Both PDF source passages were checked and show a material difference.',
  same_requirement: 'Both passages describe the same requirement without a material difference.',
  unrelated_passages: 'The passages concern different requirements and should not be paired.',
  insufficient_context: 'There is not enough source context to make a reliable assessment.',
  unreadable_source: 'A required PDF passage cannot be read or checked reliably.',
};

export const CHANGE_KIND_LABELS: Record<ChangeKind, string> = {
  deadline: 'Deadline',
  exam_date: 'Examination date',
  correction_window: 'Correction window',
  fee: 'Fee or monetary value',
  eligibility: 'Eligibility or requirement',
  vacancy: 'Vacancy or post count',
  time: 'Time or schedule',
  instruction: 'Instruction or process',
  other: 'Other substantive difference',
  none: 'No material change',
  unknown: 'Not determined',
};

export const MAX_PACKET_FILE_BYTES = 16 * 1024 * 1024;
export const MAX_PDF_FILE_BYTES = 10 * 1024 * 1024;
export const MAX_FORM_FILE_BYTES = 8 * 1024 * 1024;
export const MAX_REVIEW_CASES = 4000;
export const MAX_CASE_REFERENCES = 16;
export const MAX_NOTE_CHARACTERS = 1000;
export const MAX_RENDERED_CASES = 20;
