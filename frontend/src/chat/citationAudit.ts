/**
 * Independent browser text-layer cross-check for report evidence quotations.
 *
 * A source quote that reappears in PDF.js text is NOT an issuer signature, not
 * proof that the embedded text matches the visible page pixels, and not a
 * factual verification. It is only a consistency check across two parsers.
 * The audit never sends or persists the uploaded PDF bytes.
 */
import type { DocumentRole, Evidence, Finding, Report } from '../comparison';
import type { BrowserSourceIndex, PagePassage, SourceTextCoverage } from './pdfText.ts';

export type QuoteAuditStatus =
  | 'text_recovered'
  | 'text_not_recovered'
  | 'page_unavailable'
  | 'ocr_requires_review'
  | 'invalid_source'
  | 'ambiguous_text'
  | 'not_audited';

export type QuoteAuditEntry = {
  id: string;
  findingId: string;
  findingStatus: Finding['status'];
  matchMethod: Finding['match_method'];
  sourceRole: DocumentRole;
  sourceFilename: string;
  page: number;
  extractionMethod: Evidence['extraction_method'];
  status: QuoteAuditStatus;
  reason: string;
  quoteLength: number;
  /** Quotes are never included in the summary JSON by default. */
  quotePreview: string;
};

export type QuoteAuditReport = {
  schemaVersion: 1;
  type: 'noticebridge-browser-source-consistency-audit';
  authorityVerified: false;
  comparisonVerified: false;
  sourceFingerprints: Record<DocumentRole, string>;
  totalFindings: number;
  examinedFindings: number;
  evidenceReferences: number;
  counts: Record<QuoteAuditStatus, number>;
  limited: boolean;
  warnings: string[];
  entries: QuoteAuditEntry[];
  limitations: string[];
};

export class QuoteAuditError extends Error {
  constructor(message: string) { super(message); this.name = 'QuoteAuditError'; }
}

const MAX_FINDINGS_TO_AUDIT = 4000;
const MAX_EVIDENCE_TO_AUDIT = 12000;
const MAX_QUOTE_CHARACTERS = 5000;
const MAX_REPORT_PREVIEW = 180;
const MAX_NORMALIZED_PAGE_CHARACTERS = 100000;
const MAX_AUDIT_DOWNLOAD_ENTRIES = 12000;

const sourceLimitation =
  'Text appearing in two parsers is not an authenticated publication, visual proof, or confirmed policy change.';
const ocrLimitation =
  'OCR cannot be independently checked by comparing it to the native text layer. Open the PDF page.';
const tableLimitation =
  'Tables, reading order, cropping and line joins may differ between PDF.js and PyMuPDF.';

function normalized(text: string): string {
  return text.normalize('NFKC').toLocaleLowerCase('en')
    .replace(/[\u200e\u200f\u202a-\u202e\u2066-\u2069]/gu, '')
    .replace(/\s+/gu, ' ').trim();
}

function strictFilename(evidence: Evidence, document: Report['documents'][number]): boolean {
  return evidence.filename === document.filename &&
    evidence.document_id === document.id;
}

function validPage(evidence: Evidence, document: Report['documents'][number]): boolean {
  return Number.isInteger(evidence.page) && evidence.page >= 1 &&
    evidence.page <= document.page_count;
}

function cleanPreview(quote: string): string {
  const text = quote.replace(/[\u200e\u200f\u202a-\u202e\u2066-\u2069]/gu, '')
    .replace(/\s+/gu, ' ').trim();
  return text.length <= MAX_REPORT_PREVIEW ? text : `${text.slice(0, MAX_REPORT_PREVIEW)}…`;
}

function exactSourceText(passages: readonly PagePassage[]): string {
  return passages.map(passage => passage.text).join(' ').replace(/\s+/gu, ' ').trim();
}

function rolePage(role: DocumentRole, page: number): string {
  return `${role}:${page}`;
}

function sourceDocument(source: BrowserSourceIndex, role: DocumentRole): SourceTextCoverage {
  const document = source.documents.find(item => item.role === role);
  if (!document) throw new QuoteAuditError(`The ${role} PDF was not indexed.`);
  return document;
}

/**
 * Both role fingerprints and page counts must match the *current* report.
 * A previous comparison's PDF index is never reused after replacing files.
 */
