/** Isolated, local-only UI for release engineering evidence—not deployment approval.
 *
 * Everything is imported from a user's local JSON files and processed in memory.
 * It does not use fetch, network APIs, browser storage, automatic uploads,
 * analytics or cookies. Only coarse derived summaries can be explicitly exported.
 */
import { useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react';
import { compareAssessments, changedGateDetails } from './compare.ts';
import { exportReadinessJson, exportReadinessText,
  safeComparisonSummary } from './export.ts';
import { importAssessment } from './parse.ts';
import { categories, confusionDisplay, diagnostics, failedGateSummary,
  gateSearch, GROUP_LABELS, metricsDescription, visibleValue } from './metrics.ts';
import { GATE_GROUPS, GATE_LABELS, type Assessment,
  type GateGroup, type ImportedAssessment } from './types.ts';
import './readiness.css';

type Status = 'idle' | 'loading' | 'ready' | 'failed';
type Filter = 'all' | 'passed' | 'failed';
type ComparisonMode = 'off' | 'summary' | 'all';

const usageWarnings = [
  'This page displays a locally imported engineering assessment, not current issuer verification.',
  'CI results and human-review identities are self-recorded; verify original evidence independently.',
  'No displayed pass state authorizes a release, deployment, competition submission, or user action.',
  'Private imported files remain in browser memory until this page closes or is reset.',
];

function shortHash(value: string): string {
  return `${value.slice(0, 12)}…${value.slice(-8)}`;
}

function Rate({ value, label }: { value: number | null; label: string }) {
  return <div className="readiness-rate">
    <span>{label}</span>
    <strong>{value === null ? 'Not measurable' : `${(100 * value).toFixed(1)}%`}</strong>
  </div>;
}

function Meter({ label, passed, total }: { label: string; passed: number; total: number }) {
  const percentage = total > 0 ? Math.round(100 * passed / total) : 0;
  return <div className="readiness-meter">
    <div className="readiness-meter-caption"><span>{label}</span><span>{passed}/{total}</span></div>
    <div role="progressbar" aria-label={`${label} recorded passes`} aria-valuenow={passed}
      aria-valuemin={0} aria-valuemax={total} className="readiness-meter-track">
      <div className="readiness-meter-fill" style={{ width: `${percentage}%` }} />
    </div>
  </div>;
}

function GroupOverview({ assessment, onSelect }: {
  assessment: Assessment;
  onSelect: (group: GateGroup) => void;
}) {
  return <section aria-labelledby="gate-groups-heading" className="readiness-section">
    <h2 id="gate-groups-heading">Engineering evidence groups</h2>
    <p>Counts reflect self-recorded results from a frozen test plan, not publication readiness.</p>
    <div className="readiness-groups">
      {categories(assessment).map(group =>
        <button className="readiness-group-card" type="button" key={group.group}
          onClick={() => onSelect(group.group)}
          aria-label={`Show ${GROUP_LABELS[group.group]} engineering gates`}>
          <strong>{GROUP_LABELS[group.group]}</strong>
          <Meter label="Recorded passes" passed={group.passed} total={group.total} />
          <span>{group.failed} unresolved recorded gate{group.failed === 1 ? '' : 's'}</span>
        </button>)}
    </div>
  </section>;
}

function GateTable({ assessment, group, setGroup, state, setState, query, setQuery }: {
  assessment: Assessment;
  group: GateGroup | 'all';
  setGroup: (group: GateGroup | 'all') => void;
  state: Filter;
  setState: (status: Filter) => void;
  query: string;
  setQuery: (value: string) => void;
}) {
  const filtered = gateSearch(assessment, query, group, state);
  return <section aria-labelledby="gate-table-heading" className="readiness-section">
    <div className="readiness-section-top">
      <div><h2 id="gate-table-heading">Acceptance-gate evidence</h2>
        <p>Inspect the recorded value and the predeclared requirement for every check.</p></div>
      <span role="status" aria-live="polite">{filtered.length} of {assessment.gates.length} gates shown</span>
    </div>
    <div className="readiness-filters">
      <label>Search checks
        <input type="search" value={query} placeholder="Gate name or explanation"
          onChange={event => setQuery(event.target.value)} /></label>
      <label>Group
        <select value={group} onChange={event => setGroup(event.target.value as GateGroup | 'all')}>
          <option value="all">All engineering groups</option>
          {(Object.keys(GATE_GROUPS) as GateGroup[]).map(name =>
            <option value={name} key={name}>{GROUP_LABELS[name]}</option>)}
        </select></label>
      <label>Recorded state
        <select value={state} onChange={event => setState(event.target.value as Filter)}>
          <option value="all">All states</option>
          <option value="failed">Recorded failures</option>
          <option value="passed">Recorded passes</option>
        </select></label>
      <button className="readiness-subtle-button" type="button" onClick={() => {
        setGroup('all'); setState('all'); setQuery('');
      }}>Clear filters</button>
    </div>
    <div className="readiness-table-scroll">
      <table className="readiness-table">
        <thead><tr><th scope="col">Review check</th><th scope="col">Recorded status</th>
          <th scope="col">Observed</th><th scope="col">Required</th></tr></thead>
        <tbody>{filtered.map(entry => <tr key={entry.gate}>
          <th scope="row"><strong>{GATE_LABELS[entry.gate]}</strong>
            <p>{entry.explanation}</p><code>{entry.gate}</code></th>
          <td><span className={`readiness-state ${entry.passed ? 'passed' : 'failed'}`}>
            {entry.passed ? 'Recorded pass' : 'Not satisfied'}</span></td>
          <td>{visibleValue(entry.observed)}</td>
          <td>{visibleValue(entry.required)}</td>
        </tr>)}</tbody>
      </table>
    </div>
    {!filtered.length && <p className="readiness-empty" role="status">
      No engineering evidence matches the selected filters.</p>}
  </section>;
}

function RiskReview({ assessment }: { assessment: Assessment }) {
  const risks = diagnostics(assessment);
  return <section className="readiness-section" aria-labelledby="risk-review-heading">
    <h2 id="risk-review-heading">Source-review and integration risks</h2>
    <p>These observations flag missing evidence or conflicts; they do not assign blame or certify accuracy.</p>
    {risks.length ? <ul className="readiness-diagnostics">{risks.map((risk, index) =>
      <li key={`${risk.message}-${index}`} className={`readiness-${risk.severity}`}>
        <strong>{risk.severity === 'critical' ? 'Attention required' :
          risk.severity === 'attention' ? 'Review needed' : 'Engineering note'}</strong>
        <p>{risk.message}</p>
        {risk.gate && <code>{risk.gate}</code>}
      </li>)}</ul> :
      <p className="readiness-empty">No additional rule-based diagnostic was generated.
        Human source and release review are still required.</p>}
  </section>;
}

function PairReview({ assessment }: { assessment: Assessment }) {
  const values = assessment.pair_metrics;
  return <section className="readiness-section" aria-labelledby="pair-review-heading">
    <h2 id="pair-review-heading">Comparison against resolved human labels</h2>
    <p>These values describe only the pinned, labeled evaluation set—not accuracy on every real notice.</p>
    <div className="readiness-rates"><Rate value={values.precision} label="Confirmed-pair precision" />
      <Rate value={values.recall} label="Material-change recall" /></div>
    <div className="readiness-confusion">{confusionDisplay(values).map(cell =>
      <div key={cell.key} className="readiness-cell">
        <span>{cell.key}</span><strong>{cell.count}</strong>
        <span>{cell.title}</span><small>{cell.detail}</small>
      </div>)}</div>
    <ul className="readiness-text-metrics">{metricsDescription(values).map(text =>
      <li key={text}>{text}</li>)}</ul>
  </section>;
}

function SnapshotCompare({ previous, current, mode, setMode }: {
  previous: ImportedAssessment | null;
  current: ImportedAssessment;
  mode: ComparisonMode;
  setMode: (mode: ComparisonMode) => void;
}) {
  if (!previous) return <section className="readiness-section" aria-label="Snapshot comparison">
    <h2>Compare two evidence snapshots</h2>
    <p>Import a second snapshot of the same candidate and frozen corpus to inspect regressions.</p>
  </section>;
  const assessment = compareAssessments(previous.assessment, current.assessment);
  const deltas = changedGateDetails(previous.assessment, current.assessment);
  const visible = mode === 'all' ? deltas :
    deltas.filter(item => item.kind !== 'stable');
  return <section className="readiness-section" aria-labelledby="snapshot-heading">
    <div className="readiness-section-top"><h2 id="snapshot-heading">Evidence snapshot comparison</h2>
      <label>Display
        <select value={mode} onChange={event => setMode(event.target.value as ComparisonMode)}>
          <option value="summary">Changed checks</option>
          <option value="all">Every check</option>
          <option value="off">Hide details</option>
        </select></label>
    </div>
    <p>Previous: {previous.name} ({shortHash(previous.digest)}).
      Current: {current.name} ({shortHash(current.digest)}).</p>
    {!assessment.comparable ? <p className="readiness-difference-warning" role="alert">
      <strong>Not directly comparable.</strong> {assessment.reason}
      Do not interpret changed gate totals as a measured improvement.
    </p> : <>
      <p>{assessment.reason}</p>
      <div className="readiness-compare-summary">
        <div><b>{assessment.improved.length}</b><span>Recorded improvements</span></div>
        <div><b>{assessment.regressed.length}</b><span>Recorded regressions</span></div>
        <div><b>{assessment.unchanged.length}</b><span>Unchanged checks</span></div>
      </div>
      {mode !== 'off' && <ul className="readiness-delta-list">{visible.map(change =>
        <li key={change.gate}>
          <strong>{GATE_LABELS[change.gate]}</strong>
          <span>{change.detail}</span>
        </li>)}</ul>}
      {mode !== 'off' && visible.length === 0 &&
        <p>No recorded check changed. This is not a release approval.</p>}
    </>}
  </section>;
}

function saveLocal(filename: string, type: string, text: string) {
  const source = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement('a');
  link.href = source;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(source), 1500);
}

