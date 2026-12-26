import { useWorkspaceTheme } from './workspaceTheme';
import ComparisonBrief from './ComparisonBrief';
import CoverageReview, { type CoveragePage, type SelectedOcrPages } from './CoverageReview';
import ChatWorkbench from './ChatWorkbench';
import ReviewFindings from './ReviewFindings';
import ReviewRestore from './ReviewRestore';
import ShowcaseOpening from './ShowcaseOpening';
import WorkspaceNavigation from './WorkspaceNavigation';
import './showcase/opening.css';
import './conversationWorkspace.css';
import './editorWorkspace.css';
import type { DocumentRole, Evidence, Report } from './comparison';
import { serializeReviewCsv } from './exportCsv';
import { carryReviewSelections } from './restoreReview';
import { revisionTableReviews } from './tableReview';
import { lazy, Suspense, useEffect, useRef, useState, type FormEvent } from 'react';

const PdfEvidencePreview = lazy(() => import('./PdfEvidencePreview'));

type Preview = { url: string; file: File; source: CoveragePage; evidence?: Evidence };
type ComparisonSource = 'live_upload' | 'live_demo' | 'showcase';
type CompareOptions = {
  enableOcr: boolean;
  ocrPages: Record<DocumentRole, string>;
  enableSemantic: boolean;
};

const MAX_FILE_BYTES = 10 * 1024 * 1024;
const SHOWCASE_ONLY = import.meta.env.MODE === 'showcase';
const DEFAULT_OPTIONS: CompareOptions = {
  enableOcr: false, ocrPages: { original: '', revised: '' }, enableSemantic: false,
};
const WORKFLOW_STEPS = [
  { name: 'Choose PDFs', detail: 'Attach both notice versions.' },
  { name: 'Compare', detail: 'Find evidence-linked differences.' },
  { name: 'Review', detail: 'Check source pages before acting.' },
] as const;
const t = {
  title: 'Know when a notice changes.',
  detail: 'Compare two PDFs, see which deadlines and requirements changed, and open the exact source passages before you act.',
  original: 'Original notice', revised: 'Updated notice', drop: 'Select a PDF (up to 10 MiB)',
  comparisonHeading: 'Document comparison', replaceFile: '↻ Replace', browseFile: '+ Browse file',
  button: 'Compare documents', comparing: 'Comparing source passages…',
  note: "When you click Compare documents, both PDFs are sent to this site's configured comparison service. It may run on another machine. Uploads may use temporary storage during processing.",
  findings: 'Findings', impacts: 'Structured impacts',
  confirmed: 'Changes found in the text', possible: 'Possible changes',
  noFindings: 'No wording differences were identified in extractable text. This does not prove that the PDFs are equivalent.',
  insufficient: 'Comparison is inconclusive because one or both PDFs have no extractable text. Use text-selectable PDFs, or try OCR if this comparison service supports it.',
  page: 'Page', verify: 'Verify against the issuing organization before acting on a deadline or eligibility change.',
  authority: 'Authority not verified', warnings: 'Processing warnings',
  closePreview: 'Close preview', newTab: 'Open PDF in new tab', pairedPreview: 'Compare source pages',
  export: 'Export evidence report (JSON)', exportCsv: 'Export review CSV',
  invalidFile: 'Choose a nonempty PDF up to 10 MiB.',
  ocr: 'Enable server-side OCR for scanned pages',
  ocrNote: 'Requires Tesseract and the configured language data on the server. Check OCR quotations against the PDF. The limit is 12 pages per PDF.',
  ocrRecovery: 'Recover text on selected pages with OCR',
  ocrRecoveryHelp: 'Use PDF page numbers such as 1, 3–5 when the embedded text is garbled or incomplete. Selected pages use OCR only and take priority within the 12-page limit per PDF.',
  ocrOriginalPages: 'Original notice OCR pages',
  ocrRevisedPages: 'Updated notice OCR pages',
  fuzzyLimited: 'The comparison skipped some candidate pairings because the matching limit was reached. Check the source before interpreting unmatched statements.',
  tableReviewHeading: 'Revision tables need source review',
  tableReviewHelp: 'Earlier and revised columns were preserved as printed. These are not confirmed amendments. Check each notice against the issuer before acting.',
  tableReviewPage: 'Open source page',
  previewLoading: 'Preparing PDF viewer…',
  semantic: "Suggest matches with the backend's optional model (experimental)",
  semanticNote: 'Optional: sends selected unmatched text excerpts to Ollama running on the backend computer (127.0.0.1:11434). This feature does not call cloud APIs. Suggestions are unverified.',
  semanticAdded: 'The backend model suggested possible passage pairings. None are verified.',
  semanticNoCandidates: 'No unmatched category-labeled passages were eligible for model review.',
  semanticUnavailable: 'The optional backend model was unavailable; rule-based findings remain available.',
  semanticRejected: 'No suggestions from the backend model passed source verification.',
};

function readableFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

const PDF_MAGIC = [0x25, 0x50, 0x44, 0x46, 0x2d] as const;
const PDF_PREFIX_SCAN_BYTES = 64;

