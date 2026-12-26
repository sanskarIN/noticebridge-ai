import { lazy, Suspense, useEffect, useLayoutEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { answerDocumentChat, DOCUMENT_COMPARE_HANDOFF, describeDocumentChatReadFailure, loadDocumentChat, releaseDocumentChat,
  type DocumentChatReadFailure, type DocumentChatSource } from './chat/documentChat';
import { beginCitationReview, stepCitationReview, type CitationReview } from './chat/documentCitationSequence';
import { focusAfterDocumentReview, type DocumentReviewFocus } from './chat/documentReviewFocus';
import WorkspaceNavigation from './WorkspaceNavigation';
import { useWorkspaceTheme } from './workspaceTheme';
import './conversationWorkspace.css';
import './editorWorkspace.css';
import './documentChatWorkspace.css';

const PdfEvidencePreview = lazy(() => import('./PdfEvidencePreview'));
const DOCUMENT_LIMIT = 10 * 1024 * 1024;
const QUESTION_LIMIT = 500;
const DOCUMENT_CHAT_READING_WARNING = 'This PDF is still being read. Send your question again when reading finishes.';
const SUPPORTED_FORMATS = 'One PDF with selectable text, up to 10 MiB and 80 pages. Scans and Word documents are not supported.';
const MAX_EXCHANGES = 20;
const OVERVIEW_PROMPT = 'What is this PDF about?';
const ATTACHMENT_REQUIRED = 'Attach a supported document before asking a question. Use Attach PDF, then send your question again. ' + SUPPORTED_FORMATS;
type Answer = ReturnType<typeof answerDocumentChat>;
type Citation = Answer['citations'][number];
type Attachment =
  | { phase: 'loading'; file: File }
  | { phase: 'ready'; file: File; source: DocumentChatSource }
  | { phase: 'failed'; file: File; failure: DocumentChatReadFailure };
type Exchange = { id: number; question: string; answer: Answer };
type Preview = { file: File; opener: HTMLButtonElement; attachmentEpoch: number } & (
  | { kind: 'citation'; review: CitationReview }
  | { kind: 'text-gap'; pages: readonly number[]; index: number }
);

export default function DocumentChatWorkspace() {
  const theme = useWorkspaceTheme();
  const [attachment, setAttachment] = useState<Attachment | null>(null);
  const [question, setQuestion] = useState('');
  const [warning, setWarning] = useState('');
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const attachmentInput = useRef<HTMLInputElement>(null);
  const attachmentButton = useRef<HTMLButtonElement>(null);
  const questionInput = useRef<HTMLTextAreaElement>(null);
  const thread = useRef<HTMLDivElement>(null);
  const sequence = useRef(0);
  const read = useRef<AbortController | null>(null);
  const sourceRef = useRef<DocumentChatSource | null>(null);
  const selection = useRef(0);
  const attachmentEpoch = useRef(0);
  const pendingFocus = useRef<DocumentReviewFocus | null>(null);

  function stopReading() {
    read.current?.abort();
    read.current = null;
    if (sourceRef.current) releaseDocumentChat(sourceRef.current);
    sourceRef.current = null;
  }

  useEffect(() => () => {
    selection.current += 1;
    stopReading();
  }, []);

  useEffect(() => {
    if (exchanges.length && thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [exchanges]);

  // Modal removal and inert changes commit before moving focus back to the chat.
  useLayoutEffect(() => {
    if (preview || !pendingFocus.current) return;
    const intent = pendingFocus.current;
    pendingFocus.current = null;
    focusAfterDocumentReview(intent, questionInput.current, attachmentButton.current);
  }, [preview, attachment]);

  async function attach(file: File) {
    selection.current += 1;
    if (!file.name.toLowerCase().endsWith('.pdf') || file.size === 0 || file.size > DOCUMENT_LIMIT) {
      setWarning('Choose a nonempty PDF up to 10 MiB. Your previous attachment, if any, is unchanged.');
      return;
    }
    attachmentEpoch.current += 1;
    if (preview || pendingFocus.current || document.activeElement === attachmentButton.current) {
      pendingFocus.current = { kind: 'question' };
    }
    stopReading();
    const controller = new AbortController();
    read.current = controller;
    setAttachment({ phase: 'loading', file });
    setExchanges([]);
    setPreview(null);
    setWarning('');
    try {
      const source = await loadDocumentChat(file, controller.signal);
      if (read.current === controller && !controller.signal.aborted) {
        sourceRef.current = source;
        setAttachment({ phase: 'ready', file, source });
        setWarning(current => current === DOCUMENT_CHAT_READING_WARNING ? '' : current);
      } else releaseDocumentChat(source);
    } catch (reason) {
      if (read.current === controller && !controller.signal.aborted) {
        setWarning('');
        setAttachment({ phase: 'failed', file, failure: describeDocumentChatReadFailure(reason) });
      }
    } finally {
      if (read.current === controller) read.current = null;
    }
  }

  async function attachSample() {
    const requested = ++selection.current;
    try {
      const { loadShowcase } = await import('./showcase/load');
      if (selection.current === requested) {
        const example = loadShowcase().original;
        questionInput.current?.focus();
        void attach(example);
      }
    } catch {
      if (selection.current === requested) setWarning('Could not open the fictional sample. Attach a PDF from this device instead.');
    }
  }

  function removeAttachment() {
    selection.current += 1;
    attachmentEpoch.current += 1;
    pendingFocus.current = { kind: 'attachment' };
    stopReading();
    setAttachment(null);
    setExchanges([]);
    setPreview(null);
    setWarning('');
  }

  function ask() {
    const text = question.trim();
    if (!text) {
      setWarning('Type a question first.');
      questionInput.current?.focus();
      return;
    }
    if (!attachment) {
      setWarning(ATTACHMENT_REQUIRED);
      return;
    }
    if (attachment.phase === 'loading') {
      setWarning(DOCUMENT_CHAT_READING_WARNING);
      return;
    }
    if (attachment.phase === 'failed') {
      // Keep one file-specific alert and the existing draft. Move focus to the recovery control.
      setWarning('');
      attachmentButton.current?.focus();
      return;
    }
    if (sourceRef.current !== attachment.source) {
      setWarning('The attachment changed. Send your question again once the new PDF is ready.');
      return;
    }
    if (!attachment.source.pagesWithText) {
      setWarning('No selectable text was found in the pages read. Attach a text PDF; this chat does not run OCR.');
      return;
    }
    const answer = answerDocumentChat(attachment.source, text);
    if (answer.action === 'open_compare') {
      setWarning(DOCUMENT_COMPARE_HANDOFF);
      questionInput.current?.focus();
      return;
    }
    const id = ++sequence.current;
    setExchanges(previous => [...previous, { id, question: text, answer }].slice(-MAX_EXCHANGES));
    setQuestion('');
    setWarning('');
    questionInput.current?.focus();
  }

  function submit(event: FormEvent<HTMLFormElement>) { event.preventDefault(); ask(); }
  function enter(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      ask();
    }
  }

  function openSource(citations: Answer['citations'], index: number, opener: HTMLButtonElement) {
    if (attachment?.phase !== 'ready' || sourceRef.current !== attachment.source) return;
    const review = beginCitationReview(attachment.source, citations, index);
    if (!review) {
      setWarning('That page is not available from the current attachment.');
      return;
    }
    setPreview({ kind: 'citation', file: attachment.file, review, opener, attachmentEpoch: attachmentEpoch.current });
  }

  function stepSource(direction: -1 | 1) {
    setPreview(current => {
      if (!current || !current.opener.isConnected || current.attachmentEpoch !== attachmentEpoch.current) return null;
      if (current.kind === 'text-gap') {
        const index = current.index + direction;
        return index >= 0 && index < current.pages.length ? { ...current, index } : current;
      }
      if (current.review.source !== sourceRef.current) return null;
      const review = stepCitationReview(current.review, sourceRef.current, direction);
      return review === current.review ? current : { ...current, review };
    });
  }

  const gapPages = attachment?.phase === 'ready' ? attachment.source.pagesWithoutText :
    attachment?.phase === 'failed' ? attachment.failure.pagesWithoutText : undefined;
  const gapHelp = gapPages?.length ? 'document-chat-text-gaps' : undefined;
  const failureHelp = attachment?.phase === 'failed' ? 'document-chat-attachment-failure' : undefined;
  const needsAttachment = warning === ATTACHMENT_REQUIRED;
  const attachmentDescription = ['document-chat-help', failureHelp,
    needsAttachment ? 'document-chat-warning' : undefined].filter(Boolean).join(' ');
  const composerDescription = ['document-chat-help', 'document-chat-shortcuts', failureHelp, gapHelp,
    warning ? 'document-chat-warning' : undefined].filter(Boolean).join(' ');
  const hasExchanges = exchanges.length > 0;
  const keepWorkspace = Boolean(attachment || question.trim() || hasExchanges);
  return <div className="app-shell paper-workspace conversation-shell document-chat-app"
    style={theme.style} data-workspace-theme={theme.theme}>
    <a className="skip-link" href="#main-content">Skip to main content</a>
    <WorkspaceNavigation showcase={false} active="chat" reportReady={false} hasFindings={false}
      inert={Boolean(preview)} appearance={theme.control} keepWorkspace={keepWorkspace} compactNewTabs />
    <main id="main-content" className="document-chat-main" tabIndex={-1} inert={Boolean(preview)}>
      <section className="document-chat-shell" data-has-exchanges={hasExchanges} aria-labelledby="document-chat-title">
        <header className="document-chat-title">
          <h1 id="document-chat-title" tabIndex={-1}>Ask about a PDF</h1>
          {!hasExchanges && <p>Search one PDF on this device and open the cited pages. Use Compare PDFs to compare two versions.</p>}
        </header>
        <div className="document-chat-thread" ref={thread} role="log" aria-live="polite"
          aria-relevant="additions" aria-label="Document questions and answers" tabIndex={exchanges.length ? 0 : undefined}>
          {exchanges.map(exchange => <article className="document-chat-exchange" key={exchange.id}>
            <p className="document-chat-question"><span className="document-chat-sr-only">You: </span>{exchange.question}</p>
            <div className="document-chat-answer" data-answer-state={exchange.answer.status}>
              <h2>{exchange.answer.heading}</h2>
              {exchange.answer.sentences
                .filter(sentence => !exchange.answer.citations.some(citation => citation.text === sentence))
                .map((sentence, index) => <p key={index}>{sentence}</p>)}
              {exchange.answer.citations.length > 0 && <ol className="document-chat-sources" aria-label="Source passages">
                {exchange.answer.citations.map((citation, index) => <DocumentSource
                  key={index} citation={citation} openSource={opener => openSource(exchange.answer.citations, index, opener)} />)}
              </ol>}
              {exchange.answer.warning && <p className="document-chat-limit">{exchange.answer.warning}</p>}
            </div>
          </article>)}
        </div>
        <form className="document-chat-composer" onSubmit={submit} aria-label="Document question">
          {attachment && <div className="document-chat-attachment" data-phase={attachment.phase}
            data-read-failure={attachment.phase === 'failed' ? attachment.failure.kind : undefined}>
            <span className="document-chat-file-badge" aria-hidden="true">PDF</span>
            <div className="document-chat-file-info"><strong><bdi>{attachment.phase === 'ready' ? attachment.source.filename : attachment.file.name}</bdi></strong>
              {attachment.phase === 'loading' && <p role="status">Reading this PDF on your device…</p>}
              {attachment.phase === 'failed' && <div id="document-chat-attachment-failure" role="alert">
                <p><strong>{attachment.failure.heading}</strong> {attachment.failure.nextStep}</p>
                {attachment.failure.detail && <p>{attachment.failure.detail}</p>}
              </div>}
              {attachment.phase === 'ready' && <p role="status">
                {attachment.source.pagesWithText
                  ? attachment.source.pagesWithText + ' of ' + attachment.source.totalPages + ' pages have searchable text.'
                  : 'No selectable text was found in the pages read.'}
                {attachment.source.limited && ' Only part of this PDF was searched.'}
              </p>}
              {gapPages && gapPages.length > 0 && <div className="document-chat-gap-actions">
                <p id="document-chat-text-gaps">
                  {gapPages.length === 1
                    ? 'No searchable text found on PDF page ' + gapPages[0] + '.'
                    : 'No searchable text found on ' + gapPages.length + ' PDF pages, starting at page ' + gapPages[0] + '.'}
                </p>
                <button type="button" className="review-button" aria-describedby="document-chat-text-gaps"
                  onClick={event => setPreview({ kind: 'text-gap', file: attachment.file, pages: gapPages, index: 0,
                    opener: event.currentTarget, attachmentEpoch: attachmentEpoch.current })}>
                  Review {gapPages.length === 1 ? 'page' : 'pages'} without searchable text
                </button>
              </div>}
            </div>
            <button type="button" className="document-chat-icon-button" aria-label="Remove PDF" title="Remove PDF"
              onClick={removeAttachment}><span aria-hidden="true">×</span></button>
          </div>}
          <label className="document-chat-sr-only" htmlFor="document-chat-question">Your question</label>
          <textarea id="document-chat-question" ref={questionInput} placeholder="Ask a question"
            rows={1} value={question} maxLength={QUESTION_LIMIT} onChange={event => {
              setQuestion(event.target.value);
              if (warning === DOCUMENT_COMPARE_HANDOFF) setWarning('');
            }}
            onKeyDown={enter} aria-describedby={composerDescription} />
          <div className="document-chat-controls">
            <input type="file" accept=".pdf,application/pdf" aria-label="Choose a PDF" hidden ref={attachmentInput}
              onChange={event => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = '';
                if (file) void attach(file);
              }} />
            <button type="button" className="document-chat-attach" ref={attachmentButton}
              aria-label={attachment ? 'Replace PDF' : 'Attach PDF'} aria-describedby={attachmentDescription}
              onClick={() => attachmentInput.current?.click()}>
              <span className="document-chat-attach-symbol" aria-hidden="true">+</span>
              {attachment ? 'Replace' : 'Attach PDF'}
            </button>
            <button type="submit" className="document-chat-send" aria-label="Send" title="Send">
              <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none"
                stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M12 19V5m-6 6 6-6 6 6" />
              </svg>
            </button>
          </div>
          {warning && <p id="document-chat-warning" className="document-chat-warning" role="alert"
            data-state={needsAttachment ? 'upload-required' : warning === DOCUMENT_COMPARE_HANDOFF ? 'compare-handoff' : 'action-message'}>{warning}
            {warning === DOCUMENT_COMPARE_HANDOFF && <> <a href="?view=compare" target="_blank" rel="noopener">Open Compare PDFs (new tab)</a></>}
          </p>}
          <p id="document-chat-shortcuts" className="document-chat-sr-only">Enter to send; Shift+Enter for a new line.</p>
          <p id="document-chat-help">{SUPPORTED_FORMATS}</p>
        </form>
        {attachment?.phase === 'ready' && !hasExchanges && question.length === 0 && <button
          type="button" className="document-chat-sample"
          onClick={() => {
            if (sourceRef.current !== attachment.source || question.length !== 0) return;
            setQuestion(OVERVIEW_PROMPT);
            setWarning('');
            questionInput.current?.focus();
          }}>Suggest an overview question</button>}
        {!attachment && !hasExchanges && <button type="button" className="document-chat-sample"
          onClick={() => void attachSample()}>Try a fictional PDF</button>}
      </section>
    </main>
    <footer className="workspace-footer" inert={Boolean(preview)}>
      <span>Searches PDF text on this device. No trained model or OCR.</span>
      <nav className="workspace-footer-links" aria-label="Site information">
        <a href="./about.html" target={keepWorkspace ? '_blank' : undefined} rel={keepWorkspace ? 'noopener' : undefined}>
          About{keepWorkspace && <DocumentChatNewTab />}
        </a>
        <a href="./privacy.html" target={keepWorkspace ? '_blank' : undefined} rel={keepWorkspace ? 'noopener' : undefined}>
          Privacy &amp; Data Handling{keepWorkspace && <DocumentChatNewTab />}
        </a>
        <a href="./terms.html" target={keepWorkspace ? '_blank' : undefined} rel={keepWorkspace ? 'noopener' : undefined}>
          Terms of Use{keepWorkspace && <DocumentChatNewTab />}
        </a>
      </nav>
    </footer>
    {preview && <DocumentSourceDialog preview={preview} onStep={stepSource} onClose={backToQuestion => {
      // A stale dialog close event cannot restore focus into a replacement session.
      if (preview.attachmentEpoch !== attachmentEpoch.current) return;
      pendingFocus.current = backToQuestion ? { kind: 'question' } : { kind: 'opener', opener: preview.opener };
      setPreview(null);
    }} />}
  </div>;
}

function DocumentChatNewTab() {
  return <><span aria-hidden="true" className="document-chat-link-mark">↗</span>
    <span className="document-chat-sr-only"> (opens in a new tab)</span></>;
}

function DocumentSource({ citation, openSource }: {
  citation: Citation;
  openSource: (opener: HTMLButtonElement) => void;
}) {
  const id = useId();
  return <li>
    <div className="document-chat-source-meta">
      <strong id={id + '-page'}>Page {citation.page}</strong>
      <span id={id + '-name'}><bdi>{citation.filename}</bdi></span>
    </div>
    <blockquote>{citation.text}</blockquote>
    {citation.conditionContext && <div className="chat-deadline-context">
      <strong>Nearby deadline wording on this page</strong>
      {citation.conditionContext.map(text => <blockquote key={text}>{text}</blockquote>)}
    </div>}
    <button type="button" className="source-button" aria-describedby={id + '-page ' + id + '-name'}
      onClick={event => openSource(event.currentTarget)}>Open source PDF page</button>
  </li>;
}

function DocumentSourceDialog({ preview, onStep, onClose }: {
  preview: Preview;
  onStep: (direction: -1 | 1) => void;
  onClose: (backToQuestion: boolean) => void;
}) {
  const isGap = preview.kind === 'text-gap';
  const index = isGap ? preview.index : preview.review.index;
  const citation = isGap ? undefined : preview.review.citations[index];
  const count = isGap ? preview.pages.length : preview.review.citations.length;
  const page = isGap ? preview.pages[index] : preview.review.citations[index].page;
  const heading = useId();
  const dialog = useRef<HTMLDialogElement | null>(null);
  return <dialog className="preview-dialog document-chat-preview" aria-labelledby={heading}
    ref={node => {
      dialog.current = node;
      if (node && !node.open) node.showModal();
    }} onClose={event => onClose(event.currentTarget.returnValue === 'question')}>
    <header className="preview-top">
      <h2 id={heading}>{preview.file.name} · Page {page}</h2>
      <button type="button" className="review-button" autoFocus onClick={() => dialog.current?.close()}>Close preview</button>
    </header>
    <div><button type="button" className="review-button"
      onClick={() => dialog.current?.close('question')}>Back to question</button></div>
    {count > 1 && <div className="document-chat-citation-navigation" role="group"
      aria-label={isGap ? 'PDF pages without searchable text' : 'Citations in this answer'}>
      <button type="button" className="review-button" aria-disabled={index === 0}
        onClick={() => onStep(-1)}>{isGap ? 'Previous text gap' : 'Previous citation'}</button>
      <button type="button" className="review-button" aria-disabled={index === count - 1}
        onClick={() => onStep(1)}>{isGap ? 'Next text gap' : 'Next citation'}</button>
      <span role="status">{isGap ? 'Text gap' : 'Citation'} {index + 1} of {count}. Page {page}.</span>
    </div>}
    {citation ? <blockquote className="preview-quote">{citation.text}</blockquote> :
      <p className="preview-help">Visual inspection only. This page supplied no searchable text and is not an answer citation. This chat does not run OCR.</p>}
    <Suspense fallback={<p role="status">Loading PDF page…</p>}>
      <PdfEvidencePreview key={page} file={preview.file} pageNumber={page} inspectionOnly localRecovery />
    </Suspense>
  </dialog>;
}
