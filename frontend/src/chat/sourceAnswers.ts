/** Local full-text PDF questions, distinct from comparison-report findings. */
import type { DocumentRole } from '../comparison';
import { parseIntent } from './intent.ts';
import { canonicalTokens, importantTokens, normalizeText, plural, quotedExcerpt, splitTokens } from './language.ts';
import type { BrowserSourceIndex, PagePassage } from './pdfText.ts';
import { tokensForPassage } from './pdfText.ts';
import type { QueryIntent } from './types';

export type FullTextCitation = {
  role: DocumentRole;
  filename: string;
  page: number;
  text: string;
  source: 'browser_text_layer';
};
export type FullTextAnswer = {
  heading: string;
  sentences: readonly string[];
  citations: readonly FullTextCitation[];
  status: 'sources_found' | 'not_found' | 'incomplete';
  warning: string;
};

type PassageEntry = {
  passage: PagePassage;
  tokens: ReadonlySet<string>;
  length: number;
  order: number;
};

export type FullTextIndex = {
  source: BrowserSourceIndex;
  entries: readonly PassageEntry[];
  documentFrequency: ReadonlyMap<string, number>;
  averageLength: number;
};

const COMMON_QUERY = new Set([
  'date', 'amount', 'fee', 'deadline', 'eligibility', 'time', 'instruction',
  'change', 'revised', 'original', 'find', 'where', 'which',
]);

type FeeScope = 'application' | 'exam' | 'admission' | 'late' | 'late application';

// Match a contiguous fee label, not a pair of words found independently.
// Longest alternatives keep a late application fee separate from the base fee.
const FEE_LABEL = /\b(late (?:application|registration)|application|registration|exam(?:ination)?|admission|late) (?:processing )?(?:fees?|charges?)\b/gu;

function feeScopes(text: string): Set<FeeScope> {
  const scopes = new Set<FeeScope>();
  for (const match of text.matchAll(FEE_LABEL)) {
    const label = match[1];
    if (label === 'registration') scopes.add('application');
    else if (label === 'examination') scopes.add('exam');
    else if (label === 'late registration') scopes.add('late application');
    else if (label === 'application' || label === 'exam' || label === 'admission' ||
        label === 'late' || label === 'late application') scopes.add(label);
  }
  return scopes;
}

function comparisonFeeScope(intent: QueryIntent): FeeScope | null {
  if (!intent.comparisonRequested || intent.requestedRole) return null;
  const scopes = feeScopes(intent.normalized);
  return scopes.size === 1 ? (scopes.values().next().value ?? null) : null;
}

export function buildFullTextIndex(source: BrowserSourceIndex): FullTextIndex {
  const entries: PassageEntry[] = [];
  const frequency = new Map<string, number>();
  for (const passage of source.passages) {
    if (!passage.text.trim() || passage.text.length > 1000) continue;
    const tokens = tokensForPassage(passage);
    entries.push({ passage, tokens, length: tokens.size, order: entries.length });
    for (const token of tokens) frequency.set(token, (frequency.get(token) ?? 0) + 1);
  }
  const averageLength = entries.length ? entries.reduce((sum, entry) => sum + entry.length, 0) /
    entries.length : 0;
  return { source, entries, documentFrequency: frequency, averageLength };
}

function tokenWeights(index: FullTextIndex, intent: QueryIntent): Array<[string, number]> {
  const tokens = canonicalTokens(importantTokens(splitTokens(intent.normalized)));
  return tokens.map(token => [
    token, Math.log(1 + (index.entries.length - (index.documentFrequency.get(token) ?? 0) + 0.5) /
      ((index.documentFrequency.get(token) ?? 0) + 0.5)),
  ]);
}

