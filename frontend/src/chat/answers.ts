import { closingClockEvidence } from './closingClock.ts';
import { answerReportDateConflict } from './reportConflicts.ts';
/**
 * Grounded, extractive responses over an existing NoticeBridge comparison report.
 *
 * This is deliberately NOT a general-purpose LLM chat endpoint. A report does
 * not contain unchanged PDF passages, and finding evidence has not been
 * independently authenticated against issuer websites. The engine cannot
 * answer questions for which it has no citations and does not infer that a
 * possible match proves a factual change.
 */
import type { Evidence, Finding, FindingCategory, Report, ValueChange } from '../comparison';
import { sourceEvidence, validEvidence } from './index.ts';
import { actionQueueSummary } from './actionPlan.ts';
import { parseIntent } from './intent.ts';
import { canonicalTokens, plural, quotedExcerpt, splitTokens } from './language.ts';
import { genericQueryTerm, relevantFindings } from './retrieve.ts';
import type {
  AnswerOptions, ChatAnswer, ChatIndex, CitationMode, QueryIntent, ScoredFinding, SourceCitation,
} from './types.ts';
import { MAX_ANSWER_FINDINGS, MAX_CITATIONS, MAX_CITATION_LENGTH, MAX_QUESTION_LENGTH } from './types.ts';

const VERIFY_NOTICE = 'These are passages from a comparison report, not a verified official notice. Check the cited PDF pages and the issuing organization before acting.';
const ABSENCE_NOTICE = 'The report contains differences and unmatched statements, not the full unchanged text of either PDF. That does not mean the PDFs omit the information.';

const CATEGORY_LABEL: Record<FindingCategory, string> = {
  deadline: 'deadline', exam_date: 'examination date', correction_window: 'correction window',
  eligibility: 'eligibility', fee: 'fee', vacancy: 'vacancy', time: 'time',
  instruction: 'instruction', general: 'general',
};

const STATUS_LABEL: Record<Finding['status'], string> = {
  confirmed_change: 'Matched text difference',
  possible_change: 'Possible change requiring review',
  contradiction: 'Potentially conflicting information',
  missing_information: 'Unmatched statement',
};

function base(kind: ChatAnswer['kind'], heading: string): ChatAnswer {
  return {
    kind, heading, certainty: 'limited', paragraphs: [], bullets: [], citations: [],
    findingIds: [], limitation: VERIFY_NOTICE, inspectedFindings: 0,
  };
}

function deduplicate<T>(values: readonly T[]): T[] {
  return [...new Set(values)];
}

function finiteNumber(value: number): string {
  return Number.isFinite(value) ? value.toLocaleString('en-US') : 'unknown';
}

export function coverageAnswer(report: Report): ChatAnswer {
  const answer = base('coverage', 'Document text coverage');
  const emptyDocuments = report.documents.filter(document => !document.has_extractable_text);
  const uncovered = report.documents.reduce((count, document) => count + document.pages_without_text.length, 0);
  const unchecked = report.documents.reduce((count, document) =>
    count + (document.pages_with_unchecked_images?.length ?? 0), 0);
  const scanned = report.documents.reduce((count, document) => count + document.ocr_page_count, 0);
  const total = report.documents.reduce((count, document) => count + document.page_count, 0);
  answer.paragraphs.push(`The comparison reports ${plural(total, 'PDF page')} across ${plural(report.documents.length, 'document')}. Text coverage is marked “${report.text_coverage.replace(/_/gu, ' ')}”.`);
  for (const document of report.documents) {
    const role = document.id === 'original' ? 'Original' : 'Revised';
    const empty = document.pages_without_text.length ?
      `No text on ${plural(document.pages_without_text.length, 'page')} (${document.pages_without_text.join(', ')}).` :
      'No fully text-empty pages were recorded.';
    const images = (document.pages_with_unchecked_images?.length ?? 0) > 0
      ? ` Pages with unchecked images: ${document.pages_with_unchecked_images?.join(', ')}.` : '';
    answer.bullets.push(`${role} (${document.filename}): ${document.pages_with_text}/${document.page_count} pages contain extracted text; ${plural(document.ocr_page_count, 'page')} used OCR. ${empty}${images}`);
  }
  if (emptyDocuments.length) answer.paragraphs.push('At least one PDF has no extractable text. The report cannot establish comprehensive changes.');
  if (uncovered) answer.paragraphs.push(`${plural(uncovered, 'page')} had no extractable text. Consider selective OCR and inspect the original pages.`);
  if (scanned) answer.paragraphs.push(`OCR was used on ${plural(scanned, 'page')}; machine-transcribed text needs manual checking.`);
  if (unchecked) answer.paragraphs.push(`${plural(unchecked, 'page')} with extracted text also contains image content that may not have been checked.`);
  if (report.fuzzy_matching_limited) answer.paragraphs.push('The matching budget was reached, so some possible matches were not evaluated.');
  answer.paragraphs.push('Even “all pages have text” cannot prove that visual tables, images, annotations, or every instruction were captured.');
  answer.limitation = ABSENCE_NOTICE;
  return answer;
}

