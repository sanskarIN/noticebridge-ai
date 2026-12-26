import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import type { DocumentRole, Evidence, Report } from './comparison';
import FullTextWorkbench from './FullTextWorkbench';
import PdfOverviewCard, { type PdfOverviewRequest } from './PdfOverview';
import { OVERVIEW_QUESTION, parseOverviewQuestion } from './chat/pdfOverview.ts';
import { answerQuestion } from './chat/answers.ts';
import { buildChatIndex } from './chat/index.ts';
import { suggestedQuestions } from './chat/suggestions.ts';
import { appendExchange, exportQuestionsForReplay, exportTranscript } from './chat/transcript.ts';
import { restoreChatFile } from './chat/restore.ts';
import type { ChatAnswer, ChatExchange, SourceCitation } from './chat/types';
import { MAX_QUESTION_LENGTH } from './chat/types';
import './chat.css';

/** The browser performs this report-only Q&A without contacting a chat server. */
export default function ChatWorkbench({ report, checked, onOpen, sourceFilesAvailable = true, original = null, revised = null, onOpenPage }: {
  report: Report;
  checked: ReadonlySet<string>;
  onOpen: (evidence: Evidence) => void;
  sourceFilesAvailable?: boolean;
  original?: File | null;
  revised?: File | null;
  onOpenPage: (role: DocumentRole, page: number, filename: string) => void;
}) {
  const index = useMemo(() => buildChatIndex(report), [report]);
  const suggestions = useMemo(() => suggestedQuestions(report), [report]);
  const [question, setQuestion] = useState('');
  const [overview, setOverview] = useState<PdfOverviewRequest | null>(null);
  const overviewId = useRef(0);
  const [history, setHistory] = useState<ChatExchange[]>([]);
  const [notice, setNotice] = useState('');
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const latestAnswerRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const idRef = useRef(0);
  const restoreVersionRef = useRef(0);
  const activeReportRef = useRef(report);
  // React effects run after render. Check this ref before committing an
  // asynchronous restore, even if a new report has not run its reset effect.
  activeReportRef.current = report;

  useEffect(() => {
    restoreVersionRef.current += 1;
    setQuestion('');
    setHistory([]);
    setOverview(null);
    setNotice('');
    idRef.current = 0;
  }, [report]);

  function ask(value: string) {
    const trimmed = value.trim();
    if (!trimmed) return;
    if (trimmed.length > MAX_QUESTION_LENGTH) {
      setNotice(`Questions must be at most ${MAX_QUESTION_LENGTH} characters.`);
      return;
    }
    // A new question wins over an older, in-flight transcript import.
    restoreVersionRef.current += 1;
    if (parseOverviewQuestion(trimmed)) {
      setOverview({ id: ++overviewId.current, question: trimmed });
      setQuestion('');
      setNotice('');
      return;
    }
    setOverview(null);
    const previous = history.at(-1) ?? null;
    const answer = answerQuestion(index, trimmed, { previous, reviewed: checked });
    idRef.current += 1;
    setHistory(current => appendExchange(current, {
      id: idRef.current, question: trimmed, answer,
    }));
    setQuestion('');
    setNotice('');
    // A live status region reads the answer to screen readers without moving
    // the keyboard focus away from the question input.
    inputRef.current?.focus();
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    ask(question);
  }

  function onQuestionKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      ask(question);
    }
  }

  function saveHistory(kind: 'evidence' | 'questions') {
    if (!history.length) return;
    const content = kind === 'questions'
      ? exportQuestionsForReplay(report, history)
      : exportTranscript(report, history);
    const url = URL.createObjectURL(new Blob([content], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = kind === 'questions'
      ? 'noticebridge-chat-questions.json'
      : 'noticebridge-chat-evidence.json';
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function onRestoreFile(file: File | null) {
    if (!file) return;
    const token = ++restoreVersionRef.current;
    const sourceReport = report;
    try {
      const restored = await restoreChatFile(sourceReport, file);
      if (token !== restoreVersionRef.current || activeReportRef.current !== sourceReport) return;
      setHistory(restored.history);
      setOverview(null);
      idRef.current = restored.restoredExchangeCount;
      setNotice(restored.warnings.join(' '));
      inputRef.current?.focus();
    } catch (error) {
      if (token !== restoreVersionRef.current || activeReportRef.current !== sourceReport) return;
      setNotice(error instanceof Error ? error.message : 'Could not read chat export');
    }
  }

  function clearHistory() {
    restoreVersionRef.current += 1;
    setHistory([]);
    setOverview(null);
    setNotice('');
    inputRef.current?.focus();
  }

  return <section className="chat-workbench" aria-labelledby="chat-heading">
    <div className="chat-header">
      <div>
        <h3 id="chat-heading" tabIndex={-1}>Ask about this comparison</h3>
        <p>See answers alongside the source passages they use.</p>
      </div>
      <span className="chat-local-label">Runs on this device</span>
    </div>
    <p className="chat-boundary" id="chat-scope">
      Ask what changed in this comparison. For a PDF topic, we look at the opening pages of the notice you choose.
      {sourceFilesAvailable && original && revised && <>
        {' '}For details not covered by the comparison, <a href="#fulltext-qa-heading">search the PDFs</a>.
      </>}
    </p>
    {index.limited && <p className="chat-index-warning" role="status">
      This report exceeds the interactive search limit. {index.omittedFindings} later
      finding(s) were not indexed; use the complete findings list for them.
    </p>}
    <div className="chat-prompt-tray">
      <p id="chat-suggestions-heading">Try a question</p>
      <div className="chat-suggestions" role="group" aria-labelledby="chat-suggestions-heading">
        {[OVERVIEW_QUESTION, ...suggestions].map(suggestion => <button type="button" className="chat-suggestion"
          key={suggestion} onClick={() => ask(suggestion)}>{suggestion}</button>)}
      </div>
    </div>
    {history.length > 0 && <div className="chat-history" role="log"
      aria-label="Questions and evidence-grounded answers" aria-live="polite" aria-relevant="additions">
      {history.map((exchange, index) => <div className="chat-exchange" key={exchange.id}
        ref={index === history.length - 1 ? latestAnswerRef : undefined}
        tabIndex={index === history.length - 1 ? -1 : undefined}>
        <p className="chat-user-question"><strong>Question:</strong> {exchange.question}</p>
        <AnswerCard answer={exchange.answer} onOpen={onOpen}
          sourceFilesAvailable={sourceFilesAvailable} />
        {index === history.length - 1 && exchange.answer.kind === 'no_evidence' && (
          <div className="chat-recovery">
            <p>This answer does not tell you whether the detail is missing from the notices.</p>
            {sourceFilesAvailable && original && revised ? <>
              <p>Looking for an unchanged detail? Search both PDFs for words in the notice.
                This searches selectable text only, not images or scans.</p>
              <a href="#fulltext-qa-heading">Search the PDFs</a>
            </> : <p>Attach both PDFs to search their text for an unchanged detail.</p>}
          </div>
        )}
      </div>)}
    </div>}
    {overview && <PdfOverviewCard key={overview.id} request={overview} report={report}
      original={original} revised={revised} onOpenPage={onOpenPage} />}
    <form className="chat-input-form" onSubmit={onSubmit}>
      <label htmlFor="noticebridge-chat-question">Your question</label>
      <textarea id="noticebridge-chat-question" ref={inputRef} rows={2}
        placeholder="Example: Which registration deadlines changed?"
        value={question} maxLength={MAX_QUESTION_LENGTH} onChange={event => setQuestion(event.target.value)}
        onKeyDown={onQuestionKeyDown} aria-describedby="chat-scope chat-help chat-length" />
      <div className="chat-controls">
        <span id="chat-help">Enter to ask · Shift+Enter for a new line</span>
        <span id="chat-length" className="chat-length">{question.length}/{MAX_QUESTION_LENGTH}</span>
        <button type="submit" className="primary-button" disabled={!question.trim()}>Ask</button>
      </div>
      {notice && <p role="alert" className="chat-warning">{notice}</p>}
    </form>
    {history.length > 0 && <div className="chat-actions">
      <button className="review-button" type="button" onClick={() => latestAnswerRef.current?.focus()}>
        Go to latest comparison answer
      </button>
      <button className="review-button" type="button" onClick={() => saveHistory('evidence')}>Export chat evidence (JSON)</button>
        <button className="review-button" type="button" onClick={() => saveHistory('questions')}
          aria-describedby="chat-questions-export-note">Export questions for restore (JSON)</button>
        <p id="chat-questions-export-note" className="chat-boundary">
          This includes your questions, comparison filenames and fingerprints, not answers, source quotations, citations or PDFs.
          Keep the download private if those details are sensitive. Clearing chat does not delete downloads.
        </p>
      <button className="review-button" type="button" onClick={clearHistory}>Clear conversation</button>
    </div>}
    <div className="chat-restore">
      <label htmlFor="noticebridge-chat-restore">Restore your local chat export (JSON)</label>
      <input id="noticebridge-chat-restore" type="file" accept=".json,application/json"
        ref={fileInputRef} onChange={event => {
          const selected = event.currentTarget.files?.[0] ?? null;
          event.currentTarget.value = '';
          void onRestoreFile(selected);
        }} />
      <p>Restoration rebuilds every answer from the current comparison; imported answer text is never trusted.</p>
    </div>
    <FullTextWorkbench report={report} original={original} revised={revised} onOpenPage={onOpenPage} />
  </section>;
}

function AnswerCard({ answer, onOpen, sourceFilesAvailable }: {
  answer: ChatAnswer;
  onOpen: (evidence: Evidence) => void;
  sourceFilesAvailable: boolean;
}) {
  return <div className="chat-answer">
    <h4>{answer.heading}</h4>
    {answer.kind !== 'findings' && answer.paragraphs.map((paragraph, index) => <p key={index}>{paragraph}</p>)}
    {answer.bullets.length > 0 && <ul className="chat-answer-points">
      {answer.bullets.map((bullet, index) => <li key={index}>{bullet}</li>)}
    </ul>}
    {answer.kind === 'findings' && answer.paragraphs.map((paragraph, index) => <p key={index}>{paragraph}</p>)}
    {answer.citations.length > 0 && <div className="chat-sources">
      <h5>Referenced source passages</h5>
      <ol>{answer.citations.map(citation => <li key={citation.id}>
        <CitationCard citation={citation} onOpen={onOpen}
          sourceFilesAvailable={sourceFilesAvailable} />
      </li>)}</ol>
    </div>}
    {answer.limitation && <p className="chat-limitation">
      {answer.citations.length > 0 && <strong>Verify against the notice: </strong>}{answer.limitation}
    </p>}
  </div>;
}

function CitationCard({ citation, onOpen, sourceFilesAvailable }: {
  citation: SourceCitation;
  onOpen: (evidence: Evidence) => void;
  sourceFilesAvailable: boolean;
}) {
  const sourceId = useId();
  return <div className="chat-citation">
    <div className="chat-citation-head">
      <strong id={sourceId + "-page"}>{citation.documentId === 'original' ? 'Original' : 'Revised'} · Page {citation.page}</strong>
      <span id={sourceId + "-finding"}>{citation.findingId} · {citation.method === 'ocr' ? 'OCR (review transcription)' : 'Extracted text'}</span>
    </div>
    <p id={sourceId + "-file"} className="chat-source-file" title={citation.filename}>{citation.filename}</p>
    <blockquote>{citation.text}</blockquote>
    <button type="button" className="source-button" disabled={!sourceFilesAvailable}
      aria-describedby={sourceId + "-page " + sourceId + "-file " + sourceId + "-finding"}
      onClick={() => onOpen(citation.evidence)}>
      {sourceFilesAvailable ? 'Open cited PDF page' : 'PDF source not attached'}
    </button>
  </div>;
}