type SourceProblem = 'invalid_header' | 'unreadable';
type SourceProblems = Record<DocumentRole, SourceProblem | null>;
const NO_SOURCE_PROBLEMS: SourceProblems = { original: null, revised: null };

function sourceProblemMessage(role: DocumentRole, reason: SourceProblem) {
  const label = role === 'original' ? 'Original notice' : 'Updated notice';
  return reason === 'invalid_header'
    ? `${label} does not contain a valid PDF header. Choose a real PDF file.`
    : `${label} could not be read in this browser. Select the PDF again or choose another copy.`;
}

class PdfPreflightFailure extends Error {
  constructor(readonly problems: SourceProblems) {
    super(sourceProblemMessage(
      problems.original ? 'original' : 'revised',
      problems.original ?? problems.revised ?? 'unreadable',
    ));
  }
}

class ComparisonServiceFailure extends Error {
  constructor(
    message: string,
    readonly status: number | null,
    readonly retryAfterSeconds: number | null = null,
  ) {
    super(message);
  }
}

function serviceRecovery(failure: ComparisonServiceFailure): { next: string; retry: boolean } {
  const { status, retryAfterSeconds } = failure;
  if (status === null) {
    return { next: 'Check that this site has a working comparison service, then retry with these PDFs.', retry: true };
  }
  if (status === 504) {
    return { next: 'Try smaller PDFs or fewer selected OCR pages, then compare again.', retry: false };
  }
  if (status === 503 && retryAfterSeconds !== null) {
    return { next: 'Keep these PDFs selected and retry once the comparison service is ready.', retry: true };
  }
  if (status >= 500) {
    return { next: 'Check the configured comparison service before trying again. Both PDFs can stay selected.', retry: false };
  }
  return { next: 'Check the message, then replace a PDF or adjust your comparison settings before trying again.', retry: false };
}

async function checkPdfSignature(file: File, signal: AbortSignal): Promise<SourceProblem | null> {
  let bytes: Uint8Array;
  try {
    bytes = new Uint8Array(await file.slice(0, PDF_PREFIX_SCAN_BYTES).arrayBuffer());
  } catch {
    signal.throwIfAborted();
    return 'unreadable';
  }
  signal.throwIfAborted();
  let offset = 0;
  while (offset < bytes.length && [0x09, 0x0a, 0x0c, 0x0d, 0x20].includes(bytes[offset])) {
    offset += 1;
  }
  return PDF_MAGIC.every((value, index) => bytes[offset + index] === value) ? null : 'invalid_header';
}

async function requestComparison(
  original: File, revised: File, options: CompareOptions, signal: AbortSignal,
): Promise<Report> {
  const [originalProblem, revisedProblem] = await Promise.all([
    checkPdfSignature(original, signal),
    checkPdfSignature(revised, signal),
  ]);
  signal.throwIfAborted();
  if (originalProblem || revisedProblem) {
    throw new PdfPreflightFailure({ original: originalProblem, revised: revisedProblem });
  }
  const body = new FormData();
  body.append('original', original);
  body.append('revised', revised);
  body.append('enable_ocr', String(options.enableOcr));
  body.append('original_ocr_pages', options.ocrPages.original);
  body.append('revised_ocr_pages', options.ocrPages.revised);
  body.append('enable_semantic', String(options.enableSemantic));
  let response: Response;
  try {
    response = await fetch('/api/compare', {
      method: 'POST',
      body,
      signal,
      cache: 'no-store',
      credentials: 'same-origin',
      redirect: 'error',
      referrerPolicy: 'no-referrer',
    });
  } catch {
    signal.throwIfAborted();
    throw new ComparisonServiceFailure('Could not reach the comparison service.', null);
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = typeof payload?.detail === 'string'
      ? payload.detail : `Request failed (${response.status})`;
    const retryAfter = response.headers.get('Retry-After');
    const retrySeconds = retryAfter && /^\d{1,4}$/u.test(retryAfter) ? Number(retryAfter) : null;
    throw new ComparisonServiceFailure(
      response.status === 503 && retrySeconds !== null
        ? `${detail} Retry after ${retrySeconds} second${retrySeconds === 1 ? '' : 's'}.`
        : detail,
      response.status,
      response.status === 503 ? retrySeconds : null,
    );
  }
  try {
    return await response.json() as Report;
  } catch {
    signal.throwIfAborted();
    throw new ComparisonServiceFailure('The comparison service did not return a readable report.', 502);
  }
}