export function authorityAnswer(report: Report): ChatAnswer {
  const answer = base('authority', 'Official source verification');
  const selfCertified = report.findings.filter(finding => finding.authority_verified);
  answer.paragraphs.push('The comparison engine does not establish which PDF is official or newer. File order and matching text are not proof of legal or institutional authority.');
  answer.paragraphs.push('Open the cited PDF page, then cross-check the notice, date, issuer domain and any later amendments on the issuing organization’s official publication channel.');
  if (selfCertified.length) {
    answer.paragraphs.push(`${plural(selfCertified.length, 'finding')} in this report has an authority flag. The client cannot independently validate that flag or authenticate the uploaded files.`);
  }
  answer.limitation = report.verification_policy || VERIFY_NOTICE;
  return answer;
}

/** A review plan is a list of source checks, never advice to comply with an unverified rule. */
export function nextStepsAnswer(report: Report, reviewed: ReadonlySet<string> = new Set()): ChatAnswer {
  const answer = base('review', 'Source checks to perform next');
  const summary = actionQueueSummary(report, reviewed);
  answer.paragraphs.push(`The comparison contains ${plural(summary.recorded, 'human-review checklist entry', 'human-review checklist entries')}; ${plural(summary.pending, 'source-backed task')} can be listed for review. This does not establish which notice is authentic or legally applicable.`);
  if (!summary.pending) {
    answer.paragraphs.push('No source-backed checklist tasks were available or remained unchecked. Inspect the complete findings and document coverage manually; the absence of pending tasks does not prove verification is complete or establish official authority.');
  } else {
    const displayed = summary.tasks.slice(0, 5);
    answer.certainty = 'report_finding';
    answer.inspectedFindings = displayed.length;
    answer.findingIds = displayed.map(task => task.findingId);
    const findingsById = new Map(report.findings.map(finding => [finding.id, finding]));
    const seen = new Set<string>();
    for (const task of displayed) {
      const finding = findingsById.get(task.findingId);
      if (!finding) continue;
      for (const evidence of sourceEvidence(finding, report)) {
        const key = `${evidence.document_id}:${evidence.page}:${evidence.text}`;
        if (seen.has(key)) continue;
        seen.add(key);
        answer.citations.push(citationFor(task.findingId, evidence, answer.citations.length + 1));
        if (answer.citations.length >= MAX_CITATIONS) break;
      }
      if (answer.citations.length >= MAX_CITATIONS) break;
    }
    answer.bullets.push(...displayed.map((task, index) => {
      const pages = task.sourcePages.slice(0, 3).map(source =>
        `${source.role} PDF page ${source.page}`).join(', ');
      return `${index + 1}. ${task.task} (finding ${task.findingId}; ${pages}; ${task.reasons[0]}).`;
    }));
    if (summary.pending > displayed.length) {
      answer.paragraphs.push(`${plural(summary.pending - displayed.length, 'additional task')} appear in the complete review checklist.`);
    }
    answer.paragraphs.push('Open each source PDF page, compare its printed context, check the issuer and later amendments, then mark the corresponding item reviewed only after personally checking it.');
  }
  if (summary.hasUnindexedTasks) answer.paragraphs.push('The local review queue was capped; check the main findings list for additional checklist entries.');
  if (report.text_coverage !== 'all_pages_have_text') {
    answer.paragraphs.push('Review scanned or uncovered pages before treating the comparison as complete.');
  }
  answer.limitation = VERIFY_NOTICE;
  return answer;
}

export function helpAnswer(): ChatAnswer {
  const answer = base('help', 'Questions this workbench can answer');
  answer.paragraphs.push('Ask about recorded deadline, examination-date, correction-window, fee, eligibility, vacancy, time, or instruction changes; unmatched text; possible changes needing review; or PDF text coverage.');
  answer.bullets = [
    'Which application deadlines changed?',
    'Did the correction window change?',
    'What is different about the fee?',
    'Did the vacancy count change?',
    'Show possible changes requiring human review.',
    'Which pages need OCR or visual checking?',
    'Can I treat these findings as official?',
  ];
  answer.paragraphs.push('Answers are constructed locally from the existing comparison report. This is not generative AI, and no question or document content is sent to a chat service.');
  answer.limitation = ABSENCE_NOTICE;
  return answer;
}


