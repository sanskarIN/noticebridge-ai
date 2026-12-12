import type { FindingCategory } from '../comparison';

/**
 * Tokenization is deterministic and intentionally English-first. It keeps
 * Unicode letters and digits instead of silently dropping Indic names that
 * sometimes occur in English-language public notices.
 */
export function normalizeText(value: string): string {
  return value.normalize('NFKC').toLocaleLowerCase('en-US')
    .replace(/[\u200b-\u200f\u202a-\u202e\u2066-\u2069]/gu, '')
    .replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').replace(/\s+/gu, ' ').trim();
}

export function splitTokens(value: string): string[] {
  const normalized = normalizeText(value);
  return normalized ? normalized.split(' ') : [];
}

const STOP = new Set([
  'a', 'about', 'above', 'across', 'after', 'again', 'all', 'also', 'am', 'an', 'and',
  'any', 'are', 'as', 'at', 'be', 'because', 'been', 'before', 'being', 'both', 'but',
  'by', 'can', 'could', 'did', 'do', 'does', 'each', 'either', 'for', 'from', 'had',
  'has', 'have', 'how', 'i', 'if', 'in', 'into', 'is', 'it', 'its', 'may', 'me', 'might',
  'more', 'most', 'my', 'new', 'of', 'on', 'one', 'or', 'our', 'please', 'show', 'some',
  'such', 'tell', 'than', 'that', 'the', 'their', 'them', 'there', 'these', 'this',
  'those', 'to', 'too', 'under', 'up', 'us', 'was', 'were', 'what', 'when', 'where',
  'which', 'who', 'why', 'will', 'with', 'would', 'you', 'your', 'updated', 'notice',
  'notices', 'document', 'documents', 'pdf', 'pdfs', 'page', 'pages', 'original',
  'revised', 'latest', 'previous', 'earlier', 'old', 'version', 'changes', 'change',
  'changed', 'difference', 'differences', 'compare', 'comparison', 'find', 'found',
  'give', 'please', 'can', 'should', 'let', 'know', 'exactly', 'now', 'then', 'else',
  'finding', 'findings', 'need', 'needs', 'human', 'checking', 'become', 'became',
]);

/** Important query tokens exclude high-frequency prompt and document words. */
export function importantTokens(tokens: readonly string[]): string[] {
  return [...new Set(tokens.filter(token => token.length >= 2 && !STOP.has(token)))];
}

export function uniqueTokens(tokens: readonly string[]): string[] {
  return [...new Set(tokens)];
}

/**
 * Aliases are small and symmetric. Do not expand broad concepts such as
 * 'date' into unrelated institutional policy concepts.
 */
const ALIAS_FAMILIES: readonly (readonly string[])[] = [
  ['deadline', 'deadlines', 'duedate', 'due', 'closing', 'lastdate'],
  ['correction', 'corrections', 'rectification', 'edit', 'editing'],
  ['application', 'applications', 'apply', 'registration', 'register'],
  ['submission', 'submit', 'submitted', 'filing', 'file'],
  ['fee', 'fees', 'payment', 'payments', 'charge', 'charges'],
  ['eligibility', 'eligible', 'qualification', 'qualifications', 'degree', 'degrees', 'diploma'],
  ['experience', 'experienced'],
  ['vacancy', 'vacancies', 'post', 'posts', 'position', 'positions'],
  ['exam', 'examination', 'test'],
  ['admit', 'admission'],
  ['time', 'timing', 'hours', 'hour'],
  ['instruction', 'instructions', 'direction', 'directions', 'procedure'],
  ['extension', 'extended', 'extend'],
  ['revised', 'revision', 'updated', 'amended', 'amendment'],
  ['date', 'dates', 'day'],
];

const ALIAS_TO_CANONICAL = new Map<string, string>();
for (const family of ALIAS_FAMILIES) {
  for (const token of family) ALIAS_TO_CANONICAL.set(token, family[0]);
}

export function canonicalToken(token: string): string {
  return ALIAS_TO_CANONICAL.get(token) ?? (token.endsWith('s') && token.length > 5
    ? token.slice(0, -1) : token);
}

export function canonicalTokens(tokens: readonly string[]): string[] {
  return uniqueTokens(tokens.map(canonicalToken));
}

export const CATEGORY_NAMES: Record<FindingCategory, string> = {
  deadline: 'deadline',
  exam_date: 'examination date',
  correction_window: 'correction window',
  fee: 'fee',
  eligibility: 'eligibility',
  vacancy: 'vacancy',
  time: 'time',
  instruction: 'instruction',
  general: 'general',
};

export const CATEGORY_TERMS: Record<FindingCategory, readonly string[]> = {
  deadline: ['deadline', 'deadlines', 'due', 'last date', 'closing date', 'extension', 'extended'],
  correction_window: [
    'correction window', 'correction period', 'correction deadline',
    'last date for correction', 'duration for correction', 'edit window',
    'editing window', 'rectification window',
  ],
  exam_date: ['exam date', 'exam dates', 'examination date', 'examination dates',
    'test date', 'test dates', 'assessment date', 'assessment dates'],
  fee: ['fee', 'fees', 'payment', 'charge', 'cost', 'amount'],
  eligibility: [
    'eligibility', 'eligible', 'qualification', 'qualifications', 'degree', 'diploma',
    'experience', 'work experience', 'requirements', 'criteria',
    'minimum age', 'maximum age', 'age limit', 'minimum percentage', 'minimum marks',
  ],
  vacancy: [
    'vacancy', 'vacancies', 'number of posts', 'total posts',
    'post available', 'posts available', 'position available', 'positions available',
  ],
  time: ['time', 'timing', 'hours', 'clock', 'am', 'pm'],
  instruction: [
    'instruction', 'instructions', 'procedure', 'how to', 'submit', 'apply',
    'mandatory', 'compulsory', 'required', 'optional', 'prohibited',
    'permitted', 'allowed', 'must', 'shall',
  ],
  general: [],
};

export function containsTerm(normalized: string, term: string): boolean {
  return (` ${normalized} `).includes(` ${term} `);
}

export function quotedExcerpt(text: string, max = 200): string {
  const flat = text.replace(/\s+/gu, ' ').trim();
  if (flat.length <= max) return flat;
  // Avoid slicing a surrogate pair; all UI text is source data and not executed.
  const prefix = Array.from(flat).slice(0, max - 1).join('').trimEnd();
  return `${prefix}…`;
}

export function plural(count: number, singular: string, pluralWord = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : pluralWord}`;
}
