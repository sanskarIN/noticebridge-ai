/** In-memory, report-scoped Q&A. No source PDF text is sent to a model or network. */
import type { DocumentRole, Evidence, Finding, FindingCategory, Report } from '../comparison';

export type AnswerKind = 'overview' | 'review' | 'findings' | 'coverage' | 'authority' | 'help' | 'no_evidence';
export type AnswerCertainty = 'report_finding' | 'limited' | 'not_found';
export type ChatFocus = 'overview' | 'source' | 'original' | 'revised' | 'comparison' | 'coverage' | 'authority' | 'review' | 'next_steps';
export type ChatStatus = Finding['status'];

export type SourceCitation = {
  id: string;
  findingId: string;
  documentId: DocumentRole;
  filename: string;
  page: number;
  text: string;
  method: Evidence['extraction_method'];
  /** Keep the full structured evidence so the existing preview can open its bbox. */
  evidence: Evidence;
};

export type ChatAnswer = {
  kind: AnswerKind;
  certainty: AnswerCertainty;
  heading: string;
  paragraphs: string[];
  bullets: string[];
  citations: SourceCitation[];
  findingIds: string[];
  /** A user-facing limitation remains visible even when citations were found. */
  limitation: string;
  /** The result reflects finding matches, never a claim about official authority. */
  inspectedFindings: number;
};

export type ChatExchange = {
  id: number;
  question: string;
  answer: ChatAnswer;
};

export type QueryIntent = {
  raw: string;
  normalized: string;
  tokens: readonly string[];
  important: readonly string[];
  focus: ChatFocus;
  category: FindingCategory | null;
  status: ChatStatus | null;
  comparisonRequested: boolean;
  requestedRole: DocumentRole | null;
  /** Only stable report finding IDs from explicit ID questions are supported. */
  findingId: string | null;
  valueRequested: 'date' | 'amount' | 'time' | 'percentage' | 'age' | 'count' | 'qualification' | 'experience' | 'modality' | null;
  /** Explicitly asks for a printed deadline clock, not the calendar date. */
  closingClock: boolean;
  isSpecific: boolean;
  isFollowUp: boolean;
};

export type IndexedFinding = {
  finding: Finding;
  order: number;
  tokens: ReadonlySet<string>;
  weightedTokens: ReadonlyMap<string, number>;
  /** One role-specific token set per genuine source PDF quotation. */
  sourcePassageTokens: readonly { role: DocumentRole; terms: ReadonlySet<string> }[];
  normalizedPassages: readonly string[];
  quoteLength: number;
  sourceCount: number;
};

export type ChatIndex = {
  report: Report;
  entries: readonly IndexedFinding[];
  documentFrequencies: ReadonlyMap<string, number>;
  averageLength: number;
  limited: boolean;
  omittedFindings: number;
  sourceDocumentCount: number;
};

export type ScoredFinding = {
  entry: IndexedFinding;
  score: number;
  matched: readonly string[];
  specificMatched: number;
};

export type CitationMode = 'all' | 'original' | 'revised' | 'both';

export type AnswerOptions = {
  maxFindings?: number;
  maxCitations?: number;
  previous?: ChatExchange | null;
  reviewed?: ReadonlySet<string>;
};

export const MAX_QUESTION_LENGTH = 500;
export const MAX_HISTORY_LENGTH = 20;
export const MAX_INDEXED_FINDINGS = 4000;
export const MAX_CITATION_LENGTH = 800;
export const MAX_CITATIONS = 8;
export const MAX_ANSWER_FINDINGS = 5;
