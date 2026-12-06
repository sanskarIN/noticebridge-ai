/** Entirely browser-local explorer for private cross-version notice evidence.
 *
 * The view intentionally never displays a countdown, calendar event, or
 * automatic approval. The host backend does not receive imported artifacts.
 */
import { useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react';
import { exportSummaryJson, exportSummaryText } from './export.ts';
import { aggregate, EMPTY_QUERY, filterScopes, formatDelta,
  insights, safeNarrative, stageSummary, type Query } from './metrics.ts';
import { importRevisionAudit, importRevisionIndex, reconcileIndex,
  RevisionImportError } from './parse.ts';
import { PATTERNS, PATTERN_LABELS, type RevisionAudit,
  type RevisionIndex, type Scope } from './types.ts';
import './revision.css';

type ImportRole = 'audit' | 'index';
const MAX_FILE_BYTES = 8 * 1024 * 1024;
const PAGE_SIZE = 24;

function conciseHash(value: string): string {
  return `${value.slice(0, 14)}…${value.slice(-10)}`;
}
function exportText(filename: string, content: string, type: string) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function TrustStatement() {
  return <div className="rc-trust" role="note">
    <strong>Not an official notice reader or source authority checker</strong>
    <p>All source PDFs, reviewer mapping, and reports remain unverified. A hash only binds the
      displayed local files together; it does not establish the issuing authority or latest rules.
      Verify each consequential claim directly against the issuer’s publication.</p>
  </div>;
}
function ImportPanel({ onImport, error }: {
  onImport: (role: ImportRole, file: File) => void;
  error: string;
}) {
  const choices = [
    ['audit', 'Revision audit JSON', 'noticebridge-revision-chain-audit'],
    ['index', 'Matching chain index (optional)', 'noticebridge-revision-chain-index'],
  ] as const;
  return <section className="rc-panel" aria-labelledby="rc-import-heading">
    <h2 id="rc-import-heading">Import private evidence</h2>
    <p>The files stay in this browser session. This page does not upload them, save them to
      browser storage, or request external URLs.</p>
    <div className="rc-imports">
      {choices.map(([role, label, id]) =>
        <label key={role} htmlFor={id} className="rc-upload">
          <strong>{label}</strong>
          <span>Choose a JSON file (up to 8 MiB)</span>
          <input id={id} type="file" accept=".json,application/json"
            onChange={(event: ChangeEvent<HTMLInputElement>) => {
              const file = event.target.files?.[0];
              if (file) onImport(role, file);
              event.target.value = '';
            }}/>
        </label>)}
    </div>
    {error && <p role="alert" className="rc-error">{error}</p>}
  </section>;
}
function Metrics({ audit, index }: { audit: RevisionAudit; index: RevisionIndex | null }) {
  const data = aggregate(audit);
  const values = [
    ['Comparison stages', data.stages], ['Human-mapped scopes', data.mappedScopes],
    ['Unmapped source fields', data.unmappedFields], ['Unresolved scopes', data.unresolvedScopes],
  ] as const;
  return <section className="rc-panel" aria-labelledby="rc-summary-heading">
    <div className="rc-row">
      <h2 id="rc-summary-heading">Revision evidence overview</h2>
      <span className="rc-status">{index ? 'Matching index checked' : 'Index not provided'}</span>
    </div>
    <p>Source sequence: <code>{conciseHash(audit.chain_sha256)}</code></p>
    <dl className="rc-metrics">{values.map(([label, value]) =>
      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <div className="rc-kind-summary">
      <h3>Mapped source field types</h3>
      <ul>
        <li>Date fields <strong>{data.kinds.date}</strong></li>
        <li>Time fields <strong>{data.kinds.time}</strong></li>
        <li>Fee fields <strong>{data.kinds.amount}</strong></li>
        <li>Eligibility percentages <strong>{data.kinds.percentage}</strong></li>
        <li>Eligibility ages <strong>{data.kinds.age}</strong></li>
        <li>Qualifications <strong>{data.kinds.qualification}</strong></li>
        <li>Experience requirements <strong>{data.kinds.experience}</strong></li>
        <li>Vacancy counts <strong>{data.kinds.count}</strong></li>
        <li>Instruction modalities <strong>{data.kinds.modality}</strong></li>
      </ul>
    </div>
    <div className="rc-pattern-list" aria-label="Printed source patterns">
      {PATTERNS.map(key => <div key={key}>
        <span>{PATTERN_LABELS[key]}</span><strong>{audit.pattern_counts[key]}</strong>
      </div>)}
    </div>
  </section>;
}
function Diagnostics({ audit, index }: { audit: RevisionAudit; index: RevisionIndex | null }) {
  const items = insights(audit, index);
  return <section className="rc-panel" aria-labelledby="rc-risks-heading">
    <h2 id="rc-risks-heading">Evidence still needing review</h2>
    <ul className="rc-diagnostics">{items.map(item =>
      <li className={item.severity} key={item.key}>
        <span>{item.severity === 'review' ? 'Manual inspection needed' : 'Limit of evidence'}</span>
        <p>{item.text}</p>
      </li>)}</ul>
  </section>;
}
function StageTable({ index }: { index: RevisionIndex | null }) {
  const [expanded, setExpanded] = useState(false);
  if (!index) return <section className="rc-panel" aria-labelledby="rc-stages-heading">
    <h2 id="rc-stages-heading">Source continuity</h2>
    <p>Import a matching chain index to inspect each comparison’s source fingerprint and
      recorded page counts. A source fingerprint alone does not prove authenticity.</p>
  </section>;
  const stages = stageSummary(index);
  const shown = expanded ? stages : stages.slice(0, 10);
  return <section className="rc-panel" aria-labelledby="rc-stages-heading">
    <h2 id="rc-stages-heading">Ordered source fingerprints</h2>
    <p>The updated PDF of each stage must be the same bytes as the original PDF of the next
      stage. Additional historical revisions may still be missing.</p>
    <div className="rc-scroll"><table>
      <thead><tr><th scope="col">Comparison</th><th scope="col">Original SHA-256</th>
        <th scope="col">Revised SHA-256</th><th scope="col">Findings</th>
        <th scope="col">Parsed fields</th></tr></thead>
      <tbody>{shown.map(row => <tr key={row.label}>
        <th scope="row">{row.label}</th>
        <td><code title={row.original}>{conciseHash(row.original)}</code></td>
        <td><code title={row.revised}>{conciseHash(row.revised)}</code></td>
        <td>{row.findings}</td><td>{row.fields}</td>
      </tr>)}</tbody>
    </table></div>
    {stages.length > 10 && <button type="button" onClick={() => setExpanded(value => !value)}>
      {expanded ? 'Show first ten stages' : `Show all ${stages.length} stages`}
    </button>}
  </section>;
}
function ScopeDetails({ scope, audit }: { scope: Scope; audit: RevisionAudit }) {
  const [showFingerprints, setShowFingerprints] = useState(false);
  return <div className="rc-details">
    <p><strong>Review-only interpretation:</strong> {PATTERN_LABELS[scope.pattern]}.
      {' '}{formatDelta(scope)}. No issuer authority established.</p>
    <ul>{safeNarrative(audit, scope).map(value => <li key={value}>{value}</li>)}</ul>
    {scope.uncertainty_reasons.length > 0 && <div className="rc-uncertainty">
      <strong>Why this is unresolved</strong>
      <ul>{scope.uncertainty_reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>
    </div>}
    <div className="rc-scroll"><table>
      <caption>Source references; original and updated positions are roles, not official rank</caption>
      <thead><tr><th scope="col">Stage</th><th scope="col">Finding</th>
        <th scope="col">Printed original</th><th scope="col">Printed revised</th>
        <th scope="col">Syntactically parsed</th></tr></thead>
      <tbody>{scope.source_occurrences.map((item, i) => {
        const value = scope.printed_transitions[i];
        return <tr key={`${item.stage}-${item.finding_id}`}>
          <th scope="row">{item.stage + 1}</th>
          <td><code>{item.finding_id}</code> (field {item.value_index + 1})</td>
          <td>{value.original_canonical ?? 'Unknown'}</td>
          <td>{value.revised_canonical ?? 'Unknown'}</td>
          <td>{value.syntactically_parsed ? 'Syntax only' : 'No'}</td>
        </tr>;
      })}</tbody>
    </table></div>
    <button type="button" className="rc-small" onClick={() => setShowFingerprints(v => !v)}
      aria-expanded={showFingerprints}>
      {showFingerprints ? 'Hide exact PDF fingerprints' : 'Show exact PDF fingerprints'}
    </button>
    {showFingerprints && <ul className="rc-hashes">{scope.source_hashes.map((hashes, index) =>
      <li key={index}><strong>Mapped stage {scope.source_occurrences[index].stage + 1}</strong>
        <span>Original: <code>{hashes.original}</code></span>
        <span>Updated: <code>{hashes.revised}</code></span></li>)}</ul>}
    <p className="rc-muted">Scope-note SHA-256: <code>{conciseHash(scope.scope_note_sha256)}</code>.
      The reviewer’s note is not included in this export.</p>
  </div>;
}
function Scopes({ audit, query, setQuery }: {
  audit: RevisionAudit; query: Query; setQuery: (query: Query) => void;
}) {
  const [page, setPage] = useState(1);
  const filtered = useMemo(() => filterScopes(audit, query), [audit, query]);
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const current = Math.min(page, totalPages);
  const start = (current - 1) * PAGE_SIZE;
  const shown = filtered.slice(start, start + PAGE_SIZE);
  function update(next: Partial<Query>) {
    setQuery({ ...query, ...next });
    setPage(1);
  }
  return <section className="rc-panel" aria-labelledby="rc-scopes-heading">
    <h2 id="rc-scopes-heading">Human-mapped source scopes</h2>
    <p>Each row links a person’s explicitly mapped field across comparisons. It does
      not verify that the notices concern the same official requirement.</p>
    <div className="rc-filters">
      <label>Search scope or finding
        <input type="search" value={query.search}
          onChange={event => update({ search: event.target.value })}
          placeholder="Scope name or source finding ID" /></label>
      <label>Printed pattern
        <select value={query.pattern} onChange={event =>
          update({ pattern: event.target.value as Query['pattern'] })}>
          <option value="all">All patterns</option>
          {PATTERNS.map(key => <option key={key} value={key}>{PATTERN_LABELS[key]}</option>)}
        </select></label>
      <label>Source field type
        <select value={query.kind} onChange={event =>
          update({ kind: event.target.value as Query['kind'] })}>
          <option value="all">All types</option>
          <option value="date">Date</option><option value="time">Clock time</option>
          <option value="amount">Amount / fee</option>
          <option value="percentage">Eligibility percentage</option>
          <option value="age">Eligibility age</option>
          <option value="qualification">Educational qualification</option>
          <option value="experience">Experience requirement</option>
          <option value="count">Vacancy count</option>
          <option value="modality">Instruction modality</option>
        </select></label>
      <label className="rc-check"><input type="checkbox" checked={query.onlyUncertain}
        onChange={event => update({ onlyUncertain: event.target.checked })} />
        Only unresolved / uncertain</label>
      <button type="button" onClick={() => { setQuery(EMPTY_QUERY); setPage(1); }}>
        Clear filters</button>
    </div>
    <p role="status" aria-live="polite">Showing {shown.length ? start + 1 : 0}–
      {start + shown.length} of {filtered.length} mapped scopes</p>
    {!shown.length && <p className="rc-muted">No human-mapped source scopes match these filters.</p>}
    <div className="rc-scopes">{shown.map(scope =>
      <details key={scope.scope_id} className="rc-scope">
        <summary><strong>{scope.scope_id}</strong>
          <span>{scope.value_kind}</span>
          <span>{PATTERN_LABELS[scope.pattern]}</span>
          <span>{scope.source_occurrences.length} comparison references</span></summary>
        <ScopeDetails scope={scope} audit={audit} />
      </details>)}</div>
    {totalPages > 1 && <nav className="rc-pages" aria-label="Source scope pages">
      <button type="button" disabled={current <= 1} onClick={() => setPage(current - 1)}>
        Previous</button><span>Page {current} of {totalPages}</span>
      <button type="button" disabled={current >= totalPages} onClick={() => setPage(current + 1)}>
        Next</button></nav>}
  </section>;
}

export default function RevisionChainApp() {
  const [audit, setAudit] = useState<RevisionAudit | null>(null);
  const [index, setIndex] = useState<RevisionIndex | null>(null);
  const [error, setError] = useState('');
  const [query, setQuery] = useState<Query>(EMPTY_QUERY);
  const [pending, setPending] = useState(false);
  const requestId = useRef(0);
  const resultsRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (audit) resultsRef.current?.focus(); }, [audit]);

  async function importFile(role: ImportRole, file: File) {
    const current = ++requestId.current;
    setError('');
    setPending(true);
    try {
      if (!file.name.toLowerCase().endsWith('.json') || file.size > MAX_FILE_BYTES) {
        throw new RevisionImportError('Choose a private .json artifact no larger than 8 MiB');
      }
      const text = await file.text();
      if (current !== requestId.current) return;
      if (role === 'audit') {
        const next = importRevisionAudit(text);
        if (index) reconcileIndex(next, index);
        setAudit(next);
        setQuery(EMPTY_QUERY);
      } else {
        const next = importRevisionIndex(text);
        if (audit) reconcileIndex(audit, next);
        setIndex(next);
      }
    } catch (cause) {
      if (current === requestId.current) {
        setError(cause instanceof RevisionImportError ? cause.message :
          'Could not validate the imported private file');
      }
    } finally {
      if (current === requestId.current) setPending(false);
    }
  }
  function reset() {
    requestId.current++;
    setAudit(null);
    setIndex(null);
    setError('');
    setQuery(EMPTY_QUERY);
    setPending(false);
  }
  function save(format: 'json' | 'txt') {
    if (!audit) return;
    if (format === 'json') exportText('noticebridge-revision-summary.json',
      exportSummaryJson(audit, query, index), 'application/json');
    else exportText('noticebridge-revision-summary.txt',
      exportSummaryText(audit, query, index), 'text/plain;charset=utf-8');
  }
  return <div className="rc-shell">
    <header className="rc-header"><div><a href="/" className="rc-logo">NoticeBridge AI</a>
      <p>Local evidence workbench</p></div>
      <button type="button" onClick={reset}>Clear imported files</button>
    </header>
    <main>
      <section className="rc-intro"><h1>Explore a multi-revision notice chain</h1>
        <p>Trace printed dates, times, fees, eligibility fields, vacancy counts and instruction modalities across explicitly mapped comparison stages.
          Identify possible reversals and uncertain transitions before independent manual review.</p>
      </section>
      <TrustStatement />
      <ImportPanel onImport={(role, file) => { void importFile(role, file); }} error={error} />
      {pending && <p role="status">Validating private evidence locally…</p>}
      {audit && <>
        <div className="rc-heading"><h2 tabIndex={-1} ref={resultsRef}>Source review summary</h2>
          <div><button type="button" onClick={() => save('json')}>Export filtered JSON</button>
          <button type="button" onClick={() => save('txt')}>Export text overview</button></div>
        </div>
        <Metrics audit={audit} index={index}/>
        <Diagnostics audit={audit} index={index}/>
        <StageTable index={index}/>
        <Scopes audit={audit} query={query} setQuery={setQuery}/>
      </>}
      {!audit && <p className="rc-help">Begin with an offline revision-chain audit JSON generated
        by <code>python -m noticebridge.revision_chain_cli audit</code>.
        The optional chain index provides an additional source fingerprint cross-check.</p>}
    </main>
    <footer>Private, evidence-first analysis. No official rule, eligibility, or approval implied.</footer>
  </div>;
}