export function validateAuditSources(report: Report, source: BrowserSourceIndex): void {
  if (report.documents.length !== 2 || source.documents.length !== 2) {
    throw new QuoteAuditError('A source audit requires two source PDFs.');
  }
  for (const role of ['original', 'revised'] as const) {
    const reportDocument = report.documents.find(item => item.id === role);
    const indexedDocument = sourceDocument(source, role);
    if (!reportDocument || reportDocument.sha256 !== indexedDocument.sha256 ||
        reportDocument.page_count !== indexedDocument.totalPages ||
        reportDocument.filename !== indexedDocument.filename) {
      throw new QuoteAuditError('Indexed PDF source identity differs from the current comparison.');
    }
  }
}

type PageSearch = {
  role: DocumentRole;
  page: number;
  text: string;
  normalized: string;
  truncated: boolean;
  available: boolean;
};

/** Build each page's search strings once rather than per evidence quotation. */
export function buildPageSearch(source: BrowserSourceIndex): Map<string, PageSearch> {
  const passagesByPage = new Map<string, PagePassage[]>();
  for (const passage of source.passages) {
    if (!Number.isInteger(passage.page) || passage.page < 1) continue;
    const key = rolePage(passage.role, passage.page);
    const existing = passagesByPage.get(key) ?? [];
    existing.push(passage);
    passagesByPage.set(key, existing);
  }
  const pages = new Map<string, PageSearch>();
  for (const document of source.documents) {
    const missing = new Set(document.pagesWithoutText);
    for (let page = 1; page <= document.totalPages; page += 1) {
      const key = rolePage(document.role, page);
      const passages = (passagesByPage.get(key) ?? [])
        .sort((first, second) => first.ordinal - second.ordinal);
      const text = exactSourceText(passages);
      const isLimited = source.limited || document.limitsReached || document.truncatedPassages > 0 ||
        text.length > MAX_NORMALIZED_PAGE_CHARACTERS;
      pages.set(key, {
        role: document.role, page,
        text: text.slice(0, MAX_NORMALIZED_PAGE_CHARACTERS),
        normalized: normalized(text.slice(0, MAX_NORMALIZED_PAGE_CHARACTERS)),
        truncated: isLimited, available: !missing.has(page) && passages.length > 0,
      });
    }
  }
  return pages;
}

function evidenceKey(evidence: Evidence): string {
  return `${evidence.document_id}:${evidence.page}:${evidence.text}:${Array.isArray(evidence.bbox) ? evidence.bbox.join(',') : 'invalid-box'}`;
}

function distinctEvidences(finding: Finding): Evidence[] {
  const seen = new Set<string>();
  const evidences: Evidence[] = [];
  for (const evidence of [finding.original, finding.revised, ...finding.supporting_evidence]) {
    if (!evidence) continue;
    const key = evidenceKey(evidence);
    if (seen.has(key)) continue;
    seen.add(key);
    evidences.push(evidence);
  }
  return evidences;
}

function classify(
  evidence: Evidence,
  report: Report,
  pages: ReadonlyMap<string, PageSearch>,
  limited: boolean,
): { status: QuoteAuditStatus; reason: string } {
  const document = report.documents.find(item => item.id === evidence.document_id);
  if (!document || !strictFilename(evidence, document) || !validPage(evidence, document) ||
      typeof evidence.text !== 'string' || !evidence.text.trim() ||
      evidence.text.length > MAX_QUOTE_CHARACTERS) {
    return { status: 'invalid_source', reason: 'Evidence source role, filename, page or text is invalid.' };
  }
  if (evidence.extraction_method === 'ocr') {
    return { status: 'ocr_requires_review', reason: ocrLimitation };
  }
  if (evidence.extraction_method !== 'native') {
    return { status: 'invalid_source', reason: 'Unsupported evidence extraction method.' };
  }
  const page = pages.get(rolePage(evidence.document_id, evidence.page));
  if (!page || !page.available) {
    return { status: 'page_unavailable', reason: 'No browser text was indexed from the cited PDF page.' };
  }
  const quote = normalized(evidence.text);
  if (!quote) {
    return { status: 'invalid_source', reason: 'The quoted evidence is empty after normalization.' };
  }
  // A directly included quote is the strongest textual consistency signal.
  if (page.normalized.includes(quote)) {
    return {
      status: 'text_recovered',
      reason: 'A normalized quote was found in the same PDF page text layer. This is not issuer verification.',
    };
  }
  // Punctuation, glyph ligatures and whitespace may differ across parsers.
  // Do not turn permissive bag-of-words overlap into positive proof.
  const tokens = quote.match(/[\p{L}\p{N}]+/gu) ?? [];
  if (tokens.length >= 4) {
    const source = page.normalized.match(/[\p{L}\p{N}]+/gu) ?? [];
    const uniqueTokens = [...new Set(tokens)].filter(token => token.length >= 3);
    const sourceTokens = new Set(source);
    if (uniqueTokens.length >= 3 && uniqueTokens.every(token => sourceTokens.has(token))) {
      return {
        status: 'ambiguous_text',
        reason: 'Important quote terms are on the page, but their exact sequence was not recovered. Inspect tables and layout.',
      };
    }
  }
  if (page.truncated || limited) {
    return {
      status: 'not_audited',
      reason: 'The text index was truncated; the quoted passage may not have been searched.',
    };
  }
  return {
    status: 'text_not_recovered',
    reason: 'The quoted text was not located by the independent browser text extraction.',
  };
}

