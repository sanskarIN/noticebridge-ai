/**
 * Offline, coordinator-only comparison-drift inspector.
 *
 * This view intentionally imports two engine reports and recomputes their
 * evidence identities. An old finding ID is *not* an evidence identity. All
 * file content stays in the browser; no localStorage, network fetch, or
 * automatic export of source quotations takes place.
 */
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type FormEvent } from 'react';
import {
  importComparisonDrift, safeSummary, verifyImportedDrift,
  type DriftAudit, type DriftRow, type Disposition, type ReportView,
} from './drift.ts';
import { loadJsonFile } from '../independent-review/json.ts';
import './drift.css';

type State = { audit: DriftAudit; earlier: ReportView; later: ReportView };
type Filter = 'all' | Disposition;
type Focus = 'all' | 'ocr' | 'no-ocr' | 'original' | 'revised' | 'both';
type Sort = 'kind' | 'source' | 'baseline' | 'candidate';
const PER_PAGE = 24;
const LABELS: Record<Disposition, string> = {
  new_evidence: 'New quotation / source location',
  removed_evidence: 'Previously recorded evidence removed',
  ambiguous_duplicate_evidence: 'Duplicate evidence identity — uncertain',
  changed_machine_conclusion: 'Same evidence, different machine conclusion',
  unchanged_evidence_and_conclusion: 'Unchanged evidence and conclusion',
};
const CHANGES: Disposition[] = [
  'new_evidence', 'removed_evidence', 'ambiguous_duplicate_evidence',
  'changed_machine_conclusion',
];
const ALL: Filter[] = ['all', ...CHANGES];
const LABELS_FOCUS: Record<Focus, string> = {
  all: 'All citations', ocr: 'Any OCR citation', 'no-ocr': 'No OCR citations',
  original: 'Original source only', revised: 'Updated source only', both: 'Both PDFs',
};
const SHORT_HASH = 12;