function findBestPassages(index: FullTextIndex, intent: QueryIntent, count: number,
  feeScope: FeeScope | null): PagePassage[] {
  const weights = tokenWeights(index, intent);
  const specific = weights.filter(([token]) => !COMMON_QUERY.has(token));
  const candidates: Array<{ entry: PassageEntry; score: number }> = [];
  for (const entry of index.entries) {
    if (intent.requestedRole && !intent.comparisonRequested &&
        entry.passage.role !== intent.requestedRole) continue;
    if (feeScope && (!entry.tokens.has('fee') ||
        !feeScopes(normalizeText(entry.passage.text)).has(feeScope))) continue;
    let score = 0;
    let specificMatches = 0;
    for (const [token, weight] of weights) {
      if (!entry.tokens.has(token)) continue;
      score += weight;
      if (specific.some(([candidate]) => candidate === token)) specificMatches += 1;
    }
    if (!score || (specific.length > 0 && specificMatches === 0)) continue;
    if (specific.length >= 2 && specificMatches < Math.ceil(specific.length / 2)) continue;
    score /= (1 + 0.02 * Math.max(0, entry.length - index.averageLength));
    candidates.push({ entry, score });
  }
  candidates.sort((a, b) => b.score - a.score || a.entry.order - b.entry.order);
  if (!candidates.length) return [];
  const bestScore = candidates[0].score;
  const minScore = Math.max(0.5, bestScore * (specific.length ? .3 : .15));
  const seen = new Set<string>();
  const needsBoth = intent.comparisonRequested && !intent.requestedRole;
  const roleCounts = { original: 0, revised: 0 };
  const selected: typeof candidates = [];
  for (const item of candidates) {
    if (item.score < minScore) break;
    const passage = item.entry.passage;
    if (needsBoth && roleCounts[passage.role] >= 3) continue;
    const { role, page, text } = passageCitation(passage);
    const key = `${role}:${page}:${text}`;
    if (seen.has(key)) continue;
    seen.add(key);
    selected.push(item);
    roleCounts[role] += 1;
    if (!needsBoth && selected.length >= count) break;
    if (needsBoth && roleCounts.original === 3 && roleCounts.revised === 3) break;
  }
  if (needsBoth && count >= 2 && roleCounts.original && roleCounts.revised) {
    // A tight citation limit must not let one role crowd out the other.
    const required = new Set([
      selected.find(item => item.entry.passage.role === 'original'),
      selected.find(item => item.entry.passage.role === 'revised'),
    ]);
    for (const item of selected) {
      if (required.size >= count) break;
      required.add(item);
    }
    return selected.filter(item => required.has(item)).map(item => item.entry.passage);
  }
  return selected.slice(0, count).map(item => item.entry.passage);
}

function passageCitation(passage: PagePassage): FullTextCitation {
  return {
    role: passage.role, filename: passage.filename,
    page: passage.page, text: quotedExcerpt(passage.text, 400),
    source: 'browser_text_layer',
  };
}

const DISCLAIMER = 'Browser-extracted text is not a certified quotation or interpretation. Text order in multi-column tables may be ambiguous. Check the original PDF page and issuer; scanned images need OCR or visual review.';

export function answerFromFullText(index: FullTextIndex, question: string, count = 6): FullTextAnswer {
  if (question.trim().length < 2 || question.trim().length > 500) {
    return {
      heading: 'Enter a question about source text',
      sentences: ['Use a question between 2 and 500 characters.'],
      citations: [], status: 'not_found', warning: DISCLAIMER,
    };
  }
  const intent = parseIntent(question);
  if (intent.focus === 'authority') {
    return {
      heading: 'Official publication verification',
      sentences: ['A PDF text layer does not establish authenticity. Check the issuer’s official publication and later amendments.'],
      citations: [], status: 'incomplete', warning: DISCLAIMER,
    };
  }
  const feeScope = comparisonFeeScope(intent);
  const sourcePassages = findBestPassages(index, intent, Math.max(1, Math.min(10, count)), feeScope);
  if (!sourcePassages.length) {
    return {
      heading: 'No matching source passage',
      sentences: ['The local PDF text layer did not yield a passage matching this question. This does not prove the statement is absent.'],
      citations: [], status: 'not_found', warning: DISCLAIMER,
    };
  }
  const citations = sourcePassages.map(passageCitation);
  const usedRoles = new Set(citations.map(citation => citation.role));
  const bothNeeded = intent.comparisonRequested && !intent.requestedRole;
  const oneSided = bothNeeded && usedRoles.size < 2;
  const limited = index.source.limited || index.source.documents.some(document =>
    document.pagesWithoutText.length > 0);
  const sentences = [
    `Found ${plural(citations.length, 'matching passage')} in the local PDF text layers. The quotations below are source excerpts, not a generated interpretation or official answer.`,
  ];
  if (oneSided) {
    sentences.push('Matching excerpts are shown from only one document. Do not assume the other document lacks this rule or that the rule changed.');
  }
  if (feeScope && !oneSided) {
    sentences.push('Matching fee excerpts do not establish which amount applies. Verify applicant category, dates, and the controlling notice.');
  }
  if (limited) sentences.push('Some source text is unavailable or indexing was limited. This search is not exhaustive.');
  return {
    heading: 'Matching PDF text passages', sentences, citations,
    status: limited || oneSided ? 'incomplete' : 'sources_found', warning: DISCLAIMER,
  };
}

/** Exporting these quotations never includes the full uploaded PDF byte arrays. */
export function exportableFullTextAnswer(answer: FullTextAnswer): Record<string, unknown> {
  return {
    heading: answer.heading, status: answer.status,
    sentences: answer.sentences, citations: answer.citations, warning: answer.warning,
  };
}
