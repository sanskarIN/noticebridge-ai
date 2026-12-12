import { useMemo, useRef, useState } from 'react';
import type { DocumentRole, Report } from './comparison';
import type { BrowserSourceIndex } from './chat/pdfText.ts';
import {
  auditReportCitations, exportAuditSummary,
  type QuoteAuditEntry, type QuoteAuditReport, type QuoteAuditStatus,
} from './chat/citationAudit.ts';

const PAGE_SIZE = 12;

const labels: Record<QuoteAuditStatus, string> = {
  text_recovered: 'Found in browser text layer',
  text_not_recovered: 'Text not recovered',
  page_unavailable: 'Page without searchable text',
  ocr_requires_review: 'OCR — inspect original page',
  invalid_source: 'Invalid source reference',
  ambiguous_text: 'Similar terms; check reading order',
  not_audited: 'Index incomplete',
};

const outstanding = new Set<QuoteAuditStatus>([
  'text_not_recovered', 'page_unavailable', 'ocr_requires_review',
  'invalid_source', 'ambiguous_text', 'not_audited',
]);

type ReviewFilter = QuoteAuditStatus | 'all' | 'needs_review';

function downloadAudit(audit: QuoteAuditReport) {
  const blob = new Blob([exportAuditSummary(audit)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = 'noticebridge-source-text-audit.json';
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function CitationAuditPanel({ report, source, onOpenPage }: {
  report: Report;
  source: BrowserSourceIndex;
  onOpenPage: (role: DocumentRole, page: number, filename: string) => void;
}) {
  const [audit, setAudit] = useState<QuoteAuditReport | null>(null);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState<ReviewFilter>('needs_review');
  const [page, setPage] = useState(1);
  const countRef = useRef<HTMLParagraphElement>(null);

  const displayed = useMemo(() => {
    if (!audit) return [];
    if (filter === 'all') return audit.entries;
    if (filter === 'needs_review') return audit.entries.filter(item => outstanding.has(item.status));
    return audit.entries.filter(item => item.status === filter);
  }, [audit, filter]);
  const pages = Math.max(1, Math.ceil(displayed.length / PAGE_SIZE));
  const currentPage = Math.min(page, pages);
  const start = (currentPage - 1) * PAGE_SIZE;
  const visible = displayed.slice(start, start + PAGE_SIZE);

  function runAudit() {
    setError('');
    try {
      const next = auditReportCitations(report, source);
      setAudit(next);
      setFilter('needs_review');
      setPage(1);
    } catch (cause) {
      setAudit(null);
      setError(cause instanceof Error ? cause.message : 'Source text audit could not be completed');
    }
  }

  function changeFilter(next: ReviewFilter) {
    setFilter(next);
    setPage(1);
    countRef.current?.focus();
  }

  function changePage(next: number) {
    setPage(next);
    countRef.current?.focus();
  }

  const unresolved = audit ? audit.evidenceReferences - audit.counts.text_recovered : 0;

  return <section className="citation-audit" aria-labelledby="citation-audit-heading">
    <div className="citation-audit-heading">
      <h5 id="citation-audit-heading">Cross-check report quotes against PDF text</h5>
      <button type="button" className="review-button" onClick={runAudit}>
        {audit ? 'Run cross-check again' : 'Cross-check source quotations'}
      </button>
    </div>
    <p>This compares the report’s text quotes with PDF.js output from the exact uploaded files. It is a local parser-consistency check, not issuer authentication. OCR, tables and skipped text must still be checked visually.</p>
    {error && <p role="alert" className="chat-warning">{error}</p>}
    {audit && <div className="citation-audit-results">
      <div className="citation-audit-metrics" role="status">
        <p><strong>{audit.evidenceReferences}</strong><span>Evidence references examined</span></p>
        <p><strong>{audit.counts.text_recovered}</strong><span>Text recovered (not verified official)</span></p>
        <p><strong>{unresolved}</strong><span>Require source review</span></p>
        <p><strong>{audit.counts.ocr_requires_review}</strong><span>OCR quotations</span></p>
      </div>
      {audit.warnings.length > 0 && <div className="chat-warning" role="status">
        {audit.warnings.map(message => <p key={message}>{message}</p>)}
      </div>}
      <p className="citation-audit-boundary">
        A recovered quote does not certify that the issuing authority published the page or that a rule changed. Review the actual PDFs before acting.
      </p>
      <div className="citation-audit-actions">
        <button className="review-button" type="button" onClick={() => downloadAudit(audit)}>
          Export metadata-only audit (JSON)
        </button>
        <label htmlFor="citation-audit-filter">Review audit results</label>
        <select id="citation-audit-filter" value={filter}
          onChange={event => changeFilter(event.target.value as ReviewFilter)}>
          <option value="needs_review">Requires review</option>
          <option value="all">All audit results</option>
          {(Object.keys(labels) as QuoteAuditStatus[]).map(status => <option key={status} value={status}>
            {labels[status]} ({audit.counts[status]})
          </option>)}
        </select>
      </div>
      <p className="citation-audit-count" role="status" ref={countRef} tabIndex={-1}>
        {displayed.length ? `Showing ${start + 1}–${start + visible.length} of ${displayed.length} records` :
          'No audit records match this filter.'}
      </p>
      <ol className="citation-audit-list">{visible.map(entry => <AuditCard key={entry.id} entry={entry}
        onOpenPage={onOpenPage} />)}</ol>
      {pages > 1 && <nav className="citation-audit-pagination" aria-label="Source audit results">
        <button type="button" className="review-button" disabled={currentPage <= 1}
          onClick={() => changePage(currentPage - 1)}>Previous audit results</button>
        <button type="button" className="review-button" disabled={currentPage >= pages}
          onClick={() => changePage(currentPage + 1)}>Next audit results</button>
      </nav>}
    </div>}
  </section>;
}

function AuditCard({ entry, onOpenPage }: {
  entry: QuoteAuditEntry;
  onOpenPage: (role: DocumentRole, page: number, filename: string) => void;
}) {
  const sourceValid = entry.status !== 'invalid_source' &&
    Number.isInteger(entry.page) && entry.page > 0;
  return <li className="citation-audit-item">
    <div className="citation-audit-item-heading">
      <strong>{entry.findingId} · {entry.sourceRole === 'original' ? 'Original' : 'Revised'} · Page {entry.page}</strong>
      <span>{labels[entry.status]}</span>
    </div>
    <p>{entry.reason}</p>
    <blockquote>{entry.quotePreview}</blockquote>
    <button type="button" className="source-button" disabled={!sourceValid}
      onClick={() => onOpenPage(entry.sourceRole, entry.page, entry.sourceFilename)}>
      {sourceValid ? 'Inspect PDF source page' : 'Invalid source reference'}
    </button>
  </li>;
}
