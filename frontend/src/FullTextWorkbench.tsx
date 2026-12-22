import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import type { DocumentRole, Report } from './comparison';
import CitationAuditPanel from './CitationAuditPanel';
import { buildBrowserSourceIndex, makeBrowserPdfLoader, type BrowserSourceIndex } from './chat/pdfText.ts';
import { answerFromFullText, buildFullTextIndex, type FullTextAnswer, type FullTextCitation, type FullTextIndex } from './chat/sourceAnswers.ts';

import { pdfSearchPresentation } from './chat/pdfSearchPresentation.ts';

type Exchange = { id: number; question: string; answer: FullTextAnswer };
const MAX_EXCHANGES = 20;

export default function FullTextWorkbench({ report, original, revised, onOpenPage }: {
  report: Report;
  original: File | null;
  revised: File | null;
  onOpenPage: (role: DocumentRole, page: number, filename: string) => void;
}) {
  const [index, setIndex] = useState<FullTextIndex | null>(null);
  const [source, setSource] = useState<BrowserSourceIndex | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [question, setQuestion] = useState('');
  const [history, setHistory] = useState<Exchange[]>([]);
  const nextId = useRef(1);
  const controller = useRef<AbortController | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const indexActionRef = useRef<HTMLButtonElement>(null);
  const search = pdfSearchPresentation(index?.entries.length, loading);

  useEffect(() => {
    controller.current?.abort();
    controller.current = null;
    setIndex(null);
    setSource(null);
    setHistory([]);
    setQuestion('');
    setError('');
    setLoading(false);
    nextId.current = 1;
    return () => controller.current?.abort();
  }, [report, original, revised]);

  useLayoutEffect(() => {
    // The action stays mounted while PDF.js works. If the user has already
    // moved elsewhere, do not pull them back into this panel on completion.
    if (search.canSearch && document.activeElement === indexActionRef.current) {
      inputRef.current?.focus();
    }
  }, [search.canSearch]);

  async function indexFiles() {
    if (!original || !revised || loading || controller.current) return;
    const abort = new AbortController();
    controller.current = abort;
    setLoading(true);
    setError('');
    try {
      const loader = await makeBrowserPdfLoader();
      const sourceIndex = await buildBrowserSourceIndex([
        { file: original, role: 'original' }, { file: revised, role: 'revised' },
      ], report, loader, abort.signal);
      if (controller.current !== abort || abort.signal.aborted) return;
      setSource(sourceIndex);
      setIndex(buildFullTextIndex(sourceIndex));
    } catch (cause) {
      if (controller.current === abort && !abort.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'Could not read source PDFs locally');
      }
    } finally {
      if (controller.current === abort) {
        controller.current = null;
        setLoading(false);
      }
    }
  }

  function ask(value: string) {
    if (!index || !search.canSearch || !value.trim()) return;
    const text = value.trim();
    const answer = answerFromFullText(index, text);
    const id = nextId.current++;
    setHistory(previous => [...previous, { id, question: text, answer }].slice(-MAX_EXCHANGES));
    setQuestion('');
    inputRef.current?.focus();
  }

  function clearHistory() {
    // This also removes the Clear button. Return to a meaningful next action.
    setHistory([]);
    inputRef.current?.focus();
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    ask(question);
  }

  function exportHistory() {
    if (!history.length) return;
    const content = JSON.stringify({
      schema_version: 1,
      source: 'noticebridge-browser-pdf-text-layer',
      documents: source?.documents.map(document => ({
        role: document.role, sha256: document.sha256, filename: document.filename,
        pages: document.totalPages, pages_with_text: document.pagesWithText,
      })),
      limitations: 'Browser PDF text ordering is not proof of the issuer’s intent or that a rule changed.',
      exchanges: history,
    }, null, 2);
    const url = URL.createObjectURL(new Blob([content], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'noticebridge-pdf-text-qa.json';
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return <section className="chat-fulltext" aria-labelledby="fulltext-qa-heading">
    <h4 id="fulltext-qa-heading" tabIndex={-1}>Search inside the PDFs</h4>
    <p>Use words from the notice to find passages, including text that did not change. The browser checks that both PDFs match the comparison, then searches their text on this device without uploading either file.</p>
    <p>This search reads selectable text, not words visible only in a scanned image. Multiple columns can change the order of extracted words. Check the quoted page before relying on a result.</p>
    <div className="local-search-entry">
      <button type="button" className="review-button" ref={indexActionRef}
        onClick={() => {
          if (search.blocked) return;
          if (search.canSearch) inputRef.current?.focus();
          else void indexFiles();
        }}
        disabled={!original || !revised} aria-disabled={search.blocked || undefined}
        aria-describedby="pdf-text-search-status"
        aria-controls={search.canSearch ? 'printed-pdf-search' : undefined}>
        {search.action}
      </button>
      <p id="pdf-text-search-status" className="local-search-status" role="status">
        {search.status}
      </p>
    </div>
    {!original || !revised ? <p className="chat-warning">Both local PDF files must be attached to use this feature.</p> : null}
    {error && <p role="alert" className="chat-warning">{error}</p>}
    {search.empty && <p className="chat-warning">Check the source pages directly. This browser search does not run OCR.</p>}
    {source && <div className="chat-source-coverage">
      {source.documents.map(document => <p key={document.role}>
        <strong>{document.role === 'original' ? 'Original' : 'Revised'}:</strong>
        {' '}{document.pagesWithText}/{document.totalPages} pages with browser-extracted text;
        {' '}{document.extractedPassages} indexed passage(s).
      </p>)}
      {source.warnings.map(warning => <p className="chat-warning" key={warning}>{warning}</p>)}
    </div>}
    {index && source && <CitationAuditPanel report={report} source={source} onOpenPage={onOpenPage} />}
    {search.canSearch && <>
      <form id="printed-pdf-search" className="chat-input-form" onSubmit={submit}>
        <label htmlFor="noticebridge-fulltext-question">Question about printed PDF text</label>
        <textarea id="noticebridge-fulltext-question" ref={inputRef} rows={2}
          value={question} maxLength={500} onChange={event => setQuestion(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              ask(question);
            }
          }} placeholder="Example: Where is the payment procedure described?" />
        <div className="chat-controls"><span>Answers only quote extracted source text</span>
          <button type="submit" className="primary-button" disabled={!question.trim()}>Search text</button></div>
      </form>
      <div className="chat-history" role="log" aria-live="polite" aria-relevant="additions"
        aria-label="Local PDF text questions">
        {history.map(exchange => <article className="chat-exchange" key={exchange.id}>
          <p className="chat-user-question"><strong>Question:</strong> {exchange.question}</p>
          <div className="chat-answer">
            <h4>{exchange.answer.heading}</h4>
            {exchange.answer.sentences.map((sentence, i) => <p key={i}>{sentence}</p>)}
            {exchange.answer.citations.length > 0 && <ol className="chat-fulltext-quotes">
              {exchange.answer.citations.map((citation, i) => <FullTextCitationItem
                key={citation.role + '-' + citation.page + '-' + i} citation={citation} onOpenPage={onOpenPage} />)}
            </ol>}
            <p className="chat-limitation"><strong>Verify:</strong> {exchange.answer.warning}</p>
          </div>
        </article>)}
      </div>
      {history.length > 0 && <div className="chat-actions">
        <button type="button" className="review-button" onClick={exportHistory}>Export text Q&amp;A (JSON)</button>
        <button type="button" className="review-button" onClick={clearHistory}>Clear text Q&amp;A</button>
      </div>}
    </>}
  </section>;
}

function FullTextCitationItem({ citation, onOpenPage }: {
  citation: FullTextCitation;
  onOpenPage: (role: DocumentRole, page: number, filename: string) => void;
}) {
  const sourceId = useId();
  return <li>
    <strong id={sourceId + "-page"}>{citation.role === 'original' ? 'Original' : 'Revised'} · Page {citation.page}</strong>
    <p id={sourceId + "-file"} className="chat-source-file" title={citation.filename}>{citation.filename}</p>
    <blockquote>{citation.text}</blockquote>
    {citation.conditionContext && <div className="chat-deadline-context">
      <strong>Nearby deadline wording on this page</strong>
      {citation.conditionContext.map(text => <blockquote key={text}>{text}</blockquote>)}
    </div>}
    <button type="button" className="source-button" aria-describedby={sourceId + "-page " + sourceId + "-file"}
      onClick={() => onOpenPage(citation.role, citation.page, citation.filename)}>
      Open source PDF page
    </button>
  </li>;
}
