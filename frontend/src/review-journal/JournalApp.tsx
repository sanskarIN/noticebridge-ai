/** Offline inspection and reconciliation of reviewer event histories.
 * This screen does not modify human decisions or attest independence. Those
 * actions belong in the blinded source-review workflow or the manual CLI.
 * No automatic upload, network call, localStorage or cookie is involved.
 */
import { useCallback, useMemo, useRef, useState, type ChangeEvent } from 'react';
import type { ReviewPacket } from '../independent-review/types.ts';
import { loadReviewPacket } from '../independent-review/crypto.ts';
import { loadJsonFile } from '../independent-review/json.ts';
import {
  type JournalContext, type JournalEvent, type ReviewJournal,
  type JournalState, completedJournalSubmission, journalSummary,
  mergeJournalForks, restoreJournal,
} from './journal.ts';
import './journal.css';

const MAX_JSON = 16 * 1024 * 1024;
const TABS = ['History', 'Progress', 'Fork comparison'] as const;
type Tab = typeof TABS[number];
type LoadedJournal = { name: string; state: JournalState; summary: Awaited<ReturnType<typeof journalSummary>> };
type ForkSlot = 'base' | 'first' | 'second';

const actionNames: Record<JournalEvent['action'], string> = {
  decide: 'Source decision updated',
  clear: 'Review case cleared',
  note: 'Private note revised',
  attest: 'Independence attested by reviewer',
  revoke: 'Prior attestation revoked',
};

function shorten(value: string): string {
  return value.length > 22 ? `${value.slice(0, 12)}…${value.slice(-9)}` : value;
}

function safeError(cause: unknown): string {
  if (cause instanceof Error) return cause.message.slice(0, 220);
  return 'The local evidence file could not be verified';
}

