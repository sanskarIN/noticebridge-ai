import { useEffect, useMemo, useRef, useState } from 'react';
import { loadReviewPacket } from '../independent-review/crypto.ts';
import { loadJsonFile } from '../independent-review/json.ts';
import type { PacketSession } from '../independent-review/types.ts';
import {
  RoundPlanError, inspectRoundFile, loadRoundFile, roundProgress,
  validateRoundPlan, type RoundFile, type RoundPlan,
} from './plan.ts';
import './rounds.css';

type Stage = 'root' | 'plan' | 'rounds';

function safeMessage(error: unknown): string {
  if (error instanceof Error) return error.message.slice(0, 240);
  return 'Selected private review material could not be verified';
}

function shortHash(value: string): string {
  return `${value.slice(0, 12)}…${value.slice(-8)}`;
}

function download(name: string, data: unknown): void {
  const contents = JSON.stringify(data, null, 2) + '\n';
  const blob = new Blob([contents], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function FileControl({ heading, detail, onLoad, disabled = false, multiple = false }: {
  heading: string;
  detail: string;
  disabled?: boolean;
  multiple?: boolean;
  onLoad: (file: File) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);

  async function filesChanged(event: React.ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = '';
    setBusy(true);
    setError('');
    try {
      for (const file of files) {
        await onLoad(file);
      }
    } catch (cause) {
      setError(safeMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  return <div className="round-file-control">
    <label>
      <strong>{heading}</strong>
      <small>{detail}</small>
      <input ref={fileInput} type="file" accept=".json,application/json"
        multiple={multiple} disabled={busy || disabled}
        aria-describedby={error ? `${heading.replace(/\W+/gu, '-')}-error` : undefined}
        onChange={event => void filesChanged(event)} />
    </label>
    {busy && <p role="status">Verifying local JSON…</p>}
    {error && <p className="round-error" role="alert"
      id={`${heading.replace(/\W+/gu, '-')}-error`}>{error}</p>}
  </div>;
}

function Intro() {
  return <section className="round-intro" aria-labelledby="round-main-heading">
    <p className="round-eyebrow">NOTICEBRIDGE AI · PRIVATE REVIEW COORDINATION</p>
    <h1 id="round-main-heading">Verify every independent review round.</h1>
    <p>Inspect a deterministic, blinded routing plan and match each review-round packet
      to its expected source cases. Keep coordinator-only machine labels out of
      reviewer materials. This tool runs in your browser without sending imported
      documents to any web service.</p>
    <div className="round-notice" role="note">
      <strong>Important limitations.</strong> Matching hashes do not prove a reviewer’s
      identity or independence, the issuing body’s authority, or source accuracy.
      This inspector does not independently reproduce the Python assignment optimizer;
      use the offline <code>review_rounds_cli verify</code> command for exact replay.
      No automatic release approval is provided.
    </div>
  </section>;
}

function Progress({ root, plan, files, remove }: {
  root: PacketSession;
  plan: RoundPlan;
  files: readonly RoundFile[];
  remove: (digest: string) => void;
}) {
  const summary = useMemo(() => roundProgress(plan, root, files), [plan, root, files]);
  const byHash = new Map(files.map(file => [file.packetSha256, file]));
  const percent = Math.round(100 * summary.loaded_case_count /
    Math.max(1, summary.source_case_count));
  const canComplete = summary.all_assigned_cases_covered_once;
  const rows = plan.rounds.map(item => ({
    ...item, file: byHash.get(item.derived_packet_sha256),
  }));
  const [filter, setFilter] = useState<'all' | 'loaded' | 'missing'>('all');
  const [query, setQuery] = useState('');
  const visible = rows.filter(row =>
    (filter === 'all' || (filter === 'loaded') === Boolean(row.file)) &&
    (row.round_id.includes(query.trim().toLowerCase()) ||
      row.assigned_reviewer_pseudonyms.some(name =>
        name.toLowerCase().includes(query.trim().toLowerCase())))
  );

  return <section className="round-workspace" aria-labelledby="round-progress-heading">
    <div className="round-section-heading">
      <div>
        <h2 id="round-progress-heading">Review-round packet coverage</h2>
        <p>Packets must retain their exact canonical Python byte representation to
          match the stored source-bound fingerprint.</p>
      </div>
      <button type="button" disabled={!files.length}
        onClick={() => download('noticebridge-rounds-structural-audit.json', {
          ...summary,
          plan_sha256: null,
          note: 'Structural browser inspection only; run Python CLI for exact routing replay',
        })}>Export quote-free progress JSON</button>
    </div>
    <div className="round-metrics">
      <div><strong>{summary.loaded_count} / {summary.round_count}</strong><span>Packets imported</span></div>
      <div><strong>{summary.loaded_case_count} / {summary.source_case_count}</strong>
        <span>Source cases covered</span></div>
      <div><strong>{summary.missing_round_ids.length}</strong><span>Missing round packets</span></div>
      <div><strong>{plan.reviewer_pseudonyms.length}</strong><span>Reviewer pseudonyms</span></div>
    </div>
    <div className="round-progress-track" role="progressbar" aria-valuenow={percent}
      aria-valuemin={0} aria-valuemax={100} aria-label="Loaded round case coverage">
      <div style={{ width: `${percent}%` }} />
    </div>
    {canComplete ? <p className="round-ok" role="status">
      All assigned source cases have structurally matching packets.
      Manual independent review and exact routing replay are still required.
    </p> : <p role="status" className="round-pending">
      The collection is incomplete or contains a conflicting file. Do not score
      unimported rounds as reviewed.
    </p>}
    <div className="round-controls">
      <label>Filter rounds <select value={filter} onChange={event =>
        setFilter(event.target.value as typeof filter)}>
        <option value="all">All rounds</option>
        <option value="loaded">Imported</option>
        <option value="missing">Missing</option>
      </select></label>
      <label>Search IDs or reviewer pseudonyms
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} />
      </label>
    </div>
    <div className="round-table-scroll">
      <table>
        <caption>{visible.length} of {rows.length} blinded review rounds</caption>
        <thead><tr><th scope="col">Round</th><th scope="col">Source cases</th>
          <th scope="col">Assigned pseudonyms</th><th scope="col">Status</th>
          <th scope="col">Local action</th></tr></thead>
        <tbody>{visible.map(row => <tr key={row.round_id}>
          <th scope="row"><code>{row.round_id}</code></th>
          <td>{row.case_count} ({row.ocr_reference_count} OCR references)</td>
          <td>{row.assigned_reviewer_pseudonyms.map(name =>
            <code key={name}>{name} </code>)}</td>
          <td>{row.file ? <span className="round-status ready">Hash matched</span> :
            <span className="round-status pending">Not imported</span>}</td>
          <td>{row.file ? <button type="button" className="round-small"
            onClick={() => remove(row.derived_packet_sha256)}>
            Remove from inspector
          </button> : <span>Import matching packet above</span>}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <section aria-labelledby="workloads-heading">
      <h3 id="workloads-heading">Two-review assignment workload</h3>
      <p>These are planned assignments only. They do not count as completed human reviews.</p>
      <ul className="round-workloads">{summary.reviewer_workloads.map(item => <li key={item.pseudonym}>
        <code>{item.pseudonym}</code>
        <span>{item.observed} of {item.expected} assigned cases imported</span>
      </li>)}</ul>
    </section>
    <section aria-labelledby="next-heading" className="round-next">
      <h3 id="next-heading">Next verification</h3>
      <p>Run the offline routing verifier before sharing individual blinded
        packets. Reviewers then separately open <a href="/independent-review.html">
        Independent PDF Review</a> with their assigned packet and the two source PDFs.</p>
      <pre><code>python -m noticebridge.review_rounds_cli verify \
  --packet root.json --plan plan.json --rounds-dir private_rounds</code></pre>
      <p>Never send a coordinator key, machine prediction, or another reviewer’s
        completed form with an independent review assignment.</p>
    </section>
  </section>;
}

export default function RoundApp() {
  const [root, setRoot] = useState<PacketSession | null>(null);
  const [plan, setPlan] = useState<RoundPlan | null>(null);
  const [files, setFiles] = useState<RoundFile[]>([]);
  const [stage, setStage] = useState<Stage>('root');
  const [notice, setNotice] = useState('');
  const mainHeading = useRef<HTMLHeadingElement>(null);

  useEffect(() => { if (stage === 'rounds') mainHeading.current?.focus(); }, [stage]);

  async function loadRoot(file: File) {
    const result = await loadReviewPacket(file);
    setRoot(result);
    setPlan(null);
    setFiles([]);
    setStage('plan');
    setNotice(`Root packet verified with ${result.packet.cases.length} blinded source cases`);
  }

  async function loadPlan(file: File) {
    if (!root) throw new RoundPlanError('Import the root blinded packet first');
    const { value } = await loadJsonFile(file, 16 * 1024 * 1024);
    const checked = validateRoundPlan(value, root);
    setPlan(checked);
    setFiles([]);
    setStage('rounds');
    setNotice(`Review plan checked for ${checked.rounds.length} independent review rounds`);
  }

  async function loadRound(file: File) {
    if (!root || !plan) throw new RoundPlanError('Import the root packet and routing plan first');
    const next = await loadRoundFile(file);
    const assignment = inspectRoundFile(next, root, plan);
    setFiles(previous => {
      if (previous.some(row => row.packetSha256 === next.packetSha256)) return previous;
      return [...previous, next];
    });
    setNotice(`${assignment.round_id}: blinded source packet matched its assigned hash`);
  }

  return <div className="round-app">
    <header className="round-header">
      <strong>NoticeBridge <b>AI</b> · Review coordination</strong>
      <nav aria-label="Workspaces"><a href="/">PDF comparison</a>
        <a href="/independent-review.html">Independent review</a>
        <a href="/review-journal.html">History inspector</a></nav>
    </header>
    <main>
      <Intro />
      <section className="round-import" aria-labelledby="round-import-heading">
        <h2 id="round-import-heading">Import local review materials</h2>
        <ol className="round-import-steps">
          <li><FileControl heading="Root blinded review packet" detail="Source only; no coordinator key"
            onLoad={loadRoot} /></li>
          <li><FileControl heading="Blinded review routing plan" detail="Generated by the private Python routing CLI"
            disabled={!root} onLoad={loadPlan} /></li>
          <li><FileControl heading="Individual round packets" detail="Select one or several canonical round JSON files"
            disabled={!root || !plan} onLoad={loadRound} multiple /></li>
        </ol>
        {root && <p className="round-fingerprint">Source PDFs:
          <code>{shortHash(root.packet.source_fingerprints.original)}</code> and{' '}
          <code>{shortHash(root.packet.source_fingerprints.revised)}</code>
        </p>}
        {notice && <p role="status" className="round-notice-success">{notice}</p>}
      </section>
      {root && plan && <>
        <h2 className="round-visually-hidden" tabIndex={-1} ref={mainHeading}>
          Routing plan loaded
        </h2>
        <Progress root={root} plan={plan} files={files}
          remove={sha => setFiles(previous => previous.filter(item => item.packetSha256 !== sha))} />
      </>}
    </main>
    <footer><span>NoticeBridge AI · Apache-2.0</span>
      <span>Local, unverified human-review coordination. Preserve private source permissions.</span>
    </footer>
  </div>;
}
