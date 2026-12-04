import type { Evidence, Finding, Report } from '../comparison';
import { canonicalTokens, normalizeText, splitTokens } from './language.ts';
import type { ChatIndex, IndexedFinding } from './types.ts';
import { MAX_INDEXED_FINDINGS } from './types.ts';

/** A defensible source location is a precondition for a Q&A citation. */
export function validEvidence(evidence: Evidence | null | undefined, report: Report): evidence is Evidence {
  if (!evidence) return false;
  const summary = report.documents.find(document => document.id === evidence.document_id);
  if (!summary || summary.filename !== evidence.filename) return false;
  if (!Number.isInteger(evidence.page) || evidence.page < 1 || evidence.page > summary.page_count) {
    return false;
  }
  if (typeof evidence.text !== 'string' || !evidence.text.trim() || evidence.text.length > 5000) {
    return false;
  }
  if (evidence.extraction_method !== 'native' && evidence.extraction_method !== 'ocr') {
    return false;
  }
  if (!Array.isArray(evidence.bbox) || evidence.bbox.length !== 4 ||
      !evidence.bbox.every(Number.isFinite)) return false;
  if (evidence.bbox[0] >= evidence.bbox[2] || evidence.bbox[1] >= evidence.bbox[3]) {
    return false;
  }
  if (!Number.isFinite(evidence.page_width) || !Number.isFinite(evidence.page_height) ||
      evidence.page_width <= 0 || evidence.page_height <= 0) return false;
  // A bounding box near the edge can be rounded to the page rectangle. The
  // viewer implements rotation; we only reject grossly impossible coordinates.
  if (evidence.bbox.some(value => Math.abs(value) > 100000)) return false;
  return [0, 90, 180, 270].includes(evidence.page_rotation);
}

export function sourceEvidence(finding: Finding, report: Report): Evidence[] {
  const candidates = [finding.original, finding.revised, ...finding.supporting_evidence];
  const seen = new Set<string>();
  const result: Evidence[] = [];
  for (const evidence of candidates) {
    if (!validEvidence(evidence, report)) continue;
    const key = `${evidence.document_id}\u0000${evidence.page}\u0000${evidence.text}\u0000${evidence.bbox.join(',')}`;
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(evidence);
  }
  return result;
}

function countWords(
  value: string, weight: number, weights: Map<string, number>,
  sourceTokens?: Set<string>, roleTokens?: Set<string>,
): void {
  for (const token of canonicalTokens(splitTokens(value)).slice(0, 900)) {
    weights.set(token, Math.max(weight, weights.get(token) ?? 0));
    sourceTokens?.add(token);
    roleTokens?.add(token);
  }
}

export function indexFinding(finding: Finding, report: Report, order: number): IndexedFinding | null {
  const sources = sourceEvidence(finding, report);
  if (!sources.length) return null;
  const weights = new Map<string, number>();
  const sourceTokens = new Set<string>();
  const sourceTokensByRole = { original: new Set<string>(), revised: new Set<string>() };
  // Track document role as well as the aggregate source terms, so a revised-only
  // count cannot be justified by an unrelated quote from the original PDF.
  for (const evidence of sources) {
    countWords(evidence.text, 3, weights, sourceTokens, sourceTokensByRole[evidence.document_id]);
  }
  for (const change of finding.field_changes) {
    countWords(change.original.raw, 4, weights);
    countWords(change.revised.raw, 4, weights);
    if (change.original.canonical) countWords(change.original.canonical, 3, weights);
    if (change.revised.canonical) countWords(change.revised.canonical, 3, weights);
  }
  countWords(finding.category, 2, weights);
  const passages = sources.map(source => normalizeText(source.text));
  return {
    finding, order, tokens: new Set(weights.keys()), weightedTokens: weights,
    sourceTokens, sourceTokensByRole, normalizedPassages: passages,
    quoteLength: sources.reduce((n, item) => n + item.text.length, 0),
    sourceCount: sources.length,
  };
}

/**
 * Builds once per report. A hard cap protects browser responsiveness for large
 * user reports; answers explicitly disclose the number of unindexed findings.
 * No content leaves the local page.
 */
export function buildChatIndex(report: Report, limit = MAX_INDEXED_FINDINGS): ChatIndex {
  const entries: IndexedFinding[] = [];
  const frequencies = new Map<string, number>();
  const boundedLimit = Math.max(0, Math.min(MAX_INDEXED_FINDINGS, Math.floor(limit)));
  const inspected = Math.min(boundedLimit, report.findings.length);
  for (let index = 0; index < inspected; index += 1) {
    const entry = indexFinding(report.findings[index], report, index);
    if (!entry) continue;
    entries.push(entry);
    for (const token of entry.tokens) {
      frequencies.set(token, (frequencies.get(token) ?? 0) + 1);
    }
  }
  return {
    report, entries, documentFrequencies: frequencies,
    averageLength: entries.length ? entries.reduce((n, item) => n + item.tokens.size, 0) / entries.length : 0,
    limited: inspected < report.findings.length,
    omittedFindings: report.findings.length - inspected,
    sourceDocumentCount: report.documents.length,
  };
}