function downloadJson(filename: string, data: unknown): void {
  // Private user data stays inside the current browser. No network request.
  const blob = new Blob([JSON.stringify(data, null, 2) + '\n'], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  try {
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

function FilePick({ label, note, onLoad, disabled, accept = '.json' }: {
  label: string;
  note?: string;
  onLoad: (file: File) => Promise<void>;
  disabled?: boolean;
  accept?: string;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function change(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.currentTarget.value = '';
    if (!file) return;
    setBusy(true);
    setError('');
    try { await onLoad(file); }
    catch (cause) { setError(safeError(cause)); }
    finally { setBusy(false); }
  }
  return <div className="journal-pick">
    <div className="journal-pick-label">
      <strong>{label}</strong>
      {note && <small>{note}</small>}
    </div>
    <input ref={inputRef} type="file" accept={accept} onChange={change}
      disabled={disabled || busy} aria-label={label} />
    {error && <p role="alert" className="journal-error">{error}</p>}
    {busy && <p role="status">Validating locally…</p>}
  </div>;
}

function OutcomeBars({ counts, total }: { counts: Record<string, number>; total: number }) {
  const entries = Object.entries(counts).sort(([a], [b]) => a.localeCompare(b));
  return <div className="journal-bars">
    {entries.map(([name, count]) => <div className="journal-bar" key={name}>
      <div className="journal-bar-meta"><span>{name.replaceAll('_', ' ')}</span>
        <strong>{count}</strong></div>
      <div className="journal-meter" role="meter" aria-label={name.replaceAll('_', ' ')}
        aria-valuemin={0} aria-valuemax={Math.max(total, 1)} aria-valuenow={count}>
        <div style={{ width: `${total ? 100 * count / total : 0}%` }} />
      </div>
    </div>)}
  </div>;
}

function ReviewSequence({ journal, packet }: { journal: ReviewJournal; packet: ReviewPacket }) {
  const [filter, setFilter] = useState<'all' | JournalEvent['action']>('all');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const shown = useMemo(() => journal.events.filter(event =>
    (filter === 'all' || event.action === filter) &&
    (search === '' || event.case_id?.includes(search.trim().toLowerCase()) ||
      String(event.sequence) === search.trim())
  ), [journal.events, filter, search]);
  const pageCount = Math.max(1, Math.ceil(shown.length / 25));
  const index = Math.min(page - 1, pageCount - 1);
  const rows = shown.slice(index * 25, (index + 1) * 25);
  const caseSet = new Set(packet.cases.map(item => item.case_id));
  return <section aria-labelledby="history-heading">
    <div className="journal-section-heading"><div>
      <h2 id="history-heading">Append-only review history</h2>
      <p>Event digests are locally checked against the imported packet and their predecessors.</p>
    </div></div>
    <div className="journal-controls">
      <label>Event type<select value={filter} onChange={event => { setFilter(event.target.value as typeof filter); setPage(1); }}>
        <option value="all">All events</option>
        {Object.entries(actionNames).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
      </select></label>
      <label>Case or sequence<input type="search" value={search} maxLength={64}
        onChange={event => { setSearch(event.target.value); setPage(1); }}
        placeholder="case-… or sequence" /></label>
    </div>
    <p role="status" className="journal-list-count">
      {shown.length} matching {shown.length === 1 ? 'event' : 'events'} · {journal.events.length} total
    </p>
    {rows.length ? <ol className="journal-events" start={index * 25 + 1}>
      {rows.map(event => <li key={event.sequence}>
        <div className="journal-event-top">
          <strong>#{event.sequence} · {actionNames[event.action]}</strong>
          <code>{shorten(event.event_sha256)}</code>
        </div>
        <div className="journal-event-detail">
          {event.case_id ? <span>Case: <code>{event.case_id}</code></span> :
            <span>Whole-review event</span>}
          <span>{event.case_id && caseSet.has(event.case_id)
            ? 'Case binding verified' : event.case_id ? 'Invalid case' : 'Source packet bound'}</span>
        </div>
        {event.action === 'decide' && <p>Recorded classification: <strong>
          {String(event.payload.relation).replaceAll('_', ' ')}</strong></p>}
        {event.action === 'note' && <p>Private note edit recorded; content hidden in history view.</p>}
      </li>)}
    </ol> : <p>No history events match the current filters.</p>}
    {pageCount > 1 && <nav aria-label="History pages" className="journal-pagination">
      <button type="button" disabled={index <= 0} onClick={() => setPage(Math.max(1, index))}>Previous</button>
      <span>Page {index + 1} of {pageCount}</span>
      <button type="button" disabled={index >= pageCount - 1} onClick={() => setPage(index + 2)}>Next</button>
    </nav>}
  </section>;
}

function ProgressDetails({ loaded }: { loaded: LoadedJournal }) {
  const { summary, state } = loaded;
  const incomplete = state.submission.decisions.filter(row => row.relation === 'unanswered');
  return <section aria-labelledby="progress-heading">
    <h2 id="progress-heading">Human review progress</h2>
    <p>These counts describe locally saved labels. They do not prove reviewer identity,
      reviewer independence, official source authenticity, or labeling correctness.</p>
    <div className="journal-metrics">
      <div><strong>{summary.total_cases}</strong><span>Total cases</span></div>
      <div><strong>{summary.answered_cases}</strong><span>Answered</span></div>
      <div><strong>{summary.total_cases - summary.answered_cases}</strong><span>Unanswered</span></div>
      <div><strong>{summary.event_count}</strong><span>History events</span></div>
    </div>
    <h3>Recorded source judgments</h3>
    <OutcomeBars counts={summary.relation_counts} total={summary.total_cases} />
    <h3>PDF inspection status</h3>
    <OutcomeBars counts={summary.inspection_counts} total={summary.total_cases} />
    <h3>Cases awaiting a review decision</h3>
    {incomplete.length > 0 ? <ul className="journal-case-list">
      {incomplete.slice(0, 50).map(row => <li key={row.case_id}><code>{row.case_id}</code></li>)}
    </ul> : <p>Every imported source case has a recorded decision.</p>}
    {incomplete.length > 50 && <p>{incomplete.length - 50} more unanswered cases are not displayed.</p>}
    <p className="journal-attestation"><strong>Explicit human attestation:</strong>{' '}
      {summary.independence_attested ? 'Recorded in final event' : 'Not currently valid'}</p>
  </section>;
}

function ForkComparison({ context }: { context: JournalContext }) {
  const [forks, setForks] = useState<Partial<Record<ForkSlot, LoadedJournal>>>({});
  const [result, setResult] = useState<ReviewJournal | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const all = forks.base && forks.first && forks.second;
  const changed = useCallback(async (slot: ForkSlot, file: File) => {
    if (file.size > MAX_JSON) throw new Error('Private journal file exceeds size budget');
    const { value } = await loadJsonFile(file, MAX_JSON);
    const state = await restoreJournal(value, context);
    const summary = await journalSummary(state.journal, context);
    setForks(previous => ({ ...previous, [slot]: { name: file.name, state, summary } }));
    setResult(null);
    setError('');
  }, [context]);

  async function merge() {
    if (!all) return;
    setBusy(true);
    setError('');
    try {
      setResult(await mergeJournalForks(
        forks.base!.state.journal, forks.first!.state.journal,
        forks.second!.state.journal, context,
      ));
    } catch (cause) {
      setResult(null);
      setError(safeError(cause));
    } finally { setBusy(false); }
  }
  return <section aria-labelledby="fork-heading">
    <h2 id="fork-heading">Reconcile two offline history forks</h2>
    <p>Choose a shared base and two separately edited copies of the <strong>same reviewer’s</strong>{' '}
      journal. Edits to the same case are treated as conflicts requiring manual resolution.
      Prior attestations are never carried into a merged history.</p>
    <div className="journal-fork-grid">
      {(['base', 'first', 'second'] as const).map(slot => <div key={slot}>
        <FilePick label={slot === 'base' ? 'Shared base journal' : `${slot} edited journal`}
          note={forks[slot] ? `${forks[slot]?.summary.event_count} verified events` :
            'Select local JSON history'} onLoad={file => changed(slot, file)} />
      </div>)}
    </div>
    <div className="journal-actions"><button type="button" onClick={() => void merge()}
      disabled={!all || busy}>Check and merge disjoint edits</button></div>
    {error && <p role="alert" className="journal-error">{error}</p>}
    {result && <div className="journal-result" role="status">
      <strong>Forks merged into a new unsigned history.</strong>
      <p>It contains {result.events.length} event(s). A reviewer must inspect the merged
        content and explicitly re-attest before any completed submission.</p>
      <button type="button" onClick={() => downloadJson('noticebridge-merged-journal.json', result)}>
        Save private merged JSON
      </button>
    </div>}
  </section>;
}

export default function JournalApp() {
  const [context, setContext] = useState<JournalContext | null>(null);
  const [loaded, setLoaded] = useState<LoadedJournal | null>(null);
  const [tab, setTab] = useState<Tab>('History');
  const [error, setError] = useState('');

  async function packetLoad(file: File) {
    const session = await loadReviewPacket(file);
    setContext({ packet: session.packet, packetSha256: session.packetSha256 });
    setLoaded(null);
    setError('');
  }

  async function journalLoad(file: File) {
    if (!context) throw new Error('Load a matching blinded packet first');
    if (file.size > MAX_JSON) throw new Error('Private journal exceeds 16 MiB');
    const { value } = await loadJsonFile(file, MAX_JSON);
    const state = await restoreJournal(value, context);
    const summary = await journalSummary(state.journal, context);
    setLoaded({ name: file.name, state, summary });
    setTab('History');
    setError('');
  }

  async function exportSubmission() {
    if (!loaded || !context) return;
    setError('');
    try {
      const form = await completedJournalSubmission(loaded.state.journal, context);
      downloadJson('noticebridge-completed-human-review.json', form);
    } catch (cause) { setError(safeError(cause)); }
  }

  return <div className="journal-app">
    <header className="journal-header">
      <div className="journal-brand"><span aria-hidden="true">N↗</span>
        <div><strong>NoticeBridge AI</strong><small>Independent review · Local history inspector</small></div>
      </div>
      <nav aria-label="Project workspaces"><a href="/independent-review.html">Review sources</a>
        <a href="/readiness.html">Readiness dashboard</a>
        <a href="/">Compare PDFs</a></nav>
    </header>
    <main>
      <section className="journal-intro" aria-labelledby="intro-heading">
        <p className="journal-kicker">PRIVATE · OFFLINE · SOURCE-BOUND</p>
        <h1 id="intro-heading">Review history you can verify.</h1>
        <p>Inspect a human reviewer’s append-only decision history, track progress and safely
          reconcile disjoint edits. This page does not ask an AI to decide what a PDF means.</p>
        <div className="journal-disclaimer" role="note">
          <strong>Important:</strong> Hash chains detect alterations relative to a trusted earlier
          record. They cannot authenticate the reviewer, prove independent inspection,
          authenticate the notice issuer or validate official deadlines.
        </div>
      </section>
      <section className="journal-import" aria-labelledby="import-heading">
        <h2 id="import-heading">1. Import the blinded packet</h2>
        <FilePick label="Blinded review packet JSON" note="No machine status or model labels"
          onLoad={packetLoad} />
        {context && <p role="status" className="journal-confirmation">
          Packet checked · {context.packet.cases.length} source cases ·
          PDF hashes {shorten(context.packet.source_fingerprints.original)} and{' '}
          {shorten(context.packet.source_fingerprints.revised)}
        </p>}
        <h2>2. Verify a local review journal</h2>
        <FilePick label="Review journal JSON" note="The event chain is reverified from genesis"
          disabled={!context} onLoad={journalLoad} />
      </section>
      {context && <section className="journal-workbench" aria-label="Private history workbench">
        {loaded && <>
          <div className="journal-summary-heading">
            <div><p className="journal-kicker">VERIFIED LOCAL STRUCTURE</p>
              <h2>{loaded.name}</h2>
              <p>Reviewer pseudonym: <code>{loaded.state.journal.reviewer_pseudonym}</code></p>
              <p>Chain head: <code>{shorten(loaded.state.journal.head_sha256)}</code></p>
            </div>
            <div className="journal-actions">
              <button type="button" onClick={() => downloadJson(
                'noticebridge-review-summary.json', loaded.summary)}>Export quote-free summary</button>
              <button type="button" onClick={() => void exportSubmission()}
                disabled={!loaded.summary.independence_attested}>Export completed submission</button>
            </div>
          </div>
          {error && <p role="alert" className="journal-error">{error}</p>}
          <nav className="journal-tabs" aria-label="Review history sections">
            {TABS.map(name => <button key={name} type="button" onClick={() => setTab(name)}
              aria-current={tab === name ? 'page' : undefined}>
              {name}
            </button>)}
          </nav>
          {tab === 'History' && <ReviewSequence journal={loaded.state.journal} packet={context.packet} />}
          {tab === 'Progress' && <ProgressDetails loaded={loaded} />}
        </>}
        {(tab === 'Fork comparison' || !loaded) && <ForkComparison key={context.packetSha256} context={context} />}
      </section>}
    </main>
    <footer><span>NoticeBridge AI · Apache-2.0</span>
      <span>These local files may contain private reviewer information. Store them securely.</span>
    </footer>
  </div>;
}
