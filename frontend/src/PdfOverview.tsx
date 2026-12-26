import { useEffect, useRef, useState } from 'react';
import type { DocumentRole, Report } from './comparison';
import { parseOverviewQuestion, selectOverview, type PdfOverview } from './chat/pdfOverview.ts';
import { extractBrowserPdfOpening, makeBrowserPdfLoader, SourceIndexError } from './chat/pdfText.ts';

export type PdfOverviewRequest = { id: number; question: string };

export default function PdfOverviewCard({ request, report, original, revised, onOpenPage }: {
  request: PdfOverviewRequest;
  report: Report;
  original: File | null;
  revised: File | null;
  onOpenPage: (role: DocumentRole, page: number, filename: string) => void;
}) {
  const [role, setRole] = useState<DocumentRole | null>(() => parseOverviewQuestion(request.question)?.role ?? null);
  const [resolved, setResolved] = useState<{ file: File; report: Report; overview: PdfOverview } | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const generation = useRef(0);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  const file = role === 'original' ? original : role === 'revised' ? revised : null;
  // Suppress stale quotes even during the render before the file-change effect.
  const result = resolved && resolved.file === file && resolved.report === report ? resolved.overview : null;

  function selectRole(next: DocumentRole) {
    if (role === next) return;
    generation.current += 1;
    setResolved(null);
    setError('');
    setLoading(true);
    setRole(next);
  }

  useEffect(() => {
    const token = ++generation.current;
    const controller = new AbortController();
    setResolved(null);
    setError('');
    if (!file || !role) {
      setLoading(false);
      return () => controller.abort();
    }
    setLoading(true);
    void (async () => {
      try {
        const loader = await makeBrowserPdfLoader();
        const { passages, coverage, openingPages } = await extractBrowserPdfOpening(
          { file, role }, report, loader, controller.signal,
        );
        if (!controller.signal.aborted && token === generation.current) {
          setResolved({ file, report, overview: selectOverview(passages, coverage, openingPages) });
        }
      } catch (cause) {
        if (!controller.signal.aborted && token === generation.current) {
          setError(cause instanceof SourceIndexError
            ? cause.message
            : 'I could not read the opening of this PDF. Open the PDF to check it directly.');
        }
      } finally {
        if (!controller.signal.aborted && token === generation.current) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [file, report, role]);

  const quotes = result ? [result.heading, result.purpose, ...result.openingQuotes].filter(
    (quote): quote is NonNullable<typeof quote> => Boolean(quote),
  ) : [];

  return <article className="chat-answer" aria-labelledby="pdf-overview-heading">
    <p className="chat-user-question"><strong>Question:</strong> {request.question}</p>
    <h4 id="pdf-overview-heading" ref={heading} tabIndex={-1}>What the PDF is about</h4>
    {original || revised ? <>
      <p>{role ? 'You can switch PDFs to read the other opening.' : 'Which PDF do you mean?'}</p>
      <div className="chat-suggestions" aria-label="Choose a PDF">
        {(['original', 'revised'] as const).map(choice => <button
          key={choice} type="button" className="chat-suggestion"
          disabled={choice === 'original' ? !original : !revised}
          aria-pressed={role === choice} onClick={() => selectRole(choice)}>
          {choice === 'original' ? 'Original PDF' : 'Updated PDF'}
        </button>)}
      </div>
      {role && !file && <p role="status">That PDF is not available here. Choose the other PDF or compare the files again.</p>}
    </> : <p role="status">Open a sample or compare two PDFs to ask about one.</p>}
    <div role="status" aria-live="polite" aria-atomic="true">
      {loading && <p>Reading the opening of this PDF…</p>}
      {error && <p>{error}</p>}
      {result && (quotes.length
        ? <p>{result.purpose ? 'The opening names this subject or purpose:'
          : result.heading ? 'Here is a heading from the opening:' : 'I found no clear title. Here is text from the opening:'}</p>
        : <p>{result.coverage.pagesWithText
          ? 'I did not find enough topic text in the opening.'
          : 'I found no readable text in the opening. If the page is scanned, open the PDF or use OCR.'}</p>)}
    </div>
    {quotes.length > 0 && <ol className="chat-fulltext-quotes" aria-label="Quoted PDF text">
      {quotes.map(quote => <li key={quote.ordinal}>
        <blockquote>{quote.text}</blockquote>
        <button type="button" className="source-button"
          onClick={() => onOpenPage(quote.role, quote.page, quote.filename)}>
          Open PDF page {quote.page}
        </button>
      </li>)}
    </ol>}
    {result && <p className="chat-limitation">Based on the first {result.openingPages === 1
      ? 'page' : `${result.openingPages} pages`} of {result.coverage.filename}.
      This is quoted text, not a full summary.</p>}
  </article>;
}