export function reviewAnswer(report: Report): ChatAnswer {
  const answer = base('overview', 'Findings requiring review');
  const pending = report.findings.filter(finding =>
    finding.status !== 'confirmed_change' || finding.match_method !== 'deterministic' ||
    finding.field_changes.some(change => change.outcome === 'uncertain') ||
    [finding.original, finding.revised, ...finding.supporting_evidence].some(
      evidence => evidence?.extraction_method === 'ocr'));
  const categories = new Map<FindingCategory, number>();
  for (const finding of pending) {
    categories.set(finding.category, (categories.get(finding.category) ?? 0) + 1);
  }
  answer.paragraphs.push(`${plural(pending.length, 'finding')} have an uncertainty, unmatched passage, OCR transcription, or an unverified pairing signal.`);
  if (categories.size) {
    answer.bullets.push(`Review topics: ${[...categories].map(([category, count]) =>
      `${category} (${count})`).join(', ')}.`);
  }
  answer.paragraphs.push('Use the review findings panel to inspect both source quotations, select the corresponding page, and mark each checklist item after human review. A checked box is not proof of official authority.');
  if (report.text_coverage !== 'all_pages_have_text') answer.paragraphs.push('Some pages may have no extracted text; review the document-coverage section as well.');
  answer.limitation = VERIFY_NOTICE;
  return answer;
}

export function overviewAnswer(report: Report, limited = false, omitted = 0): ChatAnswer {
  const answer = base('overview', 'Comparison summary');
  const statuses: Record<Finding['status'], number> = {
    confirmed_change: 0, possible_change: 0, contradiction: 0, missing_information: 0,
  };
  const categories: Record<FindingCategory, number> = {
    deadline: 0, exam_date: 0, correction_window: 0, eligibility: 0, fee: 0, vacancy: 0, time: 0, instruction: 0, general: 0,
  };
  for (const finding of report.findings) {
    statuses[finding.status] += 1;
    categories[finding.category] += 1;
  }
  answer.paragraphs.push(`The report contains ${plural(report.findings.length, 'finding')}: ${plural(statuses.confirmed_change, 'matched text difference')}, ${plural(statuses.possible_change, 'possible change')}, ${plural(statuses.contradiction, 'potential contradiction')} and ${plural(statuses.missing_information, 'unmatched statement')}.`);
  const nonemptyCategories = Object.entries(categories)
    .filter(([, count]) => count > 0).sort((a, b) => b[1] - a[1]);
  if (nonemptyCategories.length) answer.bullets.push(`Topics recorded: ${nonemptyCategories.map(([name, count]) => `${name} (${count})`).join(', ')}.`);
  if (!report.findings.length) {
    answer.paragraphs.push('No finding was recorded. This does not prove the PDFs are equivalent or fully readable.');
  }
  if (report.text_coverage !== 'all_pages_have_text') {
    answer.paragraphs.push('Text coverage is incomplete or inconclusive. Inspect empty and scanned PDF pages before relying on the summary.');
  }
  if (report.semantic_assistance === 'proposals_added') {
    answer.paragraphs.push('Some possible pairings were suggested by local AI; these are not evidence of a confirmed factual change.');
  }
  if (limited) answer.paragraphs.push(`${plural(omitted, 'finding')} omitted from the interactive search index due to its browser performance cap.`);
  answer.limitation = VERIFY_NOTICE;
  return answer;
}

function questionIsHelp(intent: QueryIntent): boolean {
  return /^(help|how to use|what can i ask|what can you answer)(\s|$)/u.test(intent.normalized);
}

function questionIsCount(intent: QueryIntent): boolean {
  return /\b(how many|number of|count of|total (?:number of )?(?:findings|changes|cases|items))\b/u
    .test(intent.normalized);
}

function summarizeFieldChanges(finding: Finding, intent: QueryIntent): string[] {
  const fieldChanges = finding.field_changes.filter(change =>
    !intent.valueRequested || change.kind === intent.valueRequested);
  return fieldChanges.slice(0, 3).map(change => {
    const source = {
      date: 'date',
      time: 'time',
      amount: 'amount',
      percentage: 'percentage',
      age: 'age',
      count: 'vacancy count',
      qualification: 'educational qualification',
      experience: 'experience requirement',
      modality: 'instruction modality',
    }[change.kind];
    const outcome = change.outcome === 'changed' ? '' : change.outcome === 'same_value'
      ? ' (same value as read from the text)' : ' (uncertain interpretation; check the format in the PDFs)';
    return `${source}: “${quotedExcerpt(change.original.raw, 75)}” → “${quotedExcerpt(change.revised.raw, 75)}”${outcome}.`;
  });
}

function citationFor(findingId: string, evidence: Evidence, number: number): SourceCitation {
  return {
    id: `${findingId}-${evidence.document_id}-p${evidence.page}-${number}`,
    findingId, documentId: evidence.document_id, filename: evidence.filename,
    page: evidence.page, text: quotedExcerpt(evidence.text, MAX_CITATION_LENGTH),
    method: evidence.extraction_method, evidence,
  };
}

