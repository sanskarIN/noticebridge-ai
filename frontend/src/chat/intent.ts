import type { FindingCategory } from '../comparison';
import { canonicalTokens, CATEGORY_TERMS, containsTerm, importantTokens, normalizeText, splitTokens } from './language.ts';
import type { ChatExchange, ChatFocus, QueryIntent } from './types.ts';

const SUMMARY_TERMS = [
  'summarize', 'summary', 'overview', 'all changes', 'what changed',
  'key differences', 'main differences', 'main changes', 'list changes',
  'show differences', 'what are the differences',
];
const COVERAGE_TERMS = [
  'coverage', 'complete', 'incomplete', 'unreadable', 'scan', 'scanned',
  'ocr', 'missing text', 'empty page', 'image page', 'text extraction',
  'uncertain coverage', 'trust the extraction', 'pages need checking',
  'which pages need checking', 'which pdf pages need checking', 'needs ocr',
];
const AUTHORITY_TERMS = [
  'official', 'authentic', 'authenticity', 'authority', 'government verified',
  'verified by', 'reliable', 'can i rely', 'trust this', 'safe to act',
  'is it true', 'is this correct',
];
const HELP_TERMS = [
  'help', 'what can i ask', 'how to use chat', 'what can you answer',
];
const ACTION_TERMS = [
  'what should i do next', 'next steps', 'what should i verify',
  'what to verify next', 'what do i need to check', 'action plan',
  'things to review first', 'review priorities', 'verification tasks',
];
const REVIEW_TERMS = [
  'review', 'unverified', 'uncertain', 'manual check', 'needs checking',
  'possible change', 'human verification',
];
const ORIGINAL_TERMS = ['original', 'old', 'previous', 'earlier', 'before', 'first notice'];
const REVISED_TERMS = ['revised', 'updated', 'new', 'latest', 'after', 'second notice'];
const CHANGE_TERMS = ['change', 'changed', 'changes', 'difference', 'differences', 'compare', 'vs'];
const FOLLOWUP_TERMS = [
  'what about', 'and what', 'and the', 'what is it', 'what was it', 'those', 'that',
  'this one', 'them', 'same', 'previous answer', 'earlier answer',
];

function includesAny(text: string, terms: readonly string[]): boolean {
  return terms.some(term => containsTerm(text, term));
}

function classifyCategory(text: string): FindingCategory | null {
  // Specific category terms win over generic 'date', 'amount' and 'time'.
  if (includesAny(text, CATEGORY_TERMS.exam_date)) return 'exam_date';
  if (includesAny(text, CATEGORY_TERMS.correction_window)) return 'correction_window';
  if (includesAny(text, CATEGORY_TERMS.deadline)) return 'deadline';
  if (includesAny(text, CATEGORY_TERMS.fee)) return 'fee';
  if (includesAny(text, CATEGORY_TERMS.vacancy)) return 'vacancy';
  if (includesAny(text, CATEGORY_TERMS.eligibility)) return 'eligibility';
  if (includesAny(text, CATEGORY_TERMS.instruction)) return 'instruction';
  if (includesAny(text, CATEGORY_TERMS.time)) return 'time';
  return null;
}

function statusRequest(text: string): QueryIntent['status'] {
  if (includesAny(text, ['confirmed changes', 'confirmed change', 'matched text changes'])) {
    return 'confirmed_change';
  }
  if (includesAny(text, ['possible changes', 'possible change', 'unverified matches'])) {
    return 'possible_change';
  }
  if (includesAny(text, ['missing information', 'missing statements', 'unmatched statement', 'unmatched statements', 'not found'])) {
    return 'missing_information';
  }
  if (includesAny(text, ['contradiction', 'contradictions', 'contradictory', 'conflicting dates'])) {
    return 'contradiction';
  }
  return null;
}