/** Review-only cross-check. Missing quotes are not assertions that an issuer removed a rule. */
export function auditReportCitations(report: Report, source: BrowserSourceIndex): QuoteAuditReport {
  validateAuditSources(report, source);
  const pages = buildPageSearch(source);
  const counts: Record<QuoteAuditStatus, number> = {
    text_recovered: 0, text_not_recovered: 0, page_unavailable: 0,
    ocr_requires_review: 0, invalid_source: 0, ambiguous_text: 0, not_audited: 0,
  };
  const entries: QuoteAuditEntry[] = [];
  const warnings: string[] = [];
  const inspected = Math.min(MAX_FINDINGS_TO_AUDIT, report.findings.length);
  let limited = inspected < report.findings.length || source.limited;
  for (let findingIndex = 0; findingIndex < inspected; findingIndex += 1) {
    const finding = report.findings[findingIndex];
    for (const evidence of distinctEvidences(finding)) {
      if (entries.length >= MAX_EVIDENCE_TO_AUDIT) {
        limited = true;
        break;
      }
      const result = classify(evidence, report, pages, source.limited);
      counts[result.status] += 1;
      entries.push({
        id: `${finding.id}-source-${entries.length + 1}`,
        findingId: finding.id, findingStatus: finding.status,
        matchMethod: finding.match_method, sourceRole: evidence.document_id,
        sourceFilename: evidence.filename, page: evidence.page,
        extractionMethod: evidence.extraction_method,
        status: result.status, reason: result.reason,
        quoteLength: evidence.text.length,
        quotePreview: cleanPreview(evidence.text),
      });
    }
    if (entries.length >= MAX_EVIDENCE_TO_AUDIT) break;
  }
  if (limited) warnings.push('Audit limits were reached; some evidence references were not checked.');
  if (counts.ocr_requires_review) warnings.push('OCR quotations require visual review of the actual PDF.');
  if (counts.ambiguous_text) warnings.push('Some quotations appear as unordered page terms; table or layout verification remains necessary.');
  if (counts.text_not_recovered) warnings.push('Some quotations were not independently recovered. Review those source pages.');
  if (source.documents.some(document => document.pagesWithoutText.length)) {
    warnings.push('One or more pages lacked a native text layer. This is not proof of missing notice content.');
  }
  return {
    schemaVersion: 1, type: 'noticebridge-browser-source-consistency-audit',
    authorityVerified: false, comparisonVerified: false,
    sourceFingerprints: {
      original: sourceDocument(source, 'original').sha256,
      revised: sourceDocument(source, 'revised').sha256,
    },
    totalFindings: report.findings.length, examinedFindings: inspected,
    evidenceReferences: entries.length, counts, limited, warnings, entries,
    limitations: [sourceLimitation, ocrLimitation, tableLimitation],
  };
}

/** Report metadata-only export: filenames and excerpts are omitted by default. */
export function exportAuditSummary(audit: QuoteAuditReport): string {
  const entries = audit.entries.slice(0, MAX_AUDIT_DOWNLOAD_ENTRIES).map(entry => ({
    findingId: entry.findingId,
    sourceRole: entry.sourceRole,
    page: entry.page,
    status: entry.status,
    reason: entry.reason,
    extractionMethod: entry.extractionMethod,
  }));
  return JSON.stringify({
    schema_version: audit.schemaVersion,
    type: audit.type,
    authority_verified: false,
    comparison_verified: false,
    source_fingerprints: audit.sourceFingerprints,
    evidence_references: audit.evidenceReferences,
    counts: audit.counts,
    limited: audit.limited,
    warnings: audit.warnings,
    limitations: audit.limitations,
    entries,
  }, null, 2);
}
