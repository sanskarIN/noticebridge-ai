/** Offline, independent human source-review workbench.
 *
 * It is a separate page from the machine findings UI so a reviewer can inspect
 * a blinded source packet without seeing the engine's status or suggestions.
 * No cloud calls, local storage, cookies, or automatic uploads are used.
 */
import { lazy, Suspense, useEffect, useMemo, useRef, useState,
  type ChangeEvent, type FormEvent } from 'react';
import { getDocument, GlobalWorkerOptions } from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import type {
  DocumentFile, Filter, PacketSession, Relation, ReviewCase, ReviewDecision,
  Role,
} from './types.ts';
import {
  CHANGE_KIND_LABELS, CHANGE_KINDS, RELATION_HELP, RELATIONS, ROLES,
  MAX_NOTE_CHARACTERS,
} from './types.ts';
import { loadReviewPacket, sourceFileSummary, verifySourceFile,
  verifySourceSet } from './crypto.ts';
import { blankForm, createDraft, editDecision, exportableDraft, filteredCases,
  markVisited, progress, restoreDraft, reviewWarning, setAttestation,
  type Draft } from './forms.ts';
import { loadReviewDraft, serializeReview } from './export.ts';
import { reviewerPseudonym } from './validate.ts';
import { loadHandoff } from '../review-handoff/browser.ts';
import './review.css';

const PdfEvidencePreview = lazy(() => import('../PdfEvidencePreview'));
GlobalWorkerOptions.workerSrc = workerUrl;

const manualLimitations = [
  'These extracted quotations do not prove that a PDF is official or current.',
  'A human assessment is not an authenticated signature or policy determination.',
  'An unreadable scan or a single quoted side cannot establish a verified change.',
];

type Preview = { role: Role; page: number; label: string };

function labelForRelation(value: Relation): string {
  switch (value) {
    case 'unanswered': return 'Not answered';
    case 'material_change': return 'Material difference seen in both sources';
    case 'same_requirement': return 'Same requirement, no material difference';
    case 'unrelated_passages': return 'Unrelated source passages';
    case 'insufficient_context': return 'Insufficient context';
    case 'unreadable_source': return 'Source unreadable or uncheckable';
  }
}

