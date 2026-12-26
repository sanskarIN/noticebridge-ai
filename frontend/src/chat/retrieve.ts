import { closingClockEvidence } from './closingClock.ts';
import { canonicalToken, containsTerm } from './language.ts';
import type { ChatIndex, QueryIntent, ScoredFinding } from './types.ts';

const CATEGORY_TOKENS = new Set([
  'deadline', 'exam_date', 'correction_window', 'fee', 'eligibility', 'vacancy', 'time', 'instruction', 'general',
]);
const BROAD_TOKENS = new Set([
  'date', 'amount', 'review', 'change', 'possible', 'confirmed', 'missing', 'old', 'revised',
  'deadline', 'exam', 'examination', 'correction', 'rectification', 'fee', 'eligibility', 'vacancy', 'instruction', 'time',
  'percentage', 'percent', 'age', 'qualification', 'degree', 'diploma', 'experience',
  'count', 'post', 'posts', 'position', 'positions', 'modality',
  'mandatory', 'compulsory', 'required',
  'optional', 'permitted', 'allowed', 'prohibited',
  // Conversational wording and generic policy nouns are not identifying
  // source facts; strict topic matching applies only to substantive names.
  'happen', 'happened', 'say', 'said', 'says', 'vs', 'versus', 'total',
  'condition', 'requirement', 'rule', 'rules', 'much',
  // These qualify a structured eligibility field but usually do not identify
  // a distinct source topic on their own.
  'work', 'professional', 'relevant', 'educational', 'academic',
]);

function inverseDocumentFrequency(count: number, total: number): number {
  return Math.log(1 + (total - count + 0.5) / (count + 0.5));
}

export function rankFindings(index: ChatIndex, query: QueryIntent): ScoredFinding[] {
  const requested = [...new Set(query.important.map(canonicalToken))].filter(token =>
    !query.closingClock || ![query.findingId, 'finding', 'case', 'item', 'hour'].includes(token));
  const specific = requested.filter(token => !BROAD_TOKENS.has(token));
  const result: ScoredFinding[] = [];
  const total = index.entries.length;
  for (const entry of index.entries) {
    const finding = entry.finding;
    if (query.closingClock && query.findingId && finding.id.toLowerCase() !== query.findingId) continue;
    if (query.category && finding.category !== query.category) continue;
    if (query.closingClock && !closingClockEvidence(finding, index.report, query, specific).length) continue;
    if (query.status && finding.status !== query.status) continue;
    const strictStructuredScope =
      query.valueRequested === 'percentage' || query.valueRequested === 'age' ||
      query.valueRequested === 'qualification' || query.valueRequested === 'experience';
    if (strictStructuredScope &&
        !finding.field_changes.some(change => change.kind === query.valueRequested)) continue;
    if (query.requestedRole && !query.comparisonRequested) {
      const evidence = query.requestedRole === 'original' ? finding.original : finding.revised;
      if (!evidence) continue;
    }
    const matched: string[] = [];
    let score = 0;
    for (const token of requested) {
      const weight = entry.weightedTokens.get(token);
      if (!weight) continue;
      matched.push(token);
      const idf = inverseDocumentFrequency(index.documentFrequencies.get(token) ?? 0, total);
      score += idf * weight * 2.2;
    }
    // Do not use parsed-value metadata alone as proof of a named topic. Each
    // role-specific question must have a sufficiently relevant source quote
    // from the requested PDF, not its opposite-side counterpart.
    const specificMatched = Math.max(0, ...entry.sourcePassageTokens
      .filter(source => !query.requestedRole || query.comparisonRequested ||
        source.role === query.requestedRole)
      .map(source => specific.filter(term => source.terms.has(term)).length));
    // A named multi-term topic must occur in one source quotation. Half
    // matches can splice unrelated original/revised requirements together.
    if (specific.length && specificMatched < specific.length) continue;
    if (!matched.length && !query.category && !query.status &&
        query.focus !== 'review' && query.focus !== 'overview') continue;
    if (query.category) score += 2.2;
    if (query.status) score += 1;
    if (query.focus === 'review' &&
        (finding.status === 'possible_change' || finding.status === 'missing_information' ||
         finding.status === 'contradiction')) score += 2;
    if (query.valueRequested && finding.field_changes.some(change => change.kind === query.valueRequested)) {
      score += 1.5;
    }
    if (finding.original && finding.revised && query.comparisonRequested) score += 1.6;
    if (query.requestedRole && (query.requestedRole === 'original' ? finding.original : finding.revised)) {
      score += 1;
    }
    if (query.focus === 'overview') score += 0.5;
    // Exact phrase is a better signal than independent tokens when both exist.
    if (specific.length >= 2) {
      const phrase = specific.join(' ');
      if (entry.normalizedPassages.some(passage => containsTerm(passage, phrase))) score += 3.5;
    }
    // OCR and AI suggestions are review-only. Do not rank them as more reliable
    // simply because of labels or similarity values.
    score /= (1 + 0.015 * Math.max(0, entry.tokens.size - index.averageLength));
    if (score <= 0) continue;
    result.push({ entry, score, matched, specificMatched });
  }
  return result.sort((a, b) => b.score - a.score || a.entry.order - b.entry.order);
}

export function relevantFindings(index: ChatIndex, query: QueryIntent, count: number): ScoredFinding[] {
  const ranking = rankFindings(index, query);
  if (!ranking.length) return [];
  // A very weak runner-up should not be presented alongside a high quality
  // precise match merely to fill the citations quota.
  const minimum = Math.max(0.8, ranking[0].score * (query.isSpecific ? 0.28 : 0.1));
  return ranking.filter(entry => entry.score >= minimum).slice(0, Math.max(0, count));
}

/** For search-noise auditing and QA regression diagnostics. */
export function explainRanking(index: ChatIndex, query: QueryIntent, count = 10) {
  return rankFindings(index, query).slice(0, count).map(item => ({
    findingId: item.entry.finding.id,
    score: Number(item.score.toFixed(3)),
    matched: [...item.matched],
    specificMatched: item.specificMatched,
    status: item.entry.finding.status,
    category: item.entry.finding.category,
  }));
}

export function genericQueryTerm(token: string): boolean {
  return BROAD_TOKENS.has(token) || CATEGORY_TOKENS.has(token);
}