export function parseIntent(question: string, previous?: ChatExchange | null): QueryIntent {
  const raw = question.trim();
  const normalized = normalizeText(raw);
  const tokens = canonicalTokens(splitTokens(normalized));
  const important = canonicalTokens(importantTokens(tokens));
  const isFollowUp = includesAny(normalized, FOLLOWUP_TERMS) || (
    important.length === 0 && includesAny(normalized, ['original', 'revised', 'updated', 'old'])
  );
  let category = classifyCategory(normalized);
  let status = statusRequest(normalized);
  const oldRequested = includesAny(normalized, ORIGINAL_TERMS);
  const newRequested = includesAny(normalized, REVISED_TERMS);
  const requestedRole = oldRequested === newRequested ? null : oldRequested ? 'original' : 'revised';
  const findingId = /(?:^|\b)(?:finding|case|item)\s*#?\s*(f[0-9]{1,7}|ai[0-9]{1,7})\b/u.exec(normalized)?.[1] ?? null;
  const comparisonRequested = includesAny(normalized, CHANGE_TERMS) ||
    (oldRequested && newRequested);
  let focus: ChatFocus = 'source';
  if (includesAny(normalized, HELP_TERMS)) focus = 'overview';
  else if (includesAny(normalized, AUTHORITY_TERMS)) focus = 'authority';
  else if (includesAny(normalized, COVERAGE_TERMS)) focus = 'coverage';
  else if (includesAny(normalized, ACTION_TERMS)) focus = 'next_steps';
  else if (includesAny(normalized, REVIEW_TERMS) && !category) focus = 'review';
  else if (includesAny(normalized, SUMMARY_TERMS) && !category) focus = 'overview';
  else if (comparisonRequested) focus = 'comparison';
  else if (requestedRole === 'original') focus = 'original';
  else if (requestedRole === 'revised') focus = 'revised';
  // Follow-ups may inherit the category and specific identifying tokens from
  // a previous user question, never model-authored answer text.
  const previousIntent = previous ? parseIntent(previous.question) : null;
  if (isFollowUp && previousIntent) {
    category ??= previousIntent.category;
    status ??= previousIntent.status;
    if (important.length === 0) {
      important.push(...previousIntent.important.slice(0, 8));
    }
  }
  const closingClock = (category === 'deadline' || category === 'time' || !category) &&
    includesAny(normalized, ['closing time', 'closing hour', 'deadline time', 'time of the deadline']) &&
    !includesAny(normalized, ['date', 'dates']);
  if (closingClock) category = 'deadline';
  const valueRequested = closingClock ? 'time' : includesAny(normalized, [
    'date', 'dates', 'deadline', 'closing', 'correction window', 'correction period',
    'correction deadline', 'last date for correction', 'rectification window',
  ])
    ? 'date' : includesAny(normalized, ['amount', 'fee', 'cost', 'payment'])
      ? 'amount' : includesAny(normalized, ['time', 'hour', 'timing'])
        ? 'time' : includesAny(normalized, ['percentage', 'percent', 'marks'])
          ? 'percentage' : includesAny(normalized, ['age', 'years old', 'age limit'])
            ? 'age' : includesAny(
                normalized,
                ['qualification', 'qualifications', 'degree', 'diploma', 'educational qualification'],
              )
              ? 'qualification' : includesAny(
                  normalized,
                  ['experience', 'years of experience', 'months of experience', 'work experience'],
                )
                ? 'experience' : includesAny(
                    normalized,
                    ['vacancy', 'vacancies', 'number of posts', 'total posts', 'positions available'],
                  )
                  ? 'count' : includesAny(
                normalized,
                [
                  'mandatory', 'compulsory', 'required', 'optional', 'prohibited',
                  'permitted', 'allowed', 'must', 'shall', 'modality',
                ],
              ) ? 'modality' : null;
  return {
    raw, normalized, tokens, important, focus, category, status,
    requestedRole, findingId, comparisonRequested, valueRequested, closingClock,
    isSpecific: important.some(token => ![
      'deadline', 'exam', 'examination', 'correction', 'rectification', 'fee', 'eligibility', 'vacancy', 'time', 'instruction',
      'amount', 'date', 'percentage', 'percent', 'age', 'qualification', 'degree', 'experience', 'count', 'post', 'position', 'modality',
      'review', 'verify', 'possible', 'confirmed', 'missing',
    ].includes(token)),
    isFollowUp,
  };
}
