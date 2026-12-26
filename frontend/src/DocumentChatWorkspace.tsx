import { lazy, Suspense, useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { answerDocumentChat, describeDocumentChatReadFailure, loadDocumentChat, releaseDocumentChat,
  type DocumentChatReadFailure, type DocumentChatSource } from './chat/documentChat';
import WorkspaceNavigation from './WorkspaceNavigation';
import { useWorkspaceTheme } from './workspaceTheme';
import './conversationWorkspace.css';
import './editorWorkspace.css';
import './documentChatWorkspace.css';

const PdfEvidencePreview = lazy(() => import('./PdfEvidencePreview'));
const DOCUMENT_LIMIT = 10 * 1024 * 1024;
const QUESTION_LIMIT = 500;
const SUPPORTED_FORMATS = 'One PDF with selectable text, up to 10 MiB and 80 pages. Scans and Word documents are not supported.';
const MAX_EXCHANGES = 20;
const ATTACHMENT_REQUIRED = 'Attach a supported document before asking a question. Use Attach PDF, then send your question again. ' + SUPPORTED_FORMATS;
type Answer = ReturnType<typeof answerDocumentChat>;
type Citation = Answer['citations'][number];
type Attachment =
  | { phase: 'loading'; file: File }
  | { phase: 'ready'; file: File; source: DocumentChatSource }
  | { phase: 'failed'; file: File; failure: DocumentChatReadFailure };
type Exchange = { id: number; question: string; answer: Answer };
type Preview = { file: File; citation: Citation; opener: HTMLButtonElement };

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

  async function attach(file: File) {
    selection.current += 1;
    if (!file.name.toLowerCase().endsWith('.pdf') || file.size === 0 || file.size > DOCUMENT_LIMIT) {
      setWarning('Choose a nonempty PDF up to 10 MiB. Your previous attachment, if any, is unchanged.');
      return;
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
    stopReading();
    setAttachment(null);
    setExchanges([]);
    setPreview(null);
    setWarning('');
    attachmentButton.current?.focus();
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
      setWarning('This PDF is still being read. Send your question again when reading finishes.');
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

  function openSource(citation: Citation, opener: HTMLButtonElement) {
    if (attachment?.phase !== 'ready' || sourceRef.current !== attachment.source ||
        citation.filename !== attachment.source.filename ||
        !Number.isInteger(citation.page) || citation.page < 1 || citation.page > attachment.source.totalPages) {
      setWarning('That page is not available from the current attachment.');
      return;
    }
    setPreview({ file: attachment.file, citation, opener });
  }

  const failureHelp = attachment?.phase === 'failed' ? 'document-chat-attachment-failure' : undefined;
  const needsAttachment = warning === ATTACHMENT_REQUIRED;
  const attachmentDescription = ['document-chat-help', failureHelp,
    needsAttachment ? 'document-chat-warning' : undefined].filter(Boolean).join(' ');
  const composerDescription = ['document-chat-help', 'document-chat-shortcuts', failureHelp,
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
          {!hasExchanges && <p>Find answers in your document and open the page they came from.</p>}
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
                  key={index} citation={citation} openSource={openSource} />)}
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
            </div>
            <button type="button" className="document-chat-icon-button" aria-label="Remove PDF" title="Remove PDF"
              onClick={removeAttachment}><span aria-hidden="true">×</span></button>
          </div>}
          <label className="document-chat-sr-only" htmlFor="document-chat-question">Your question</label>
          <textarea id="document-chat-question" ref={questionInput} placeholder="Ask a question"
            rows={1} value={question} maxLength={QUESTION_LIMIT} onChange={event => setQuestion(event.target.value)}
            onKeyDown={enter} aria-describedby={composerDescription} />
          <div className="document-chat-controls">
            <input type="file" accept=".pdf,application/pdf" aria-label="Choose a PDF" hidden ref={attachmentInput}
              onChange={event => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = '';
                if (file) {
                  if (document.activeElement === attachmentButton.current) questionInput.current?.focus();
                  void attach(file);
                }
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
            data-state={needsAttachment ? 'upload-required' : 'action-message'}>{warning}</p>}
          <p id="document-chat-shortcuts" className="document-chat-sr-only">Enter to send; Shift+Enter for a new line.</p>
          <p id="document-chat-help">{SUPPORTED_FORMATS}</p>
        </form>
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
    {preview && <DocumentSourceDialog preview={preview} onClose={() => {
      setPreview(null);
      requestAnimationFrame(() => preview.opener.isConnected && preview.opener.focus());
    }} />}
  </div>;
}

function DocumentChatNewTab() {
  return <><span aria-hidden="true" className="document-chat-link-mark">↗</span>
    <span className="document-chat-sr-only"> (opens in a new tab)</span></>;
}

function DocumentSource({ citation, openSource }: {
  citation: Citation;
  openSource: (citation: Citation, opener: HTMLButtonElement) => void;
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
      onClick={event => openSource(citation, event.currentTarget)}>Open source PDF page</button>
  </li>;
}

function DocumentSourceDialog({ preview, onClose }: { preview: Preview; onClose: () => void }) {
  const heading = useId();
  const dialog = useRef<HTMLDialogElement | null>(null);
  return <dialog className="preview-dialog document-chat-preview" aria-labelledby={heading}
    ref={node => {
      dialog.current = node;
      if (node && !node.open) node.showModal();
    }} onClose={onClose}>
    <header className="preview-top">
      <h2 id={heading}>{preview.citation.filename} · Page {preview.citation.page}</h2>
      <button type="button" className="review-button" autoFocus onClick={() => dialog.current?.close()}>Close preview</button>
    </header>
    <blockquote className="preview-quote">{preview.citation.text}</blockquote>
    <Suspense fallback={<p role="status">Loading PDF page…</p>}>
      <PdfEvidencePreview file={preview.file} pageNumber={preview.citation.page} inspectionOnly />
    </Suspense>
  </dialog>;
}