function sourcesFor(finding: Finding, report: Report, mode: CitationMode): Evidence[] {
  const evidence = sourceEvidence(finding, report);
  if (mode === 'all' || mode === 'both') return evidence;
  return evidence.filter(source => source.document_id === mode);
}

function languageForStatus(finding: Finding): string {
  if (finding.match_method === 'semantic_proposal') {
    return 'Possible local-AI pairing (not independently verified)';
  }
  if (finding.match_method === 'explicit_amendment') {
    return 'Explicit amendment wording; mapping still requires review';
  }
  return STATUS_LABEL[finding.status];
}

function validFindingSides(finding: Finding, report: Report) {
  return {
    original: finding.original?.document_id === 'original' && validEvidence(finding.original, report)
      ? finding.original : null,
    revised: finding.revised?.document_id === 'revised' && validEvidence(finding.revised, report)
      ? finding.revised : null,
  };
}

function citablePair(finding: Finding, report: Report): [Evidence, Evidence] | null {
  const { original, revised } = validFindingSides(finding, report);
  return original && revised ? [original, revised] : null;
}

function entryDescription(finding: Finding, intent: QueryIntent, report: Report): string {
  const topic = CATEGORY_LABEL[finding.category];
  const { original, revised } = validFindingSides(finding, report);
  let description = `${original && revised ? languageForStatus(finding) : 'Partial source evidence'} · ${topic} · finding ${finding.id}.`;
  if (original && revised) {
    const values = summarizeFieldChanges(finding, intent);
    if (values.length) {
      description = `${values.join(' ')} ${description}`;
    } else if (intent.requestedRole === 'original' && !intent.comparisonRequested) {
      description += ` Original passage: “${quotedExcerpt(original.text, 130)}”.`;
    } else if (intent.requestedRole === 'revised' && !intent.comparisonRequested) {
      description += ` Revised passage: “${quotedExcerpt(revised.text, 130)}”.`;
    } else {
      description += ` Original: “${quotedExcerpt(original.text, 110)}”; revised: “${quotedExcerpt(revised.text, 110)}”.`;
    }
  } else if (original && intent.requestedRole !== 'revised') {
    description += ` Only the original-side statement is recorded: “${quotedExcerpt(original.text, 190)}”. Its absence from matched revised passages does not prove cancellation.`;
  } else if (revised && intent.requestedRole !== 'original') {
    description += ` Only the revised-side statement is recorded: “${quotedExcerpt(revised.text, 190)}”. This does not establish that a new rule was officially introduced.`;
  }
  const sources = sourceEvidence(finding, report);
  if (sources.some(source => source.extraction_method === 'ocr')) {
    description += ' Machine OCR is present; confirm transcription on the PDF.';
  }
  return description;
}

function scopedEntryDescription(finding: Finding, citation: SourceCitation, report: Report): string {
  const role = citation.documentId === 'original' ? 'Original' : 'Revised';
  const topic = CATEGORY_LABEL[finding.category];
  const checkOcr = citation.method === 'ocr' ? ' Machine OCR must be checked visually on the PDF.' : '';
  const label = citablePair(finding, report) ? languageForStatus(finding) : 'Partial source evidence';
  const unmatched = !finding.revised && citation.documentId === 'original' ? ' The unmatched passage does not prove cancellation.' : '';
  return `${label} · ${topic} · finding ${finding.id}. ${role} passage: “${quotedExcerpt(citation.evidence.text, 190)}”.${checkOcr}${unmatched}`;
}