export default function App() {
  const [original, setOriginal] = useState<File | null>(null);
  const [revised, setRevised] = useState<File | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [comparisonSource, setComparisonSource] = useState<ComparisonSource>('live_upload');
  const [pending, setPending] = useState(false);
  const [enableOcr, setEnableOcr] = useState(false);
  const [ocrPages, setOcrPages] = useState<Record<DocumentRole, string>>({
    original: '', revised: '',
  });
  const [enableSemantic, setEnableSemantic] = useState(false);
  const [error, setError] = useState('');
  const [ocrRetryError, setOcrRetryError] = useState('');
  const [serviceFailure, setServiceFailure] = useState<ComparisonServiceFailure | null>(null);
  const [sourceProblems, setSourceProblems] = useState<SourceProblems>(NO_SOURCE_PROBLEMS);
  const [uploadErrors, setUploadErrors] = useState<Record<DocumentRole, string>>({
    original: '', revised: '',
  });
  const [dragTarget, setDragTarget] = useState<DocumentRole | null>(null);
  const [checked, setChecked] = useState<ReadonlySet<string>>(() => new Set());
  const [activePreview, setPreview] = useState<Preview[] | null>(null);
  const preview = activePreview?.length === 1 ? activePreview[0] : null;
  const comparedSources = activePreview?.length === 2 ? activePreview : null;
  const controllerRef = useRef<AbortController | null>(null);
  const closePreviewRef = useRef<HTMLButtonElement | null>(null);
  const previewDialogRef = useRef<HTMLElement | null>(null);
  const previewReturnFocusRef = useRef<HTMLElement | null>(null);
  const resultsHeadingRef = useRef<HTMLHeadingElement>(null);
  const ocrRecoveryRef = useRef<HTMLDetailsElement>(null);
  const compareButtonRef = useRef<HTMLButtonElement | null>(null);
  const liveUploadFocusOrigin = useRef<Element | null>(null);
  const [announceComparisonReady, setAnnounceComparisonReady] = useState(false);
  const [sourcesChangedNotice, setSourcesChangedNotice] = useState('');

  useEffect(() => {
    return () => { activePreview?.forEach(item => URL.revokeObjectURL(item.url)); };
  }, [activePreview]);
  useEffect(() => () => controllerRef.current?.abort(), []);
  useEffect(() => {
    if (!report) return;
    const origin = liveUploadFocusOrigin.current;
    liveUploadFocusOrigin.current = null;
    if (origin && (document.activeElement !== origin || !document.hasFocus())) {
      setAnnounceComparisonReady(true);
      return;
    }
    resultsHeadingRef.current?.focus();
  }, [report]);

  useEffect(() => {
    if (!activePreview) return;
    // Opening the dialog makes its opener inert before this effect runs.
    // Capture that element at click time, not after React updates the DOM.
    const previousFocus = previewReturnFocusRef.current;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    closePreviewRef.current?.focus();

    function onPreviewKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault();
        setPreview(null);
        return;
      }
      if (event.key !== 'Tab') return;
      const dialog = previewDialogRef.current;
      if (!dialog) return;
      const controls = Array.from(dialog.querySelectorAll<HTMLElement>(
        'button:not(:disabled), a[href], input:not(:disabled), [tabindex]:not([tabindex="-1"])'
      )).filter(element => element.getClientRects().length > 0);
      if (!controls.length) {
        event.preventDefault();
        return;
      }
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && (document.activeElement === first ||
          !dialog.contains(document.activeElement))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last ||
          !dialog.contains(document.activeElement))) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener('keydown', onPreviewKeyDown);
    return () => {
      document.removeEventListener('keydown', onPreviewKeyDown);
      document.body.style.overflow = previousOverflow;
      // A changed input can remove the finding that opened this dialog.
      // Never try to focus that deleted control or override a new focus target.
      if (previousFocus?.isConnected && document.activeElement === document.body) {
        previousFocus.focus();
      }
    };
  }, [activePreview]);

  function clearComparison() {
    // Reports are valid only for the exact pair of files AND the options used
    // at submission. Prevent stale OCR/AI findings from being re-exported
    // after the user changes any comparison input.
    controllerRef.current?.abort();
    controllerRef.current = null;
    setPending(false);
    setReport(null);
    setChecked(new Set());
    setPreview(null);
    setError('');
    setOcrRetryError('');
    setServiceFailure(null);
    liveUploadFocusOrigin.current = null;
    setAnnounceComparisonReady(false);
    setSourcesChangedNotice('');
  }

  function cancelComparison() {
    // Invalidate the current request before React processes any late response.
    controllerRef.current?.abort();
    controllerRef.current = null;
    setPending(false);
    setError('Comparison canceled in this browser. Server processing may continue; selected PDFs remain available.');
  }

  function rejectUpload(role: DocumentRole, message: string) {
    const selected = role === 'original' ? original : revised;
    const label = role === 'original' ? t.original : t.revised;
    setUploadErrors(errors => ({
      ...errors,
      [role]: label + ': ' + message + (selected ? ' Previous selection kept.' : ''),
    }));
  }

  function setSource(role: DocumentRole, file: File | null) {
    if (file && (!file.name.toLowerCase().endsWith('.pdf') || !file.size || file.size > MAX_FILE_BYTES)) {
      rejectUpload(role, t.invalidFile);
      return;
    }
    // Rejecting a candidate leaves the comparison's actual inputs untouched.
    const hadReport = Boolean(report);
    clearComparison();
    if (hadReport) {
      const label = role === 'original' ? t.original : t.revised;
      setSourcesChangedNotice(file
        ? label + ' replaced. Previous comparison cleared. Run Compare again.'
        : label + ' removed. Previous comparison cleared. Select a replacement before comparing.');
    }
    setUploadErrors(errors => ({ ...errors, [role]: '' }));
    setSourceProblems(problems => ({ ...problems, [role]: null }));
    setOcrPages(pages => ({ ...pages, [role]: '' }));
    if (role === 'original') setOriginal(file); else setRevised(file);
  }

  function swapSources() {
    if (!original || !revised || pending) return;
    // The meaning of every existing finding changes when the PDF roles flip.
    // Invalidate the request and review before changing both sources.
    const hadReport = Boolean(report);
    clearComparison();
    if (hadReport) {
      setSourcesChangedNotice('Notices swapped. Previous comparison cleared. Run Compare again.');
    }
    setOriginal(revised);
    setRevised(original);
    setUploadErrors({ original: '', revised: '' });
    setSourceProblems(problems => ({ original: problems.revised, revised: problems.original }));
    // OCR page selections belong to the PDF, not the upload-card position.
    setOcrPages(pages => ({ original: pages.revised, revised: pages.original }));
  }

  function onDropSource(role: DocumentRole, files: FileList) {
    setDragTarget(null);
    if (files.length !== 1) {
      rejectUpload(role, 'Drop exactly one PDF into each notice card.');
      return;
    }
    setSource(role, files[0]);
  }

  function openSource(...sources: [CoveragePage | Evidence] | [Evidence, Evidence]) {
    const activeElement = document.activeElement;
    openSourceFrom(activeElement instanceof HTMLElement ? activeElement : null, ...sources);
  }

  function openSourceFrom(
    opener: HTMLElement | null,
    ...sources: [CoveragePage | Evidence] | [Evidence, Evidence]
  ) {
    const selected = sources.flatMap(source => {
      const file = source.document_id === 'original' ? original : revised;
      return file ? [{ file, source }] : [];
    });
    if (selected.length !== sources.length) return;
    previewReturnFocusRef.current = opener;
    setPreview(selected.map(({ file, source }) => ({
      url: URL.createObjectURL(file), file, source,
      evidence: 'bbox' in source ? source : undefined,
    })));
  }

  function openSelectedPageOcr(role: DocumentRole) {
    const settings = ocrRecoveryRef.current;
    if (!settings) return;
    settings.open = true;
    settings.querySelector<HTMLInputElement>(`#ocr-${role}-pages`)?.focus();
  }

  function setReviewed(id: string, selected: boolean) {
    setChecked(previous => {
      const next = new Set(previous);
      if (selected) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  function downloadLocal(filename: string, type: string, contents: string) {
    const url = URL.createObjectURL(new Blob([contents], { type }));
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportReport() {
    if (!report) return;
    const payload = {
      ...report, comparison_source: comparisonSource, review: [...checked],
      exported_at: new Date().toISOString(),
    };
    downloadLocal(
      'noticebridge-evidence-report.json', 'application/json',
      JSON.stringify(payload, null, 2),
    );
  }

  function exportReviewCsv() {
    if (!report) return;
    downloadLocal(
      'noticebridge-review.csv', 'text/csv;charset=utf-8',
      serializeReviewCsv(report, checked),
    );
  }

  async function runComparison(
    source: ComparisonSource, getReport: (signal: AbortSignal) => Promise<Report>,
    retry?: { previous: Report; pages: CompareOptions['ocrPages'] },
  ) {
    if (retry) {
      setError('');
      setOcrRetryError('');
    } else clearComparison();
    if (source === 'live_upload' && !retry) {
      liveUploadFocusOrigin.current = document.activeElement;
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    setComparisonSource(source);
    setPending(true);
    try {
      const result = await getReport(controller.signal);
      if (controllerRef.current === controller) {
        if (retry) {
          setChecked(previous => carryReviewSelections(retry.previous, result, previous));
          setOcrPages(retry.pages);
          setPreview(null);
        }
        setReport(result);
      }
    } catch (cause) {
      if (controllerRef.current === controller && !controller.signal.aborted) {
        const message = cause instanceof Error ? cause.message : 'Could not compare documents';
        if (retry) {
          setOcrRetryError(message);
        } else if (source === 'live_upload' && cause instanceof PdfPreflightFailure) {
          const role = cause.problems.original ? 'original' : 'revised';
          setSourceProblems(cause.problems);
          // Keep the user's place if they moved to another control while reading.
          if (document.activeElement === compareButtonRef.current) {
            document.getElementById(role)?.focus();
          }
        } else if (source === 'live_upload' && cause instanceof ComparisonServiceFailure) {
          setServiceFailure(cause);
        } else {
          setError(message);
        }
      }
    } finally {
      if (controllerRef.current === controller) {
        setPending(false);
        controllerRef.current = null;
      }
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!original || !revised || sourceProblems.original || sourceProblems.revised || controllerRef.current) return;
    void runComparison('live_upload', signal => requestComparison(
      original, revised, { enableOcr, ocrPages, enableSemantic }, signal,
    ));
  }

  function retryWithOcr(pages: SelectedOcrPages) {
    if (!original || !revised || !report || controllerRef.current) return;
    const selectedPages = { original: pages.original.join(', '), revised: pages.revised.join(', ') };
    void runComparison(comparisonSource, signal => requestComparison(
      original, revised, { enableOcr, ocrPages: selectedPages, enableSemantic }, signal,
    ), { previous: report, pages: selectedPages });
  }

  function startDemo() {
    void runComparison(SHOWCASE_ONLY ? 'showcase' : 'live_demo', async signal => {
      const { loadShowcase } = await import('./showcase/load');
      const fixture = loadShowcase();
      signal.throwIfAborted();
      setOriginal(fixture.original);
      setRevised(fixture.revised);
      setEnableOcr(false);
      setOcrPages(DEFAULT_OPTIONS.ocrPages);
      setEnableSemantic(false);
      setUploadErrors({ original: '', revised: '' });
      setSourceProblems(NO_SOURCE_PROBLEMS);
      return SHOWCASE_ONLY
        ? fixture.report
        : requestComparison(fixture.original, fixture.revised, DEFAULT_OPTIONS, signal);
    });
  }

  const blockedBySource = Boolean(sourceProblems.original || sourceProblems.revised);
  const recovery = serviceFailure && serviceRecovery(serviceFailure);
  const readiness = sourceProblems.original && sourceProblems.revised
    ? 'Replace both PDFs before comparing.'
    : sourceProblems.original ? 'Replace the original PDF before comparing.'
      : sourceProblems.revised ? 'Replace the updated PDF before comparing.'
        : pending ? 'Checking the selected PDFs.'
          : serviceFailure ? 'Both PDFs are still selected.'
            : report && announceComparisonReady ? 'Comparison complete. Findings are available below.'
            : original && revised ? 'Both PDFs selected. Ready to compare.' : original
              ? 'Next: select the updated notice.' : revised
                ? 'Next: select the original notice.' : 'Select both PDFs to start.';

  const tableReviews = report ? revisionTableReviews(report) : [];
  const coverageKey = report?.documents.map(doc => doc.ocr_override_pages?.join(',') ?? '').join(':');
  const workflowStep = report ? 3 : original && revised ? 2 : 1;
  const reviewableCount = report?.checklist.length ?? 0;
  const reviewedCount = report?.checklist.filter(item => checked.has(item.finding_id)).length ?? 0;

  const preserveWorkspace = Boolean(original || revised || pending || report);
  const shellClass = `app-shell paper-workspace conversation-shell${SHOWCASE_ONLY ? ' showcase-shell' : ''}`;
  const theme = useWorkspaceTheme();
  return <div className={shellClass} style={theme.style} data-workspace-theme={theme.theme}>
    <a className="skip-link" href="#main-content">Skip to main content</a>
    <WorkspaceNavigation showcase={SHOWCASE_ONLY} keepWorkspace={preserveWorkspace} reportReady={Boolean(report)}
      hasFindings={Boolean(report?.findings.length)} inert={Boolean(activePreview)}
      appearance={theme.control} />
    <main id="main-content" tabIndex={-1} inert={Boolean(activePreview)}>
      {SHOWCASE_ONLY
        ? <ShowcaseOpening pending={pending} hasReport={Boolean(report)} error={error}
            onOpen={startDemo} onCancel={cancelComparison} />
        : <header className="hero live-compare-header" id="try-example">
        <p className="hero-eyebrow">Compare PDFs</p>
        <h1>{t.title}</h1>
        <p className="hero-copy">{t.detail}</p>
        <div className="showcase-actions">
          <a className="workspace-setup-link" href="#upload-notices">Compare your own PDFs</a>
          <button id="open-fictional-example" type="button" className="primary-button" disabled={pending} onClick={startDemo}>
            {pending && !report && comparisonSource !== 'live_upload' ? 'Loading example…' : 'Try a fictional notice'}
            <span aria-hidden="true">→</span>
          </button>
          <a href="?view=batch">Inspect saved batch</a>
          {pending && comparisonSource !== 'live_upload' &&
            <button type="button" className="cancel-button" onClick={cancelComparison}>
              Cancel example
            </button>}
        </div>
        {comparisonSource === 'live_demo' && pending && !report &&
          <p role="status" className="showcase-intro">Loading the fictional notices and evidence…</p>}
      </header>}
      {!SHOWCASE_ONLY && <section id="upload-notices" className="workspace" aria-label="PDF comparison workspace" tabIndex={-1}>
        <div className="section-heading"><h2>{t.comparisonHeading}</h2></div>
        <p className="workspace-guide">Put the earlier notice on the left and the newer one on the right.
          If you replace a file or change processing options, run the comparison again.</p>
        <ol className="workflow-steps" aria-label="Comparison workflow">
          {WORKFLOW_STEPS.map((step, index) => {
            const number = index + 1;
            const state = number < workflowStep ? 'complete' :
              number === workflowStep ? 'current' : 'upcoming';
            return <li key={step.name} className={`workflow-step ${state}`}
              aria-current={state === 'current' ? 'step' : undefined}>
              <span className="workflow-number" aria-hidden="true">
                {state === 'complete' ? '✓' : number}
              </span>
              <span className="workflow-copy">
                <strong>{step.name}</strong>
                <small>{step.detail}</small>
              </span>
            </li>;
          })}
        </ol>
        <form onSubmit={submit} aria-busy={pending}>
          <div className="upload-grid">
            {([['original', original, t.original], ['revised', revised, t.revised]] as const).map(([id, file, label], i) =>
              <div className="upload-slot" key={id}>
                <label className={`upload-card${file ? ' has-file' : ''}${dragTarget === id ? ' is-dragging' : ''}`}
                  htmlFor={id}
                  onDragEnter={event => {
                    if (event.dataTransfer.types.includes('Files')) setDragTarget(id);
                  }}
                  onDragOver={event => {
                    if (!event.dataTransfer.types.includes('Files')) return;
                    event.preventDefault();
                    event.dataTransfer.dropEffect = 'copy';
                    setDragTarget(id);
                  }}
                  onDragLeave={event => {
                    const next = event.relatedTarget;
                    if (!(next instanceof Node) || !event.currentTarget.contains(next)) {
                      setDragTarget(current => current === id ? null : current);
                    }
                  }}
                  onDrop={event => {
                    event.preventDefault();
                    onDropSource(id, event.dataTransfer.files);
                  }}>
                  <span className="upload-icon">{i === 0 ? '01' : '02'}</span>
                  <strong>{label}</strong>
                  <span className="upload-detail">{file ? file.name : t.drop}</span>
                  <span className="upload-action">
                    {dragTarget === id ? 'Drop PDF here' :
                      file ? t.replaceFile : t.browseFile}
                  </span>
                  <input id={id} type="file" accept=".pdf,application/pdf"
                    aria-invalid={Boolean(sourceProblems[id]) || undefined}
                    aria-describedby={[
                      id + '-upload-help',
                      uploadErrors[id] && id + '-upload-error',
                      sourceProblems[id] && id + '-source-error',
                    ].filter(Boolean).join(' ')}
                    onChange={event => {
                      const selected = event.currentTarget.files?.[0];
                      event.currentTarget.value = '';
                      if (selected) setSource(id, selected);
                    }} />
                </label>
                {uploadErrors[id] && <p id={id + '-upload-error'} role="alert" className="error-banner">
                  {uploadErrors[id]}
                </p>}
                {sourceProblems[id] && <p id={id + '-source-error'} role="alert" className="error-banner">
                  {sourceProblemMessage(id, sourceProblems[id])}
                </p>}
                <div className="upload-file-toolbar" id={`${id}-upload-help`}>
                  {file ? <>
                    <span className="upload-file-ready" role="status">
                      {sourceProblems[id] ? 'Replacement needed' : `PDF selected · ${readableFileSize(file.size)}`}
                    </span>
                    <button type="button" className="upload-remove" onClick={event => {
                      const input = event.currentTarget.closest('.upload-slot')
                        ?.querySelector<HTMLInputElement>('input[type="file"]');
                      setSource(id, null);
                      input?.focus();
                    }}>Remove {label.toLowerCase()}</button>
                  </> : <span>PDF only · 10 MiB maximum</span>}
                </div>
              </div>)}
          </div>
          {original && revised && <div className="upload-pair-actions">
            <button type="button" className="swap-sources-button"
              disabled={pending} onClick={swapSources}>
              <span aria-hidden="true">⇄</span> Swap original and updated notices
            </button>
            <p>Changes are always described from the original notice to the updated notice.</p>
          </div>}
          <label className="ocr-option"><input type="checkbox" checked={enableOcr} onChange={(e) => { clearComparison(); setEnableOcr(e.target.checked); }} /><span><strong>{t.ocr}</strong><small>{t.ocrNote}</small></span></label>
          <details className="ocr-recovery" ref={ocrRecoveryRef}>
            <summary>{t.ocrRecovery}</summary>
            <p id="ocr-recovery-help">{t.ocrRecoveryHelp}</p>
            <div className="ocr-recovery-fields">
              {([['original', t.ocrOriginalPages], ['revised', t.ocrRevisedPages]] as const).map(([role, label]) =>
                <label key={role}>
                  {label}
                  <input id={`ocr-${role}-pages`} type="text" value={ocrPages[role]} maxLength={160}
                    aria-describedby="ocr-recovery-help" autoComplete="off" spellCheck={false}
                    onChange={event => {
                      clearComparison();
                      setOcrPages({ ...ocrPages, [role]: event.target.value });
                    }} />
                </label>)}
            </div>
          </details>
          <label className="ocr-option"><input type="checkbox" checked={enableSemantic} onChange={(e) => { clearComparison(); setEnableSemantic(e.target.checked); }} /><span><strong>{t.semantic}</strong><small>{t.semanticNote}</small></span></label>
          <div className="upload-footer">
            <div><p>{t.note}</p><p className="upload-readiness" role="status">
              {sourcesChangedNotice || readiness}
            </p></div>
            <div className="upload-cta">
              <button type="submit" ref={compareButtonRef}
                disabled={!original || !revised || blockedBySource}
                aria-disabled={pending || undefined}
                className="primary-button">{pending ? t.comparing : recovery?.retry ? 'Retry comparison' : t.button}
                <span aria-hidden="true">→</span>
              </button>
              {pending && <button type="button" className="cancel-button"
                onClick={event => {
                  const wasFocused = document.activeElement === event.currentTarget;
                  cancelComparison();
                  // Return keyboard focus before React removes the cancel button.
                  if (wasFocused) compareButtonRef.current?.focus();
                }}>Cancel comparison</button>}
            </div>
          </div>
          {pending && <p className="comparison-pending" role="status">
            Processing the selected documents. You can cancel without clearing the files.
          </p>}
          {error && <p role="alert" className="error-banner">{error}</p>}
          {serviceFailure && recovery && <div role="alert" className="error-banner comparison-recovery">
            <strong>No comparison report was generated</strong>
            <p>{serviceFailure.message}</p>
            <p>{recovery.next}</p>
          </div>}
        </form>
      </section>}
      {report && <section className="results" aria-labelledby="results-heading">
        <div className="section-heading results-masthead"><div><p className="review-stage">02 / Comparison report</p><h2 id="results-heading" ref={resultsHeadingRef} tabIndex={-1}>{t.findings}</h2></div><div className="export-actions"><button type="button" className="export-button" onClick={exportReport}>{t.export} ↓</button><button type="button" className="export-button" onClick={exportReviewCsv}>{t.exportCsv} ↓</button></div></div>
        {comparisonSource !== 'live_upload' && <p className="showcase-provenance">
          {comparisonSource === 'showcase'
            ? 'Saved comparison from the NoticeBridge engine · Fictional notices'
            : 'Live comparison · Fictional notices'}
        </p>}
        <nav className="comparison-section-links" aria-label="Comparison sections">
          <a href="#chat-heading">Ask a question</a>
          {report.findings.length > 0 && <a href="#comparison-findings">Findings list</a>}
          <a href="#review-source-coverage">Check source coverage</a>
        </nav>
        <ComparisonBrief report={report} source={comparisonSource} textSearchAvailable={Boolean(original && revised)} />
        <dl className="metrics" aria-label="Comparison summary">
          <div><dd>{report.findings.length}</dd><dt>{t.findings}</dt></div>
          <div><dd>{report.impact_summaries?.length ?? 0}</dd><dt>{t.impacts}</dt></div>
          <div><dd>{report.findings.filter(f => f.status === 'confirmed_change').length}</dd><dt>{t.confirmed}</dt></div>
          <div><dd>{report.findings.filter(f => f.status === 'possible_change').length}</dd><dt>{t.possible}</dt></div>
        </dl>
        <div className="caution"><span>!</span><p>{t.verify} <strong>{t.authority}.</strong></p></div>
        <ChatWorkbench key={`chat-${report.documents.map(doc => doc.sha256).join('-')}-${coverageKey}`}
          report={report} checked={checked} onOpen={openSource} sourceFilesAvailable={Boolean(original && revised)}
          original={original} revised={revised}
          onOpenPage={(document_id, page, filename) => openSource({ document_id, page, filename, inspectionOnly: true })} />
        <section className="review-next" aria-labelledby="review-next-heading">
          <div>
            <p className="review-next-kicker">Your next step</p>
            <h3 id="review-next-heading">Check changes against the source PDFs</h3>
            <p role="status">
              {reviewableCount
                ? `${reviewedCount} of ${reviewableCount} review tasks marked by you.`
                : 'No manual review tasks are listed for this comparison.'}
              {' '}A checklist mark is not verification by the issuing organization.
            </p>
            {reviewableCount > 0 && <progress className="review-progress-meter"
              aria-label="Human review checklist progress" value={reviewedCount}
              max={reviewableCount}>{reviewedCount} of {reviewableCount} marked</progress>}
          </div>
        </section>
        {tableReviews.length > 0 && <section className="table-review-panel"
          aria-labelledby="table-review-heading">
          <h3 id="table-review-heading">{t.tableReviewHeading}</h3>
          <p>{t.tableReviewHelp}</p>
          <ul>{tableReviews.map(item => <li key={`${item.role}-${item.page}-${item.kind}`}>
            <span><strong>{t[item.role]}</strong> · {t.page} {item.page}
              {' · '}{item.kind === 'date-and-time' ? 'Date and time' : item.kind}
            </span>
            <button className="review-button" type="button"
              aria-label={`Open ${item.role} notice page ${item.page}`}
              onClick={() => openSource({
                document_id: item.role, filename: item.filename, page: item.page,
              })}>{t.tableReviewPage}</button>
          </li>)}</ul>
        </section>}
        {report.semantic_assistance !== 'not_requested' && <p className="ai-feedback" role="status">
          {report.semantic_assistance === 'proposals_added' ? t.semanticAdded :
            report.semantic_assistance === 'no_candidates' ? t.semanticNoCandidates :
            report.semantic_assistance === 'unavailable' ? t.semanticUnavailable :
            t.semanticRejected}
        </p>}
        {report.findings.length > 0 && <div id="comparison-findings" tabIndex={-1}><ReviewFindings
          report={report} checked={checked} onCheck={setReviewed}
          onOpen={openSourceFrom} onCompareSources={openSourceFrom}
        /></div>}
        <div id="review-source-coverage" tabIndex={-1} className="review-source-coverage">
          <CoverageReview key={`coverage-${coverageKey}`} report={report} busy={pending} error={ocrRetryError}
            localAi={enableSemantic} onOpen={openSource} onSettings={openSelectedPageOcr}
            onRetry={SHOWCASE_ONLY ? undefined : retryWithOcr} />
        </div>
        {report.fuzzy_matching_limited && <p className="coverage-report partial" role="status">{t.fuzzyLimited}</p>}
        {report.findings.length === 0 && <p className="no-findings" role="status">{report.documents.some(d => !d.has_extractable_text) ? t.insufficient : t.noFindings}</p>}
        {report.checklist.length > 0 && <ReviewRestore key={`restore-${coverageKey}`} report={report}
          onRestore={ids => setChecked(previous => new Set([...previous, ...ids]))} />}
        {report.warnings.length > 0 && <aside className="warnings"><h3>{t.warnings}</h3>{report.warnings.map((warning, i) => <p key={i}>{warning}</p>)}</aside>}
      </section>}
    </main>
    {preview && <div className="preview-backdrop" role="presentation">
      <section ref={previewDialogRef} className="preview-dialog" role="dialog" aria-modal="true" aria-labelledby="preview-heading">
        <div className="preview-top"><strong id="preview-heading">{preview.source.filename} · {t.page} {preview.source.page}</strong><button type="button" ref={closePreviewRef} onClick={() => setPreview(null)}>{t.closePreview} ×</button></div>
        <Suspense fallback={<p role="status">{t.previewLoading}</p>}>
          <PdfEvidencePreview file={preview.file} pageNumber={preview.source.page}
            evidence={preview.evidence} uncheckedImage={preview.source.uncheckedImage}
            inspectionOnly={preview.source.inspectionOnly} />
        </Suspense>
        {preview.evidence && <p className="preview-quote">{preview.evidence.text}</p>}
        <a href={`${preview.url}#page=${preview.source.page}`} target="_blank" rel="noopener noreferrer">{t.newTab} ↗</a>
      </section>
    </div>}
    {comparedSources && <div className="preview-backdrop" role="presentation">
      <section ref={previewDialogRef} className="preview-dialog paired-preview"
        role="dialog" aria-modal="true" aria-labelledby="preview-heading">
        <div className="preview-top">
          <strong id="preview-heading">{t.pairedPreview}</strong>
          <button type="button" ref={closePreviewRef} onClick={() => setPreview(null)}>{t.closePreview} ×</button>
        </div>
        <div className="preview-sources">
          {comparedSources.map(({ source, file, evidence, url }) => {
            const headingId = `preview-${source.document_id}-heading`;
            return <section key={source.document_id} className="preview-source" aria-labelledby={headingId}>
              <h3 id={headingId}>
                {t[source.document_id]} · {source.filename} · {t.page} {source.page}
              </h3>
              <Suspense fallback={<p role="status">{t.previewLoading}</p>}>
                <PdfEvidencePreview file={file} pageNumber={source.page} evidence={evidence} />
              </Suspense>
              {evidence && <p className="preview-quote">{evidence.text}</p>}
              <a href={`${url}#page=${source.page}`} target="_blank" rel="noopener noreferrer"
                aria-label={`${t.newTab} · ${t[source.document_id]}`}>
                {t.newTab} ↗
              </a>
            </section>;
          })}
        </div>
      </section>
    </div>}
    <footer className="workspace-footer" inert={Boolean(activePreview)}>
      <span>NoticeBridge AI · Open-source / Apache-2.0</span>
      <nav className="workspace-footer-links" aria-label="Site information">
        <a href="./about.html" target={preserveWorkspace ? '_blank' : undefined}
          rel={preserveWorkspace ? 'noopener' : undefined}>
          About{preserveWorkspace && ' (opens in a new tab)'}
        </a>
        <a href="./privacy.html" target={preserveWorkspace ? '_blank' : undefined}
          rel={preserveWorkspace ? 'noopener' : undefined}>
          Privacy &amp; Data Handling{preserveWorkspace && ' (opens in a new tab)'}
        </a>
        <a href="./terms.html" target={preserveWorkspace ? '_blank' : undefined}
          rel={preserveWorkspace ? 'noopener' : undefined}>
          Terms of Use{preserveWorkspace && ' (opens in a new tab)'}
        </a>
      </nav>
      <span>Understand change. Verify evidence.</span>
    </footer>
  </div>;
}
