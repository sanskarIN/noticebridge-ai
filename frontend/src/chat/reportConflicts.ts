/** Same-document date conflicts must never be trimmed to a single quotation. */
import type { Evidence, Finding } from '../comparison';
import { sourceEvidence } from './index.ts';
import { canonicalTokens, normalizeText, splitTokens } from './language.ts';
import { genericQueryTerm } from './retrieve.ts';
import type { ChatAnswer, ChatIndex, QueryIntent, SourceCitation } from './types';
import { MAX_CITATION_LENGTH } from './types.ts';

function identicalSource(first: Evidence, second: Evidence): boolean {
  return first.document_id === second.document_id && first.filename === second.filename &&
    first.page === second.page && first.text === second.text &&
    first.bbox.every((value, i) => value === second.bbox[i]);
}

const DATE_CATEGORIES = new Set<Finding['category']>(['deadline', 'exam_date', 'correction_window']);

type Limits = { maxFindings: number; maxCitations: number };
type BuildCitation = (findingId: string, source: Evidence, ordinal: number) => SourceCitation;

function bothAtSameSource(sources: readonly Evidence[]): sources is readonly [Evidence, Evidence] {
  if (sources.length !== 2) return false;
  const [first, second] = sources;
  return first.extraction_method === 'native' && second.extraction_method === 'native' &&
    first.document_id === second.document_id && first.filename === second.filename &&
    first.page === second.page && first.text.length <= MAX_CITATION_LENGTH &&
    second.text.length <= MAX_CITATION_LENGTH && normalizeText(first.text) !== normalizeText(second.text);
}

/**
 * Report matching bypass for an explicit date conflict. The comparator stores
 * the pair as supporting evidence, not original/revised match anchors, so
 * ordinary role filtering or citation deduplication can lose the finding.
 */
export function answerReportDateConflict(index: ChatIndex, query: QueryIntent, limits: Limits,
  buildCitation: BuildCitation, limitation: string, explicitFinding?: Finding): ChatAnswer | null {
  if (!query.closingClock && query.valueRequested && query.valueRequested !== 'date') return null;
  const statusAllowed = !query.status || query.status === 'contradiction';
  if (!explicitFinding && (!statusAllowed ||
      (query.category ? !DATE_CATEGORIES.has(query.category) : query.status !== 'contradiction'))) return null;

  const role = query.requestedRole && !query.comparisonRequested ? query.requestedRole : null;
  const clockFinding = query.closingClock && query.findingId
    ? index.entries.find(entry => entry.finding.id.toLowerCase() === query.findingId)?.finding : undefined;
  if (query.closingClock && query.findingId && !clockFinding) return null;
  const specific = explicitFinding ? [] : query.important.filter(term => !genericQueryTerm(term) &&
    (!query.closingClock || ![query.findingId, 'finding', 'case', 'item', 'hour'].includes(term)));
  const supportsTopic = (source: Evidence) => {
    const tokens = new Set(canonicalTokens(splitTokens(source.text)));
    return specific.every(term => tokens.has(term));
  };
  const candidates = (explicitFinding ? [explicitFinding] : index.entries.map(entry => entry.finding))
    .filter(finding => finding.status === 'contradiction' && DATE_CATEGORIES.has(finding.category) &&
      (explicitFinding || !query.category || finding.category === query.category))
    .flatMap(finding => {
      const sources = sourceEvidence(finding, index.report).filter(source => !role || source.document_id === role);
      if (!explicitFinding && (!sources.length || !sources.some(supportsTopic))) return [];
      if (query.closingClock && (!bothAtSameSource(sources) ||
        (clockFinding && clockFinding.id !== finding.id &&
          !sources.some(source => sourceEvidence(clockFinding, index.report)
            .some(anchor => identicalSource(anchor, source)))))) return [];
      // A finding-by-ID asked about the opposite PDF is explicitly unknown.
      return [{ finding, sources }];
    });
  if (!candidates.length) return null;
  if (query.closingClock) return {
    kind: 'no_evidence', heading: 'Conflicting dates need review', certainty: 'not_found',
    paragraphs: ['The report records conflicting dates for the requested cutoff. No closing time or date was selected. Review the source pages.'],
    bullets: [], citations: [], findingIds: [], limitation, inspectedFindings: candidates.length,
  };

  const incomplete = candidates.length > limits.maxFindings || 2 * candidates.length > limits.maxCitations ||
    candidates.some(({ sources }) => !bothAtSameSource(sources) || !sources.every(supportsTopic));
  if (incomplete) return {
    kind: 'no_evidence', heading: 'Conflicting dates need review', certainty: 'not_found',
    paragraphs: ['The comparison records a date conflict, but the relevant pair of source quotations cannot be shown together here. No date was selected.'],
    bullets: [], citations: [], findingIds: [], limitation, inspectedFindings: candidates.length,
  };

  const answer: ChatAnswer = {
    kind: 'findings', heading: 'Conflicting dates need review', certainty: 'report_finding',
    paragraphs: [query.comparisonRequested
      ? 'The comparison records conflicting dates within one or more source PDFs. Review both quotations in each pair before comparing dates across notices. No date was selected.'
      : 'The comparison records conflicting dates in the source evidence below. Read both quotations together. No date was selected.'],
    bullets: [], citations: [], findingIds: [], limitation, inspectedFindings: candidates.length,
  };
  if (index.limited) answer.paragraphs.push('Some findings were outside the browser search limit.');
  for (const { finding, sources } of candidates) {
    const source = sources[0];
    const label = source.document_id === 'original' ? 'Original' : 'Revised';
    answer.findingIds.push(finding.id);
    answer.bullets.push(label + ' PDF, page ' + source.page + ': read both date quotations for finding ' + finding.id + '.');
    for (const evidence of sources) {
      answer.citations.push(buildCitation(finding.id, evidence, answer.citations.length + 1));
    }
  }
  return answer;
}