/** Exact ID lookup supports reviewers referencing the existing findings list. */
export function findingByIdAnswer(index: ChatIndex, query: QueryIntent, maxCitations = MAX_CITATIONS): ChatAnswer {
  const id = query.findingId;
  const match = id && index.entries.find(entry => entry.finding.id.toLowerCase() === id);
  if (!match) {
    const answer = base('no_evidence', 'Finding ID not available');
    answer.certainty = 'not_found';
    answer.paragraphs.push(`The interactive evidence index has no source-backed finding for ID ${id ?? '(unspecified)'}.`);
    if (index.limited) answer.paragraphs.push(`${plural(index.omittedFindings, 'finding')} were omitted due to the local search cap. Check the full findings list.`);
    answer.limitation = ABSENCE_NOTICE;
    return answer;
  }
  const finding = match.finding;
  const pair = citablePair(finding, index.report);
  const limit = Math.max(1, Math.min(16, maxCitations));
  const conflict = answerReportDateConflict(index, query, { maxFindings: 1, maxCitations: limit },
    citationFor, VERIFY_NOTICE, finding);
  if (conflict) return conflict;
  const paired = requestsPairedCitations(query);
  if (paired && (!pair || !(limit >= 2))) {
    return comparisonFallback(index, query, limit);
  }
  const answer = base('findings', `Finding ${finding.id}`);
  answer.certainty = 'report_finding';
  answer.inspectedFindings = 1;
  answer.findingIds = [finding.id];
  answer.paragraphs.push(`${citablePair(finding, index.report) ? STATUS_LABEL[finding.status] : 'Partial source evidence'} · ${CATEGORY_LABEL[finding.category]}. The recorded match method is “${finding.match_method}”; its label is not proof of official authority.`);

  const sources = paired && pair ? [...pair, ...(finding.category === 'deadline'
    ? sourceEvidence(finding, index.report).filter(evidence => !pair.includes(evidence)) : [])]
    : sourcesFor(finding, index.report, query.comparisonRequested ? 'both' : query.requestedRole ?? 'both');
  if (paired && sources.length > limit) return comparisonFallback(index, query, limit);
  answer.citations = sources.slice(0, limit)
    .map((source, order) => citationFor(finding.id, source, order + 1));
  if (query.requestedRole && !query.comparisonRequested && answer.citations[0]) {
    answer.bullets.push(scopedEntryDescription(finding, answer.citations[0], index.report));
  } else if (answer.citations.length) {
    answer.bullets.push(entryDescription(finding, query, index.report));
  }

  if (!answer.citations.length) {
    answer.certainty = 'not_found';
    answer.bullets = [];
    answer.paragraphs = ['That role has no citable passage for this finding; absence of a match does not prove absence of a rule.'];
    answer.limitation = ABSENCE_NOTICE;
    return answer;
  }
  if (!citablePair(finding, index.report)) {
    answer.paragraphs.push('One side has no matched passage in this report; this does not establish cancellation or introduction.');
  }
  answer.limitation = VERIFY_NOTICE;
  return answer;
}

function failureAnswer(index: ChatIndex, query: QueryIntent): ChatAnswer {
  const answer = base('no_evidence', 'This comparison does not answer that');
  answer.certainty = 'not_found';
  answer.paragraphs = [
    `I could not locate a relevant recorded finding for “${quotedExcerpt(query.raw, 110)}”.`,
    ABSENCE_NOTICE,
  ];
  if (index.report.text_coverage !== 'all_pages_have_text') {
    answer.paragraphs.push('Some source pages were not fully readable; inspect coverage and consider targeted OCR.');
  }
  if (index.limited) {
    answer.paragraphs.push(`${plural(index.omittedFindings, 'finding')} were not searchable because the report exceeded the browser indexing budget.`);
  }
  answer.limitation = 'No citation supports a factual answer to this question. This is an abstention, not a negative conclusion.';
  return answer;
}

const COUNT_PROMPT_TERMS = new Set([
  'many', 'number', 'count', 'total', 'case', 'cases', 'item', 'items', 'recorded',
]);
const COUNT_BROAD_TERMS = new Set([
  'deadline', 'exam', 'examination', 'correction', 'rectification', 'fee', 'eligibility', 'vacancy', 'time', 'instruction', 'general', 'date',
  'amount', 'percentage', 'percent', 'age', 'qualification', 'degree', 'diploma', 'experience',
  'count', 'post', 'posts', 'position', 'positions', 'modality', 'mandatory', 'compulsory',
  'required', 'optional', 'permitted', 'allowed', 'prohibited', 'review', 'possible', 'confirmed', 'missing', 'unmatched', 'statement',
  'contradiction', 'conflicting', 'information', 'change', 'old', 'revised',
]);