function FileSelect({ label, onSelect, loading, id }: {
  label: string; onSelect: (file: File) => void; loading: boolean; id: string;
}) {
  return <label className="readiness-upload" htmlFor={id}>
    <strong>{label}</strong><span>Read from this device · private JSON only · 2 MiB maximum</span>
    <input type="file" id={id} accept=".json,application/json"
      disabled={loading} onChange={(event: ChangeEvent<HTMLInputElement>) => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (file) onSelect(file);
      }} />
  </label>;
}

export default function ReadinessApp() {
  const [primary, setPrimary] = useState<ImportedAssessment | null>(null);
  const [comparison, setComparison] = useState<ImportedAssessment | null>(null);
  const [status, setStatus] = useState<Status>('idle');
  const [message, setMessage] = useState('');
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState<GateGroup | 'all'>('all');
  const [state, setState] = useState<Filter>('all');
  const [comparisonMode, setComparisonMode] = useState<ComparisonMode>('summary');
  const requestRef = useRef(0);
  const resultRef = useRef<HTMLHeadingElement | null>(null);
  const uploadBusy = status === 'loading';
  const report = primary?.assessment;
  const overview = useMemo(() => report ? failedGateSummary(report) : null, [report]);

  useEffect(() => { if (status === 'ready') resultRef.current?.focus(); }, [status]);
  useEffect(() => () => { requestRef.current++; }, []);

  async function importFile(file: File, slot: 'primary' | 'comparison') {
    const sequence = ++requestRef.current;
    setStatus('loading');
    setMessage('Checking the local assessment structure…');
    try {
      const imported = await importAssessment(file);
      if (sequence !== requestRef.current) return;
      if (slot === 'primary') {
        setPrimary(imported);
        setComparison(null);
        setQuery(''); setState('all'); setGroup('all');
      } else {
        setComparison(imported);
      }
      setStatus('ready');
      setMessage(`${slot === 'primary' ? 'Primary' : 'Second'} snapshot imported and schema checked.
        Its source claims and CI status remain unverified.`);
    } catch (error) {
      if (sequence !== requestRef.current) return;
      setStatus(primary ? 'ready' : 'failed');
      setMessage(error instanceof Error ? error.message : 'Could not read assessment file');
    }
  }

  function reset() {
    requestRef.current++;
    setPrimary(null); setComparison(null);
    setMessage(''); setStatus('idle');
    setState('all'); setGroup('all'); setQuery('');
  }

  return <div className="readiness-app">
    <a className="readiness-skip" href="#readiness-main">Skip to assessment</a>
    <header className="readiness-header">
      <div className="readiness-brand"><span className="readiness-brand-mark">N↗</span>
        <span>NoticeBridge AI · Evidence QA</span></div>
      <nav aria-label="Repository pages"><a href="/">Compare PDFs</a>
        <a href="/independent-review.html">Independent review</a></nav>
    </header>
    <main id="readiness-main">
      <section className="readiness-hero">
        <p className="readiness-eyebrow">Private local analysis · English-first</p>
        <h1>Engineering readiness review</h1>
        <p>Inspect acceptance thresholds, disagreements, source-corpus risks, and
          comparison regressions without uploading a private evaluation file.</p>
        <div className="readiness-hero-warning" role="note">
          <strong>No release permission is granted.</strong> Every imported pass remains
          self-recorded and requires independent verification before publishing.
        </div>
      </section>
      <section aria-labelledby="readiness-upload-heading" className="readiness-section">
        <h2 id="readiness-upload-heading">Load a local engineering assessment</h2>
        <p>Use JSON exported by the offline <code>noticebridge.release_gate_cli</code>
          assessment command. Files are parsed in this browser tab only.</p>
        <div className="readiness-upload-grid">
          <FileSelect id="readiness-primary-file" label="Import assessment"
            loading={uploadBusy} onSelect={file => { void importFile(file, 'primary'); }} />
          {primary && <FileSelect id="readiness-compare-file" label="Import second snapshot (optional)"
            loading={uploadBusy} onSelect={file => { void importFile(file, 'comparison'); }} />}
        </div>
        <div className="readiness-upload-actions">
          {primary && <button type="button" className="readiness-subtle-button"
            onClick={reset}>Clear imported data</button>}
        </div>
        {message && <p role={status === 'failed' ? 'alert' : 'status'}
          className={`readiness-message ${status}`}>{message}</p>}
      </section>
      {report && overview && <>
        <section className="readiness-summary" aria-labelledby="readiness-summary-heading">
          <div className="readiness-section-top"><div>
            <p className="readiness-eyebrow">Local assessment only</p>
            <h2 id="readiness-summary-heading" ref={resultRef} tabIndex={-1}>
              {report.candidate_reference}</h2>
          </div><span className="readiness-not-approved">Release not approved</span></div>
          <p className="readiness-hash">Plan: <code>{shortHash(report.plan_sha256)}</code> ·
            Corpus: <code>{shortHash(report.corpus_sha256)}</code></p>
          <div className="readiness-summary-grid">
            <div><strong>{overview.passed}<small> / {overview.total}</small></strong>
              <span>Recorded gate passes</span></div>
            <div><strong>{overview.failed}</strong><span>Unmet engineering gates</span></div>
            <div><strong>{report.human_review_cases}</strong><span>Recorded human-review cases</span></div>
            <div><strong>{report.pair_metrics.evaluated}</strong><span>Resolved cases scored</span></div>
          </div>
          <Meter label="Acceptance evidence recorded as passing"
            passed={overview.passed} total={overview.total} />
          <p className="readiness-strong-warning">Even 100% of configured engineering gates
            would not verify issuing authority, evaluation independence, or approve release.</p>
        </section>
        <GroupOverview assessment={report} onSelect={name => { setGroup(name); setState('all'); }} />
        <RiskReview assessment={report} />
        <PairReview assessment={report} />
        <GateTable assessment={report} group={group} setGroup={setGroup}
          state={state} setState={setState} query={query} setQuery={setQuery} />
        <SnapshotCompare current={primary!} previous={comparison}
          mode={comparisonMode} setMode={setComparisonMode} />
        <section className="readiness-section readiness-export" aria-labelledby="readiness-export-heading">
          <h2 id="readiness-export-heading">Export a derived engineering summary</h2>
          <p>Exports contain plan/corpus digests, gate IDs and aggregate counts—no
            source PDF passages, reviewer comments or raw human labels.</p>
          <div className="readiness-export-buttons">
            <button type="button" onClick={() => saveLocal('noticebridge-readiness-summary.json',
              'application/json', exportReadinessJson(report))}>Export summary JSON</button>
            <button type="button" onClick={() => saveLocal('noticebridge-readiness-summary.txt',
              'text/plain', exportReadinessText(report))}>Export text report</button>
            {comparison && <button type="button" onClick={() => saveLocal(
              'noticebridge-assessment-delta.json', 'application/json',
              JSON.stringify(safeComparisonSummary(comparison.assessment, report,
                compareAssessments(comparison.assessment, report)), null, 2) + '\n',
            )}>Export comparable delta summary</button>}
          </div>
        </section>
      </>}
      <section className="readiness-section readiness-limitations" aria-labelledby="readiness-limits-heading">
        <h2 id="readiness-limits-heading">What this evidence does not establish</h2>
        <ul>{usageWarnings.map(text => <li key={text}>{text}</li>)}</ul>
      </section>
    </main>
    <footer className="readiness-footer">NoticeBridge AI · Apache-2.0 · Private engineering review</footer>
  </div>;
}