function displayHash(hash: string) {
  return `${hash.slice(0, SHORT_HASH)}…${hash.slice(-8)}`;
}
function safeError(error: unknown) {
  if (error instanceof Error) return error.message.slice(0, 210);
  return 'Could not validate the local evidence comparison';
}
function localDownload(name: string, value: unknown) {
  const contents = `${JSON.stringify(value, null, 2)}\n`;
  const url = URL.createObjectURL(new Blob([contents], {
    type: 'application/json;charset=utf-8',
  }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function FileField({ name, text, value, onChange, optional = false }: {
  name: string;
  text: string;
  value: File | null;
  onChange: (file: File | null) => void;
  optional?: boolean;
}) {
  return <label className="drift-file">
    <strong>{text}</strong>
    <span>{optional ? 'Optional; private local JSON' : 'Required; private local JSON'}</span>
    <input name={name} type="file" accept="application/json,.json"
      aria-label={text} onChange={(event: ChangeEvent<HTMLInputElement>) => {
        onChange(event.currentTarget.files?.[0] ?? null);
      }} />
    <small>{value ? `${value.name} · ${(value.size / 1024).toFixed(1)} KiB` : 'No file selected'}</small>
  </label>;
}
function ScoreCard({ title, value, note }: { title: string; value: number; note: string }) {
  return <div className="drift-score">
    <span>{title}</span><strong>{value.toLocaleString()}</strong><small>{note}</small>
  </div>;
}
function SourceBadges({ row }: { row: DriftRow }) {
  return <ul className="drift-sources" aria-label="Source evidence locations">
    {row.source_pages.map((reference, index) => <li key={`${reference.role}-${reference.page}-${index}`}>
      {reference.role === 'original' ? 'Original' : 'Updated'} · p. {reference.page}
      {reference.extraction === 'ocr' && <strong> · OCR</strong>}
    </li>)}
  </ul>;
}
function DetailRow({ row, expanded, onToggle }: {
  row: DriftRow; expanded: boolean; onToggle: () => void;
}) {
  const id = `drift-item-${row.evidence_sha256}`;
  return <article className="drift-row">
    <div className="drift-row-main">
      <div>
        <strong>{LABELS[row.disposition]}</strong>
        <p>Evidence digest <code>{displayHash(row.evidence_sha256)}</code></p>
        <SourceBadges row={row} />
      </div>
      <button type="button" aria-expanded={expanded} aria-controls={id}
        onClick={onToggle}>{expanded ? 'Hide details' : 'Inspect evidence IDs'}</button>
    </div>
    {expanded && <div id={id} className="drift-row-details">
      <p>This record describes a machine-output change, not a verified notice amendment.</p>
      <dl>
        <div><dt>Earlier finding IDs</dt><dd>{row.baseline_ids.join(', ') || 'None'}</dd></div>
        <div><dt>Later finding IDs</dt><dd>{row.candidate_ids.join(', ') || 'None'}</dd></div>
        <div><dt>Earlier statuses</dt><dd>{row.baseline_statuses.join(', ') || 'None'}</dd></div>
        <div><dt>Later statuses</dt><dd>{row.candidate_statuses.join(', ') || 'None'}</dd></div>
        <div><dt>Earlier methods</dt><dd>{row.baseline_methods.join(', ') || 'None'}</dd></div>
        <div><dt>Later methods</dt><dd>{row.candidate_methods.join(', ') || 'None'}</dd></div>
      </dl>
      <p><strong>Human review is required.</strong> Open the original PDFs to determine
        whether the evidence genuinely changed, was only moved, or was parsed differently.</p>
    </div>}
  </article>;
}
function matchesFilter(row: DriftRow, filter: Filter, focus: Focus, query: string) {
  if (filter !== 'all' && row.disposition !== filter) return false;
  const roles = new Set(row.source_pages.map(x => x.role));
  const hasOcr = row.source_pages.some(x => x.extraction === 'ocr');
  if (focus === 'ocr' && !hasOcr) return false;
  if (focus === 'no-ocr' && hasOcr) return false;
  if (focus === 'original' && !(roles.size === 1 && roles.has('original'))) return false;
  if (focus === 'revised' && !(roles.size === 1 && roles.has('revised'))) return false;
  if (focus === 'both' && roles.size !== 2) return false;
  return !query || [row.evidence_sha256, ...row.baseline_ids, ...row.candidate_ids,
    ...row.source_pages.map(x => `${x.role} ${x.page} ${x.extraction}`)]
    .some(value => value.toLowerCase().includes(query));
}
function sortedRows(rows: DriftRow[], sort: Sort) {
  const result = [...rows];
  const cmp = (a: string, b: string) => a.localeCompare(b);
  return result.sort((a, b) => {
    if (sort === 'kind') return cmp(a.disposition, b.disposition) || cmp(a.evidence_sha256, b.evidence_sha256);
    if (sort === 'source') return cmp(a.source_pages[0]?.role ?? '', b.source_pages[0]?.role ?? '') ||
      (a.source_pages[0]?.page ?? 0) - (b.source_pages[0]?.page ?? 0) ||
      cmp(a.evidence_sha256, b.evidence_sha256);
    const field = sort === 'baseline' ? 'baseline_ids' : 'candidate_ids';
    return cmp(a[field].join(','), b[field].join(',')) || cmp(a.evidence_sha256, b.evidence_sha256);
  });
}
export default function DriftApp() {
  const [baseline, setBaseline] = useState<File | null>(null);
  const [candidate, setCandidate] = useState<File | null>(null);
  const [priorReview, setPriorReview] = useState<File | null>(null);
  const [savedAudit, setSavedAudit] = useState<File | null>(null);
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState('');
  const [info, setInfo] = useState('');
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');
  const [focus, setFocus] = useState<Focus>('all');
  const [sort, setSort] = useState<Sort>('kind');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set());
  const heading = useRef<HTMLHeadingElement>(null);
  const runVersion = useRef(0);
  useEffect(() => { if (state) heading.current?.focus(); }, [state]);
  useEffect(() => () => { runVersion.current += 1; }, []);
  function changedFile(set: (file: File | null) => void, file: File | null) {
    runVersion.current += 1;
    set(file);
    setState(null);
    setInfo('');
    setError('');
    setExpanded(new Set());
    setPage(1);
  }
  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!baseline || !candidate || busy) return;
    const version = ++runVersion.current;
    setBusy(true); setState(null); setInfo(''); setError('');
    try {
      const output = await importComparisonDrift(baseline, candidate, priorReview ?? undefined);
      if (savedAudit) {
        const contents = await loadJsonFile(savedAudit, 32 * 1024 * 1024);
        verifyImportedDrift(contents.value, output.audit);
      }
      if (version !== runVersion.current) return;
      setState({ audit: output.audit, earlier: output.old, later: output.next });
      setInfo(savedAudit
        ? 'Imported audit independently reproduced from both comparison reports.'
        : 'Computed a new local drift audit. No source PDFs were replayed.');
      setFilter('all');setFocus('all');setQuery('');setPage(1);setExpanded(new Set());
    } catch (cause) {
      if (version === runVersion.current) setError(safeError(cause));
    } finally {
      if (version === runVersion.current) setBusy(false);
    }
  }
  const visible = useMemo(() => {
    const rows = state?.audit.changes ?? [];
    return sortedRows(rows.filter(item => matchesFilter(item, filter, focus,
      query.trim().toLowerCase())), sort);
  }, [state, filter, focus, query, sort]);
  const pageCount = Math.max(1, Math.ceil(visible.length / PER_PAGE));
  const currentPage = Math.min(page, pageCount);
  const shown = visible.slice((currentPage - 1) * PER_PAGE, currentPage * PER_PAGE);
  const audit = state?.audit;
  function toggle(hash: string) {
    setExpanded(current => {
      const next = new Set(current);
      if (next.has(hash)) next.delete(hash); else next.add(hash);
      return next;
    });
  }
  return <div className="drift-app">
    <header><strong>NoticeBridge AI</strong><span>Private comparison-drift workbench</span>
      <a href="/">Return to comparison</a></header>
    <main>
      <section className="drift-hero"><p className="drift-kicker">Offline · Evidence review</p>
        <h1>Compare two analysis runs without losing human review context</h1>
        <p>Import two saved comparison exports of the <strong>same PDF bytes</strong>.
          Changes in quoted evidence, extraction coordinates, result status, or
          analysis settings are surfaced for review. Prior checklist marks carry
          forward only when their underlying evidence and conclusion are identical.</p>
      </section>
      <aside className="drift-warning" role="note"><strong>Not an authority check.</strong>
        These reports are interpreted as untrusted local data. Matching SHA-256
        strings do not prove that an issuer published the PDFs. This page does not
        open, parse, upload, or authenticate your original PDF files. Verify all
        consequential conclusions against the actual source documents.</aside>
      <section className="drift-panel" aria-labelledby="drift-import-heading">
        <h2 id="drift-import-heading">Import private analysis records</h2>
        <form onSubmit={compare}>
          <div className="drift-grid">
            <FileField name="baseline" text="Earlier comparison JSON" value={baseline}
              onChange={file => changedFile(setBaseline, file)} />
            <FileField name="candidate" text="Later comparison JSON" value={candidate}
              onChange={file => changedFile(setCandidate, file)} />
            <FileField name="priorReview" text="Earlier checked finding IDs" value={priorReview}
              optional onChange={file => changedFile(setPriorReview, file)} />
            <FileField name="savedAudit" text="Saved drift JSON to verify" value={savedAudit}
              optional onChange={file => changedFile(setSavedAudit, file)} />
          </div>
          <p className="drift-help">A prior selection is a JSON array of IDs or
            <code>{' {"review":["f1"]}'}</code>. The optional saved audit must match
            an independently recomputed result exactly. All files remain in browser memory.</p>
          <button type="submit" disabled={busy || !baseline || !candidate}>
            {busy ? 'Checking source identities…' : 'Compare saved analyses'}
          </button>
          {error && <p className="drift-error" role="alert">{error}</p>}
        </form>
      </section>
      {!audit && <section className="drift-placeholder" aria-live="polite">
        Choose the earlier and later comparison exports to inspect evidence drift.
      </section>}
      {audit && <section className="drift-panel" aria-labelledby="drift-report-heading">
        <div className="drift-heading"><div>
          <h2 ref={heading} tabIndex={-1} id="drift-report-heading">Comparison drift audit</h2>
          <p role="status">{info}</p>
        </div><div className="drift-actions">
          <button type="button" onClick={() => localDownload('noticebridge-drift-summary.json',safeSummary(audit))}>
            Export quote-free summary
          </button>
          <button type="button" onClick={() => localDownload('noticebridge-private-drift.json',audit)}>
            Export private audit JSON
          </button>
        </div></div>
        <div className="drift-metrics" aria-label="Drift metrics">
          <ScoreCard title="Earlier findings" value={audit.baseline_findings} note="Prior machine report" />
          <ScoreCard title="Later findings" value={audit.candidate_findings} note="Candidate machine report" />
          <ScoreCard title="Human review marks not carried" value={audit.review_marks_not_carried}
            note="Previously checked items requiring review" />
          <ScoreCard title="Candidate tasks pending" value={audit.candidate_review_tasks_pending}
            note="Never assume review is complete" />
        </div>
        <div className="drift-metadata"><p>Comparison identity: <code>{displayHash(audit.comparison_sha256)}</code></p>
          <p>Prior reviews safely carried forward: <strong>{audit.carry_forward_review_ids.length}</strong></p>
          <p>Coverage: <strong>{audit.coverage.baseline}</strong> → <strong>{audit.coverage.candidate}</strong>
            {audit.coverage.changed ? ' · changed' : ' · unchanged'}</p>
          <p>Local model assistance: <strong>{audit.semantic_assistance.baseline}</strong> →{' '}
            <strong>{audit.semantic_assistance.candidate}</strong></p>
          <p>Source warnings changed: <strong>{audit.warnings_changed ? 'Yes' : 'No'}</strong></p>
        </div>
        <div className="drift-disposition-cards">
          {CHANGES.map(kind => <div key={kind}><strong>{audit.counts[kind]}</strong>
            <span>{LABELS[kind]}</span></div>)}
        </div>
        <aside className="drift-warning">
          {audit.human_review_required
            ? 'Human review remains required. Any changed warning, status, source quote or pending checklist item prevents automatic carry-forward.'
            : 'No drift was detected in these saved reports. This is not PDF re-extraction, issuer authentication or release approval.'}
        </aside>
        <section aria-labelledby="drift-changes-heading">
          <h3 id="drift-changes-heading">Source-linked differences</h3>
          <div className="drift-filters">
            <label>Type of difference
              <select aria-label="Difference type" value={filter} onChange={e => {setFilter(e.target.value as Filter);setPage(1);}}>
                {ALL.map(value => <option key={value} value={value}>{value === 'all' ? 'All differences' : LABELS[value]}</option>)}
              </select>
            </label>
            <label>Source / OCR context
              <select aria-label="Citation context" value={focus} onChange={e => {setFocus(e.target.value as Focus);setPage(1);}}>
                {(Object.keys(LABELS_FOCUS) as Focus[]).map(value =>
                  <option key={value} value={value}>{LABELS_FOCUS[value]}</option>)}
              </select>
            </label>
            <label>Find ID, digest or page
              <input type="search" aria-label="Search differences" value={query}
                onChange={e => {setQuery(e.target.value);setPage(1);}}
                placeholder="Finding ID, original 2, hash…" />
            </label>
            <label>Order by
              <select aria-label="Sort differences" value={sort}
                onChange={e => {setSort(e.target.value as Sort);setPage(1);}}>
                <option value="kind">Difference type</option>
                <option value="source">Source page</option>
                <option value="baseline">Earlier IDs</option>
                <option value="candidate">Later IDs</option>
              </select>
            </label>
          </div>
          <p role="status" className="drift-count">
            {visible.length} of {audit.changes.length} differences match filters.
          </p>
          {shown.length ? shown.map(row => <DetailRow key={row.evidence_sha256}
            row={row} expanded={expanded.has(row.evidence_sha256)}
            onToggle={() => toggle(row.evidence_sha256)} />)
            : <p className="drift-placeholder">No review differences match the selected filters.</p>}
          {pageCount > 1 && <nav className="drift-pages" aria-label="Drift result pages">
            <button type="button" disabled={currentPage <= 1}
              onClick={() => setPage(x => Math.max(1, x - 1))}>Previous</button>
            <span>Page {currentPage} of {pageCount}</span>
            <button type="button" disabled={currentPage >= pageCount}
              onClick={() => setPage(x => Math.min(pageCount, x + 1))}>Next</button>
          </nav>}
        </section>
        <details className="drift-limitations"><summary>Interpretation limits</summary>
          <ul>{audit.limitations.map(item => <li key={item}>{item}</li>)}</ul>
        </details>
      </section>}
    </main>
    <footer>Local evidence review · No cloud processing · Not issuer-authenticated</footer>
  </div>;
}