function countAnswer(index: ChatIndex, query: QueryIntent, maxCitations = MAX_CITATIONS): ChatAnswer {
  // The generic report-wide count is valid only for broad category/status
  // questions. Identifiable events or a requested PDF role require actual
  // evidence in the bounded local index, not a count of unrelated findings.
  const specific = query.important.filter(token =>
    !COUNT_PROMPT_TERMS.has(token) && !COUNT_BROAD_TERMS.has(token));
  const role = query.requestedRole && !query.comparisonRequested ? query.requestedRole : null;
  const strictStructuredScope =
    query.valueRequested === 'percentage' || query.valueRequested === 'age' ||
    query.valueRequested === 'qualification' || query.valueRequested === 'experience';
  const valueMatches = (finding: Finding) =>
    !strictStructuredScope ||
    finding.field_changes.some(change => change.kind === query.valueRequested);
  const scoped = specific.length > 0 || role !== null;
  if (!scoped) {
    const matching = index.report.findings.filter(finding =>
      (!query.category || finding.category === query.category) &&
      (!query.status || finding.status === query.status) &&
      valueMatches(finding));
    const label = query.category ?? 'all categories';
    const answer = base('overview', 'Recorded finding count');
    answer.paragraphs.push(`${plural(matching.length, 'finding')} in the report for ${label}${query.status ? ` with status “${STATUS_LABEL[query.status]}”` : ''}.`);
    answer.paragraphs.push('This counts report entries, not distinct real-world rules or externally verified events.');
    return answer;
  }

  const matching = index.entries.filter(entry =>
    (!query.category || entry.finding.category === query.category) &&
    (!query.status || entry.finding.status === query.status) &&
    valueMatches(entry.finding) &&
    (specific.length === 0 || entry.sourcePassageTokens.some(source =>
      (!role || source.role === role) && specific.every(token => source.terms.has(token)))) &&
    (!role || sourceEvidence(entry.finding, index.report)
      .some(evidence => evidence.document_id === role)));
  if (!matching.length) return failureAnswer(index, query);

  const answer = base('overview', 'Source-backed finding count');
  answer.certainty = 'report_finding';
  answer.inspectedFindings = matching.length;
  answer.findingIds = matching.slice(0, MAX_ANSWER_FINDINGS).map(entry => entry.finding.id);
  answer.paragraphs.push(
    `${index.limited ? 'At least ' : ''}${plural(matching.length, 'source-backed finding')} in the inspected local index matches this question.`);
  answer.paragraphs.push('This is not a count of legally effective or independently verified changes.');
  if (index.limited) {
    answer.paragraphs.push(`${plural(index.omittedFindings, 'later finding')} were not indexed. The count is a lower bound.`);
  }
  if (matching.length > MAX_ANSWER_FINDINGS) {
    answer.paragraphs.push(`Only the first ${MAX_ANSWER_FINDINGS} matching finding IDs are shown.`);
  }
  const limit = Math.max(1, Math.min(16, maxCitations));
  for (const entry of matching.slice(0, MAX_ANSWER_FINDINGS)) {
    const sources = sourceEvidence(entry.finding, index.report)
      .map((evidence, order) => ({ evidence, terms: entry.sourcePassageTokens[order]?.terms }))
      .filter(item => !role || item.evidence.document_id === role);
    // Prioritize the quotation containing the named topic over a generic
    // counterpart, especially when only one citation can be displayed.
    const supports = (item: typeof sources[number]) =>
      specific.every(term => item.terms?.has(term) === true);
    sources.sort((a, b) => Number(supports(b)) - Number(supports(a)));
    for (const { evidence } of sources) {
      if (answer.citations.length >= limit) break;
      answer.citations.push(citationFor(entry.finding.id, evidence, answer.citations.length + 1));
    }
  }
  if (answer.citations.length < answer.findingIds.length) {
    answer.paragraphs.push('Some findings have no displayed citation because the citation limit was reached.');
  }
  answer.limitation = VERIFY_NOTICE;
  return answer;
}

function gatherCitations(
  matches: readonly ScoredFinding[], index: ChatIndex, maxCitations: number, mode: CitationMode,
  specific: readonly string[], closingClock?: QueryIntent,
): SourceCitation[] {
  const citations: SourceCitation[] = [];
  const seen = new Set<string>();
  for (const match of matches) {
    const finding = match.entry.finding;
    if (closingClock) {
      const sources = closingClockEvidence(finding, index.report, closingClock, specific);
      if (sources.length > maxCitations - citations.length ||
          (requestsPairedCitations(closingClock) && new Set(sources.map(source => source.document_id)).size !== 2)) continue;
      // A clock quotation and its report-recorded context are one citation group.
      for (const evidence of sources) citations.push(citationFor(finding.id, evidence, citations.length + 1));
      continue;
    }
    // Under a short citation budget, a source passage containing the whole
    // named topic must precede an otherwise generic counterpart quotation.
    const ordered = sourcesFor(finding, index.report, mode).map(evidence => ({
      evidence,
      groundsTopic: specific.every(term =>
        canonicalTokens(splitTokens(evidence.text)).includes(term)),
    }));
    ordered.sort((a, b) => Number(b.groundsTopic) - Number(a.groundsTopic));
    for (const { evidence } of ordered) {
      const key = `${evidence.document_id}:${evidence.page}:${evidence.text}:${evidence.bbox.join(',')}`;
      if (seen.has(key)) continue;
      seen.add(key);
      citations.push(citationFor(finding.id, evidence, citations.length + 1));
      if (citations.length === maxCitations) return citations;
    }
  }
  return citations;
}

// A broad change lookup may show the best topic-bearing excerpt. A request
// explicitly comparing versions must display the paired primary citations.
function requestsPairedCitations(intent: QueryIntent): boolean {
  return intent.comparisonRequested && (
    /\b(?:compare|versus|vs)\b/u.test(intent.normalized) ||
    (/\b(?:original|old|before|first notice)\b/u.test(intent.normalized) &&
      /\b(?:revised|updated|new|latest|after|second notice)\b/u.test(intent.normalized))
  );
}