function downloadPrivateJson(filename: string, contents: string): void {
  const blob = new Blob([contents], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function openPdf(bytes: Uint8Array) {
  const task = getDocument({
    data: bytes, useSystemFonts: false, enableXfa: false, isEvalSupported: false,
  });
  try { return await task.promise; }
  catch (cause) { await task.destroy(); throw cause; }
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function SourceCard({ item, onPreview }: {
  item: ReviewCase['source_references'][number];
  onPreview: (role: Role, page: number, label: string) => void;
}) {
  return <article className="review-source-card">
    <div className="review-source-meta">
      <div><strong>{item.role === 'original' ? 'Original PDF' : 'Updated PDF'}</strong>
        <span>{item.filename} · page {item.page}</span></div>
      <span className={item.extraction === 'ocr' ? 'review-ocr' : 'review-native'}>
        {item.extraction === 'ocr' ? 'OCR text — verify visually' : 'Native PDF text'}
      </span>
    </div>
    <blockquote>{item.quote}</blockquote>
    <button type="button" onClick={() => onPreview(item.role, item.page, item.filename)}>
      Inspect source PDF page
    </button>
  </article>;
}

function DecisionEditor({ packetCase, decision, onEdit }: {
  packetCase: ReviewCase;
  decision: ReviewDecision;
  onEdit: (changes: Partial<ReviewDecision>) => void;
}) {
  const roles = new Set(packetCase.source_references.map(item => item.role));
  const both = roles.size === 2;
  const relationChoices = both ? RELATIONS :
    RELATIONS.filter(value => ['unanswered', 'insufficient_context', 'unreadable_source'].includes(value));
  const warnings = reviewWarning(decision, packetCase);
  return <section className="review-decision-editor" aria-labelledby="decision-heading">
    <h3 id="decision-heading">Your independent assessment</h3>
    <p>Choose only what you personally verified in the PDFs. The review packet contains no engine verdict.</p>
    <div className="review-fields">
      <label>
        <span>Relationship of source passages</span>
        <select value={decision.relation} onChange={event =>
          onEdit({ relation: event.target.value as Relation })}>
          {relationChoices.map(relation => <option key={relation} value={relation}>
            {labelForRelation(relation)}
          </option>)}
        </select>
      </label>
      <label>
        <span>Change category</span>
        <select value={decision.change_kind} disabled={decision.relation !== 'material_change'}
          onChange={event => onEdit({ change_kind: event.target.value as ReviewDecision['change_kind'] })}>
          {CHANGE_KINDS.filter(kind => decision.relation === 'material_change'
            ? kind !== 'none' : kind === 'unknown' || kind === 'none').map(kind =>
            <option key={kind} value={kind}>{CHANGE_KIND_LABELS[kind]}</option>)}
        </select>
      </label>
      <label>
        <span>Direct PDF inspection completed</span>
        <select value={decision.inspection}
          disabled={['material_change', 'same_requirement', 'unrelated_passages', 'unanswered']
            .includes(decision.relation)}
          onChange={event => onEdit({ inspection: event.target.value as ReviewDecision['inspection'] })}>
          <option value="not_checked">No pages checked</option>
          <option value="partially_checked">Only some pages/context checked</option>
          {both && <option value="both_pages_checked">Both source roles checked</option>}
        </select>
      </label>
    </div>
    <p className="review-relation-help">{RELATION_HELP[decision.relation]}</p>
    <label className="review-note">
      <span>Private reviewer notes (optional, max {MAX_NOTE_CHARACTERS} characters)</span>
      <textarea rows={4} value={decision.note} maxLength={MAX_NOTE_CHARACTERS}
        placeholder="Record page context, table headings, missing images, or reasons for uncertainty."
        onChange={event => onEdit({ note: event.target.value })} />
    </label>
    {!!warnings.length && <ul className="review-case-warnings">
      {warnings.map(warning => <li key={warning}>{warning}</li>)}
    </ul>}
  </section>;
}

function FileInput({ id, label, accept, onFile, disabled, details }: {
  id: string; label: string; accept: string; disabled?: boolean;
  onFile: (file: File) => void; details?: string;
}) {
  return <label className="review-file-input" htmlFor={id}>
    <strong>{label}</strong>
    {details && <span>{details}</span>}
    <input id={id} type="file" accept={accept} disabled={disabled}
      onChange={(event: ChangeEvent<HTMLInputElement>) => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = '';
        if (file) onFile(file);
      }} />
  </label>;
}

function ReviewProgress({ value }: { value: ReturnType<typeof progress> }) {
  return <div className="review-progress-overview" aria-live="polite">
    <div><strong>{value.answered}/{value.cases}</strong><span>Decisions recorded</span></div>
    <div><strong>{value.unanswered}</strong><span>Pending decisions</span></div>
    <div><strong>{value.uncertain}</strong><span>Explicitly uncertain</span></div>
    <div><strong>{value.visited}</strong><span>Cases visited</span></div>
  </div>;
}

export default function IndependentReviewApp() {
  const [session, setSession] = useState<PacketSession | null>(null);
  const [sources, setSources] = useState<Partial<Record<Role, DocumentFile>>>({});
  const [reviewerName, setReviewerName] = useState('');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [caseId, setCaseId] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>('all');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [exported, setExported] = useState(false);
  const requestSequence = useRef(0);
  const reviewEditSequence = useRef(0);
  const previewBackRef = useRef<HTMLButtonElement | null>(null);
  const activeCaseRef = useRef<HTMLElement | null>(null);

  // A different packet always invalidates the attached source files, human
  // decisions, open viewer, and any prior session result. No local persistence.
  async function importPacket(file: File) {
    const token = ++requestSequence.current;
    setBusy(true);
    setNotice('');
    setSession(null);
    setSources({});
    setDraft(null);
    setReviewerName('');
    setPreview(null);
    setExported(false);
    try {
      const loaded = await loadReviewPacket(file);
      if (token !== requestSequence.current) return;
      setSession(loaded);
      setNotice(`Loaded ${loaded.packet.cases.length} cases. Upload the exact two source PDFs.`);
    } catch (error) {
      if (token === requestSequence.current) {
        setNotice(errorMessage(error, 'Unable to validate this review packet'));
      }
    } finally {
      if (token === requestSequence.current) setBusy(false);
    }
  }

  async function importBundledSources(file: File) {
    // Check the strict four-member ZIP, all three hashes, and the exact PDF
    // page counts before making the packet available for a human review.
    // Never display a partially imported bundle after any validation failure.
    const token = ++requestSequence.current;
    setBusy(true);
    setSession(null);
    setSources({});
    setDraft(null);
    setReviewerName('');
    setPreview(null);
    setExported(false);
    setNotice('');
    try {
      const bundle = await loadHandoff(file);
      const verified = await loadReviewPacket(bundle.packetFile);
      if (verified.packetSha256 !== bundle.packetSha256) {
        throw new Error('The blinded packet fingerprint differs from the archive');
      }
      const original = await verifySourceFile(verified, 'original', bundle.original, openPdf);
      const revised = await verifySourceFile(verified, 'revised', bundle.revised, openPdf);
      if (token !== requestSequence.current) return;
      setSession(verified);
      setSources({original, revised});
      setNotice(`Loaded ${verified.packet.cases.length} blinded source cases and two locally verified PDFs. Verify the issuer separately.`);
    } catch (cause) {
      if (token === requestSequence.current) {
        setNotice(errorMessage(cause, 'Unable to verify the blinded PDF handoff'));
      }
    } finally {
      if (token === requestSequence.current) setBusy(false);
    }
  }

  async function addSource(role: Role, file: File) {
    if (!session) return;
    const token = ++requestSequence.current;
    setBusy(true);
    setNotice('');
    setSources(existing => ({ ...existing, [role]: undefined }));
    try {
      const item = await verifySourceFile(session, role, file, openPdf);
      if (token !== requestSequence.current) return;
      setSources(previous => ({ ...previous, [role]: item }));
      setNotice(`${role} source fingerprint and PDF page count match the packet. This does not verify the issuer.`);
    } catch (error) {
      if (token === requestSequence.current) {
        setNotice(errorMessage(error, `Unable to check the ${role} PDF`));
      }
    } finally {
      if (token === requestSequence.current) setBusy(false);
    }
  }

  function beginReview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!session || !verifySourceSet(session, sources) || busy) return;
    try {
      reviewerPseudonym(reviewerName);
      const form = blankForm(session.packet, session.packetSha256, reviewerName);
      setDraft(createDraft(form));
      setCaseId(session.packet.cases[0]?.case_id ?? null);
      setNotice(session.packet.cases.length ? '' : 'The packet has no reviewable cases.');
      setExported(false);
    } catch (error) {
      setNotice(errorMessage(error, 'Invalid reviewer pseudonym'));
    }
  }

  function selectCase(id: string) {
    if (!draft || !session) return;
    reviewEditSequence.current += 1;
    setDraft(current => current ? markVisited(current, id, session.packet) : current);
    setCaseId(id);
    setPreview(null);
    setNotice('');
    activeCaseRef.current?.focus();
  }

  function changeDecision(changes: Partial<ReviewDecision>) {
    if (!session || !draft || !caseId) return;
    reviewEditSequence.current += 1;
    try {
      setDraft(current => current ? editDecision(current, session.packet, caseId, changes) : current);
      setExported(false);
      setNotice('');
    } catch (error) {
      setNotice(errorMessage(error, 'Decision was not accepted'));
    }
  }

  function save(mode: 'draft' | 'complete') {
    if (!session || !draft) return;
    reviewEditSequence.current += 1;
    try {
      const checked = exportableDraft(draft, session.packet, session.packetSha256, mode);
      const file = serializeReview(checked, session.packet, session.packetSha256,
        { complete: mode === 'complete' });
      downloadPrivateJson(file.filename, file.contents);
      setExported(true);
      setNotice(mode === 'complete'
        ? 'Review submission saved locally. Send it privately to the coordinator; nothing was uploaded.'
        : 'Draft saved locally. It cannot be reconciled until explicitly completed and attested.');
    } catch (error) {
      setNotice(errorMessage(error, 'Could not export the review form'));
    }
  }

  async function restore(file: File) {
    if (!session || !draft) return;
    const token = ++requestSequence.current;
    const editSequence = reviewEditSequence.current;
    setBusy(true);
    setNotice('');
    try {
      const loaded = await loadReviewDraft(file, session, reviewerName);
      if (token !== requestSequence.current || editSequence !== reviewEditSequence.current) return;
      const restored = restoreDraft(loaded, session.packet, session.packetSha256,
        reviewerName);
      if (token !== requestSequence.current || editSequence !== reviewEditSequence.current) return;
      setDraft(restored);
      setCaseId(session.packet.cases[0]?.case_id ?? null);
      setExported(false);
      setNotice('The saved review draft matches this source packet. Imported answers are human records, not verified facts.');
    } catch (error) {
      if (token === requestSequence.current && editSequence === reviewEditSequence.current)
        setNotice(errorMessage(error, 'Could not load this review draft'));
    } finally {
      if (token === requestSequence.current) setBusy(false);
    }
  }

  const ready = session ? verifySourceSet(session, sources) : false;
  const chosen = draft?.form.decisions.find(item => item.case_id === caseId);
  const chosenCase = session?.packet.cases.find(item => item.case_id === caseId);
  const filtered = useMemo(() => session && draft
    ? filteredCases(session.packet, draft, filter, search) : [],
    [session, draft, filter, search]);
  const indicators = session && draft ? progress(draft, session.packet) : null;
  const previewFile = preview ? sources[preview.role]?.file : null;
  const activeIndex = filtered.findIndex(item => item.case_id === caseId);

  useEffect(() => {
    if (preview) previewBackRef.current?.focus();
  }, [preview]);

  useEffect(() => {
    if (!preview) return;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === 'Escape') setPreview(null);
    }
    document.addEventListener('keydown', closeOnEscape);
    return () => document.removeEventListener('keydown', closeOnEscape);
  }, [preview]);

  return <div className="independent-review-app">
    <header className="review-site-header">
      <div className="review-brand"><span>N↗</span><div>
        <strong>NoticeBridge AI</strong><small>Independent source review</small>
      </div></div>
      <a href="/">Back to comparison</a>
    </header>
    <main>
      <section className="review-hero" aria-labelledby="review-title">
        <p className="review-eyebrow">PRIVATE • LOCAL PDF REVIEW • NO MODEL CALLS</p>
        <h1 id="review-title">Review source evidence without machine predictions</h1>
        <p>Load a blinded case packet from the coordinator, verify the exact PDF pair, inspect each
          cited page, and save your own review decisions. Nothing is automatically uploaded.</p>
      </section>
      {!draft && <section className="review-setup" aria-labelledby="review-setup-heading">
        <h2 id="review-setup-heading">Prepare an independent review</h2>
        <div className="review-setup-grid">
          <div className="review-setup-step">
            <span className="review-step-number">01</span>
            <FileInput id="handoff-zip" label="Or load one private blinded PDF handoff ZIP"
              accept="application/zip,.zip" onFile={file => void importBundledSources(file)}
              disabled={busy} details="Verifies the packet, PDF hashes and real page counts locally; contains no coordinator labels." />
            <FileInput id="packet-file" label="Import blinded review packet"
              accept="application/json,.json" onFile={file => void importPacket(file)}
              disabled={busy} details="Use the packet JSON, never the private coordinator mapping." />
            {session && <p className="review-step-success">
              {session.packet.cases.length} cases · batch {session.packet.batch_key}
              {' · '}{session.packet.excluded_findings} additional findings excluded by the coordinator
            </p>}
          </div>
          <div className="review-setup-step">
            <span className="review-step-number">02</span>
            <h3>Verify the exact PDF sources</h3>
            <p>These PDF bytes must match the packet’s SHA-256 fingerprints and page counts.</p>
            <div className="review-source-inputs">
              {ROLES.map(role => <FileInput key={role} id={`review-pdf-${role}`}
                label={role === 'original' ? 'Original PDF' : 'Updated PDF'}
                disabled={!session || busy} accept=".pdf,application/pdf"
                onFile={file => void addSource(role, file)}
                details={session?.packet.source_roles[role].filename} />)}
            </div>
            {session && <ul className="review-checks">
              {sourceFileSummary(session, sources).map(line => <li key={line}>{line}</li>)}
            </ul>}
          </div>
          <div className="review-setup-step">
            <span className="review-step-number">03</span>
            <h3>Begin your review</h3>
            <form onSubmit={beginReview}>
              <label htmlFor="reviewer-id">Reviewer pseudonym</label>
              <input id="reviewer-id" type="text" value={reviewerName} maxLength={64}
                autoComplete="off" spellCheck={false} placeholder="Reviewer_001"
                onChange={event => setReviewerName(event.target.value)} disabled={!ready || busy} />
              <p>Use a distinct pseudonym. The application cannot verify a person’s identity.</p>
              <button className="review-primary" type="submit" disabled={!ready || busy ||
                !/^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$/u.test(reviewerName)}>
                Begin independent review
              </button>
            </form>
          </div>
        </div>
      </section>}
      {session && draft && indicators && <section className="review-workspace"
        aria-labelledby="review-workspace-title">
        <div className="review-workspace-heading">
          <div><p className="review-eyebrow">Human review in progress</p>
            <h2 id="review-workspace-title">Inspect source cases</h2>
            <p>Reviewer {reviewerName} · changes remain unverified until separate official checks.</p>
          </div>
          <button type="button" onClick={() => save('draft')}>Save private draft (JSON)</button>
        </div>
        <ReviewProgress value={indicators} />
        <div className="review-workspace-grid">
          <aside className="review-case-list" aria-label="Review case navigation">
            <label htmlFor="review-case-search">Search packet quotations</label>
            <input id="review-case-search" type="search" value={search}
              onChange={event => { setSearch(event.target.value); setPage(0); }}
              placeholder="Search source words" maxLength={150} />
            <label htmlFor="review-case-filter">Show cases</label>
            <select id="review-case-filter" value={filter}
              onChange={event => { setFilter(event.target.value as Filter); setPage(0); }}>
              <option value="all">All cases</option>
              <option value="unanswered">Needs a decision</option>
              <option value="uncertain">Uncertain or unreadable</option>
              <option value="answered">Answered cases</option>
            </select>
            <p className="review-results-count" role="status">
              {filtered.length} matching cases
            </p>
            <ol start={page * 20 + 1}>
              {filtered.slice(page * 20, page * 20 + 20).map(item => {
                const answer = draft.form.decisions.find(d => d.case_id === item.case_id);
                return <li key={item.case_id}>
                  <button type="button" className={item.case_id === caseId ? 'active' : ''}
                    aria-current={item.case_id === caseId ? 'true' : undefined}
                    onClick={() => selectCase(item.case_id)}>
                    <span>{item.case_id}</span>
                    <small>{answer ? labelForRelation(answer.relation) : 'Not answered'}</small>
                  </button>
                </li>;
              })}
            </ol>
            <div className="review-page-controls">
              <button type="button" disabled={page === 0} onClick={() => setPage(p => p - 1)}>
                Previous list
              </button>
              <button type="button" disabled={(page + 1) * 20 >= filtered.length}
                onClick={() => setPage(p => p + 1)}>Next list</button>
            </div>
          </aside>
          <div className="review-active-case">
            {chosenCase && chosen ? <article ref={activeCaseRef} tabIndex={-1}
              aria-labelledby="active-case-heading">
              <div className="review-active-case-header">
                <div><p className="review-eyebrow">Source case {activeIndex + 1} of {filtered.length}</p>
                  <h3 id="active-case-heading">{chosenCase.case_id}</h3>
                </div>
                <span className="review-case-status">{labelForRelation(chosen.relation)}</span>
              </div>
              <p className="review-case-instruction">{chosenCase.review_instruction}</p>
              <div className="review-source-cards">
                {chosenCase.source_references.map((item, i) => <SourceCard
                  key={`${item.role}-${item.page}-${i}`} item={item}
                  onPreview={(role, sourcePage, label) => setPreview({ role, page: sourcePage, label })} />)}
              </div>
              <DecisionEditor packetCase={chosenCase} decision={chosen} onEdit={changeDecision} />
              <nav className="review-case-navigation" aria-label="Navigate source cases">
                <button type="button" disabled={activeIndex <= 0}
                  onClick={() => selectCase(filtered[activeIndex - 1].case_id)}>Previous case</button>
                <button type="button" disabled={activeIndex < 0 || activeIndex >= filtered.length - 1}
                  onClick={() => selectCase(filtered[activeIndex + 1].case_id)}>Next case</button>
              </nav>
            </article> : <p className="review-empty-cases">
              No selected case matches the filter. Choose a case in the list or clear your search.
            </p>}
          </div>
        </div>
        <section className="review-finish" aria-labelledby="review-finish-heading">
          <h3 id="review-finish-heading">Complete your independent source review</h3>
          <p>The coordinator must verify that two genuinely independent people reviewed the PDF
            sources. Agreeing on a label is not proof of official notice authenticity.</p>
          <label className="review-attestation">
            <input type="checkbox" checked={draft.form.independence_attested}
              onChange={event => {
                reviewEditSequence.current += 1;
                setDraft(current => current
                  ? setAttestation(current, event.target.checked) : current);
              }} />
            <span>I manually inspected these source PDFs and recorded my own decisions without
              copying machine predictions or another reviewer’s answers.</span>
          </label>
          <div className="review-finish-actions">
            <button type="button" onClick={() => save('draft')}>Export private draft</button>
            <button type="button" className="review-primary" disabled={!indicators.readyToSubmit}
              onClick={() => save('complete')}>Export completed human review</button>
          </div>
          <p>{indicators.unanswered} decisions still need a response. Uncertain decisions count
            as answered only when explicitly selected; they are not positive confirmations.</p>
          <div className="review-restore-field">
            <FileInput id="saved-review" label="Restore a private draft for this packet"
              accept=".json,application/json" disabled={busy}
              onFile={file => void restore(file)}
              details="Exact packet hash and reviewer pseudonym must match." />
          </div>
          {exported && <p className="review-saved-notice" role="status">
            A local JSON file was prepared. Share it only through a private, deliberate channel.
          </p>}
        </section>
      </section>}
      {notice && <p role="status" className="review-notice">{notice}</p>}
      {busy && <p role="status" className="review-busy">Checking files locally…</p>}
      <aside className="review-limitations" aria-label="Source-review limitations">
        <h3>Important review boundaries</h3>
        <ul>{manualLimitations.map(line => <li key={line}>{line}</li>)}</ul>
      </aside>
    </main>
    {preview && previewFile && <div className="review-preview-backdrop" role="presentation"
      onMouseDown={event => { if (event.currentTarget === event.target) setPreview(null); }}>
      <section className="review-preview-dialog" role="dialog" aria-modal="true"
        aria-labelledby="review-preview-heading">
        <div className="review-preview-header">
          <h2 id="review-preview-heading">{preview.label} · PDF page {preview.page}</h2>
          <button ref={previewBackRef} type="button" onClick={() => setPreview(null)}>
            Close source preview (Esc)
          </button>
        </div>
        <Suspense fallback={<p role="status">Opening the local PDF viewer…</p>}>
          <PdfEvidencePreview file={previewFile} pageNumber={preview.page} />
        </Suspense>
        <p>Look at the original page pixels and surrounding context. Packet quotations are
          extraction aids, not authenticated source statements.</p>
      </section>
    </div>}
    <footer className="review-footer">NoticeBridge AI · Human review • No automatic upload • Apache-2.0</footer>
  </div>;
}