function comparisonFallback(index: ChatIndex, intent: QueryIntent, maxCitations: number): ChatAnswer {
  const answer = failureAnswer(index, intent);
  if (maxCitations < 2) {
    answer.paragraphs.push('A comparison requires room to cite both notice pages.');
  }
  return answer;
}

export function answerQuestion(index: ChatIndex, question: string, options: AnswerOptions = {}): ChatAnswer {
  const trimmed = question.trim();
  if (trimmed.length === 0 || trimmed.length > MAX_QUESTION_LENGTH) {
    const answer = base('no_evidence', 'Please enter a shorter question');
    answer.certainty = 'not_found';
    answer.paragraphs.push(`Enter a question between 1 and ${finiteNumber(MAX_QUESTION_LENGTH)} characters.`);
    answer.limitation = ABSENCE_NOTICE;
    return answer;
  }
  const intent = parseIntent(trimmed, options.previous);
  if (questionIsHelp(intent)) return helpAnswer();
  if (intent.focus === 'coverage') return coverageAnswer(index.report);
  if (intent.focus === 'review' && !intent.category) return reviewAnswer(index.report);
  if (intent.focus === 'next_steps') return nextStepsAnswer(index.report, options.reviewed);
  if (intent.focus === 'authority') return authorityAnswer(index.report);
  if (intent.findingId && !intent.closingClock) return findingByIdAnswer(index, intent, options.maxCitations);
  if (!intent.closingClock && questionIsCount(intent)) return countAnswer(index, intent, options.maxCitations);
  if (intent.focus === 'overview' && !intent.category && !intent.status) {
    return overviewAnswer(index.report, index.limited, index.omittedFindings);
  }
  const maxFindings = Math.max(1, Math.min(10, options.maxFindings ?? MAX_ANSWER_FINDINGS));
  const maxCitations = Math.max(1, Math.min(16, options.maxCitations ?? MAX_CITATIONS));
  const conflict = answerReportDateConflict(index, intent, { maxFindings, maxCitations }, citationFor, VERIFY_NOTICE);
  if (conflict) return conflict;
  if (intent.closingClock) {
  const matches = relevantFindings(index, intent, maxFindings);
  if (!matches.length) return failureAnswer(index, intent);

  const answer = base('findings', `Findings about ${intent.category ?? 'your question'}`);
  answer.certainty = 'report_finding';
  answer.inspectedFindings = matches.length;
  const selected = matches.map(match => match.entry.finding);
  const mode: CitationMode = intent.requestedRole && !intent.comparisonRequested
    ? intent.requestedRole : 'both';
  answer.citations = gatherCitations(
    matches, index, maxCitations, mode,
    intent.important.filter(token => !genericQueryTerm(token) &&
      (!intent.closingClock || ![intent.findingId, 'finding', 'case', 'item', 'hour'].includes(token))),
    intent.closingClock ? intent : undefined,
  );
  if (!answer.citations.length) return failureAnswer(index, intent);
  if (intent.closingClock) {
    answer.paragraphs.push(
      'These times come from the comparison findings, which may omit conditions printed elsewhere. ' +
      'Check the complete notice before relying on a time.',
    );
  }
  const firstCitation = new Map<string, SourceCitation>();
  for (const citation of answer.citations) {
    if (!firstCitation.has(citation.findingId)) firstCitation.set(citation.findingId, citation);
  }
  const displayed = mode === 'both' && !intent.closingClock
    ? selected : selected.filter(finding => firstCitation.has(finding.id));
  answer.findingIds = deduplicate(displayed.map(finding => finding.id));
  answer.bullets = displayed.flatMap(finding => {
    if (intent.closingClock) {
      return ["Finding " + finding.id + ": See the quoted closing clock and any recorded qualifications. No effective cutoff was selected."];
    }

    const cited = firstCitation.get(finding.id);
    return cited ? [quotedExcerpt(cited.evidence.text, 190)] : [];
  });
  const unverified = displayed.some(finding =>
    finding.status !== 'confirmed_change' || finding.match_method !== 'deterministic');
  if (unverified) answer.paragraphs.push('Some results are proposed, unmatched, or uncertain; do not interpret them as confirmed official changes.');
  if (displayed.some(finding => finding.original === null || finding.revised === null)) {
    answer.paragraphs.push('An unmatched statement does not prove a rule was added or removed.');
  }
  if (index.limited) answer.paragraphs.push(`${plural(index.omittedFindings, 'finding')} were not searched because of the browser index cap.`);
  if (firstCitation.size < selected.length) {
    answer.paragraphs.push('Not every matching finding has a displayed citation; inspect the main findings list for the full evidence.');
  }
  answer.limitation = VERIFY_NOTICE;
  return answer;
  }
  const searchIndex = intent.comparisonRequested ? { ...index, entries: index.entries.filter(
    ({ finding }) => citablePair(finding, index.report),
  ) } : index;
  const matches = relevantFindings(searchIndex, intent, maxFindings);
  const paired = requestsPairedCitations(intent);
  const selectedMatches = paired ? matches.slice(0, Math.floor(maxCitations / 2)) : matches;
  if (!selectedMatches.length) return paired
    ? comparisonFallback(index, intent, maxCitations) : failureAnswer(index, intent);

  const answer = base('findings', `Findings about ${intent.category ?? 'your question'}`);
  answer.certainty = 'report_finding';
  answer.inspectedFindings = matches.length;
  const selected = selectedMatches.map(match => match.entry.finding);
  answer.findingIds = deduplicate(selected.map(finding => finding.id));
  answer.paragraphs.push(`I found ${plural(selected.length, 'matching finding')} in the comparison report. These are recorded source passages and comparison labels, not a fresh analysis of unchanged PDF text.`);
  answer.bullets = selected.map(finding => entryDescription(finding, intent, index.report));
  const mode: CitationMode = intent.requestedRole && !intent.comparisonRequested
    ? intent.requestedRole : 'both';
  if (paired) {
    for (const finding of selected) {
      const pair = citablePair(finding, index.report);
      if (!pair) return comparisonFallback(index, intent, maxCitations);
      const context = finding.category === 'deadline'
        ? sourceEvidence(finding, index.report).filter(evidence => !pair.includes(evidence)) : [];
      const group = [...pair, ...context];
      if (group.length > maxCitations - answer.citations.length) continue;
      for (const evidence of group) answer.citations.push(citationFor(finding.id, evidence, answer.citations.length + 1));
    }
    if (selected.length < matches.length) {
      answer.paragraphs.push('Some matching findings are not shown because both source pages would exceed the citation limit.');
    }
  } else {
    answer.citations = gatherCitations(
      matches, index, maxCitations, mode,
      intent.important.filter(token => !genericQueryTerm(token)),
    );
  }
  const displayed = selected.filter(finding => answer.citations.some(c => c.findingId === finding.id));
  answer.findingIds = deduplicate(displayed.map(finding => finding.id));
  answer.bullets = displayed.map(finding => {
    const citations = answer.citations.filter(c => c.findingId === finding.id);
    return mode !== 'both' || new Set(citations.map(c => c.documentId)).size < 2
      ? scopedEntryDescription(finding, citations[0], index.report) : entryDescription(finding, intent, index.report);
  });
  const unverified = selected.some(finding =>
    finding.status !== 'confirmed_change' || finding.match_method !== 'deterministic');
  if (unverified) answer.paragraphs.push('Some results are proposed, unmatched, or uncertain; do not interpret them as confirmed official changes.');
  if (selected.some(finding => !citablePair(finding, index.report))) {
    answer.paragraphs.push('One side lacks a citable matched passage. This does not prove a rule was added or removed.');
  }
  if (index.limited) answer.paragraphs.push(`${plural(index.omittedFindings, 'finding')} were not searched because of the browser index cap.`);
  if (answer.citations.length < selected.length) {
    answer.paragraphs.push('Not every matching finding has a displayed citation; inspect the main findings list for the full evidence.');
  }
  if (!answer.citations.length) return failureAnswer(index, intent);
  answer.limitation = VERIFY_NOTICE;
  return answer;
}

/** An export never contains original file bytes; it only includes displayed report references. */
export function exportableAnswer(answer: ChatAnswer): Record<string, unknown> {
  return {
    kind: answer.kind,
    certainty: answer.certainty,
    heading: answer.heading,
    paragraphs: answer.paragraphs,
    bullets: answer.bullets,
    finding_ids: answer.findingIds,
    limitation: answer.limitation,
    citations: answer.citations.map(({ findingId, documentId, filename, page, text, method, evidence }) => ({
      finding_id: findingId,
      document_id: documentId,
      filename, page, text,
      extraction_method: method,
      bbox: evidence.bbox,
      page_width: evidence.page_width,
      page_height: evidence.page_height,
      page_rotation: evidence.page_rotation,
    })),
  };
}

/** Auditable, bounded value projection for users checking extracted facts. */
export function evidenceValueChanges(finding: Finding): ReadonlyArray<{
  kind: ValueChange['kind']; original: string; revised: string; outcome: ValueChange['outcome'];
}> {
  return finding.field_changes.map(change => ({
    kind: change.kind, original: change.original.raw, revised: change.revised.raw,
    outcome: change.outcome,
  }));
}
