import { answerDocumentOverview, isDocumentOverviewQuestion } from './documentOverview.ts';
/** One-document browser-local evidence search. No comparison report or backend. */
import { parseIntent } from './intent.ts';
import { extractStandaloneBrowserPdf, makeBrowserPdfLoader, SourceIndexError, type BrowserPdfLoader } from './pdfText.ts';
import { answerFromFullText, buildFullTextIndex, type FullTextAnswer, type FullTextIndex } from './sourceAnswers.ts';
import { MAX_QUESTION_LENGTH } from './types.ts';

export type DocumentChatSource = Readonly<{
  filename: string;
  sha256: string;
  totalPages: number;
  pagesWithText: number;
  pagesWithoutText: readonly number[];
  limited: boolean;
}>;

export const DOCUMENT_COMPARE_HANDOFF = 'This chat reads one PDF. Comparing versions needs two PDFs and a configured comparison service. Your draft stays here; opening Compare does not upload your attachment.';

export type DocumentChatAnswer = Omit<FullTextAnswer, 'citations'> & {
  action?: 'open_compare';
  citations: readonly Readonly<{ filename: string; page: number; text: string; conditionContext?: readonly string[] }>[];
};

type ReadFailureKind = 'no_selectable_text' | 'password_required' | 'unreadable_pdf';
export type DocumentChatReadFailure = Readonly<{
  kind: ReadFailureKind;
  heading: string;
  nextStep: string;
  detail?: string;
  pagesWithoutText?: readonly number[];
}>;

class DocumentChatReadError extends SourceIndexError {
  readonly kind: ReadFailureKind;
  readonly pagesWithoutText: readonly number[];
  constructor(kind: ReadFailureKind, message: string, pagesWithoutText: readonly number[] = []) {
    super(message);
    this.kind = kind;
    this.pagesWithoutText = pagesWithoutText;
  }
}

export function describeDocumentChatReadFailure(reason: unknown): DocumentChatReadFailure {
  if (reason instanceof DocumentChatReadError && reason.kind === 'no_selectable_text') return {
    kind: 'no_selectable_text',
    heading: 'No selectable text was found.',
    nextStep: 'The PDF opened, but its pages may be blank, image-only, or missing a text layer. Replace it with a text-selectable PDF. This chat cannot read scans or run OCR.',
    pagesWithoutText: reason.pagesWithoutText,
  };
  if (reason instanceof DocumentChatReadError && reason.kind === 'password_required') return {
    kind: 'password_required',
    heading: 'This PDF is password-protected.',
    nextStep: 'Replace it with an unlocked copy that has selectable text.',
  };
  return {
    kind: 'unreadable_pdf',
    heading: 'This PDF could not be read.',
    nextStep: 'Text extraction did not complete. Check that it opens in a PDF viewer, or replace it with another text-selectable PDF.',
    ...(reason instanceof SourceIndexError && !(reason instanceof DocumentChatReadError) ? { detail: reason.message } : {}),
  };
}

// Only the exact live source object authorizes its in-memory evidence.
const indexes = new WeakMap<DocumentChatSource, FullTextIndex>();

export async function loadDocumentChat(file: File, signal?: AbortSignal, loader?: BrowserPdfLoader): Promise<DocumentChatSource> {
  if (signal?.aborted) throw new DOMException('Attachment cancelled', 'AbortError');
  if (!/\.pdf$/iu.test(file.name)) throw new SourceIndexError('Choose a PDF file. Other document formats are not supported here.');
  let result;
  try {
    result = await extractStandaloneBrowserPdf(file, loader ?? await makeBrowserPdfLoader(), signal);
  } catch (error) {
    if (signal?.aborted) throw new DOMException('Attachment cancelled', 'AbortError');
    if (error instanceof SourceIndexError) throw error;
    if (error instanceof Error && error.name === 'PasswordException') {
      throw new DocumentChatReadError('password_required', 'The PDF is password-protected. Choose an unlocked copy.');
    }
    throw new DocumentChatReadError('unreadable_pdf', 'This PDF could not be read. Try opening it in a PDF viewer or choose another copy.');
  }
  if (signal?.aborted) throw new DOMException('Attachment cancelled', 'AbortError');
  const { coverage, passages, warnings } = result;
  if (coverage.pagesWithText === 0) {
    throw new DocumentChatReadError('no_selectable_text', 'No selectable text was found. Scans and image-only PDFs are not supported here.',
      Object.freeze([...coverage.pagesWithoutText]));
  }
  const limited = coverage.limitsReached || coverage.truncatedPassages > 0 || coverage.pagesWithoutText.length > 0;
  const source = Object.freeze({
    filename: coverage.filename, sha256: coverage.sha256, totalPages: coverage.totalPages,
    pagesWithText: coverage.pagesWithText, pagesWithoutText: Object.freeze([...coverage.pagesWithoutText]), limited,
  });
  indexes.set(source, buildFullTextIndex({ passages, warnings, documents: [coverage], limited }));
  return source;
}

export function releaseDocumentChat(source: DocumentChatSource | null | undefined): void {
  if (source) indexes.delete(source);
}

export function answerDocumentChat(source: DocumentChatSource | null | undefined, question: string): DocumentChatAnswer {
  const index = source && indexes.get(source);
  const warning = 'This searches selectable PDF text. It cannot verify authenticity, interpret scans, or confirm that every page was readable.';
  if (!index) return {
    heading: 'Attach a PDF first',
    sentences: ['Attach one PDF with selectable text, then ask your question again.'],
    citations: [], status: 'not_found', warning,
  };
  const trimmed = question.trim();
  if (trimmed.length < 2 || trimmed.length > MAX_QUESTION_LENGTH) return {
    heading: 'Enter a question about your PDF',
    sentences: ['Use a question between 2 and 500 characters.'],
    citations: [], status: 'not_found', warning,
  };
  const intent = parseIntent(trimmed);
  if (intent.comparisonRequested || intent.requestedRole || intent.findingId) return {
    heading: 'This chat reads one PDF',
    sentences: [DOCUMENT_COMPARE_HANDOFF],
    citations: [], status: 'incomplete', warning, action: 'open_compare',
  };
  if (isDocumentOverviewQuestion(trimmed)) return answerDocumentOverview(index, warning);
  const answer = answerFromFullText(index, trimmed, 4);
  if (answer.status === 'not_found' && answer.citations.length === 0) return {
    ...answer,
    sentences: [
      'This PDF is attached, but the text searched did not supply a passage for this question.',
      'Try asking about one detail using words from the PDF, or check the document directly. This does not prove the information is absent.',
    ],
    citations: [], warning,
  };
  const citations = answer.citations.map(({ filename, page, text, conditionContext }) =>
    ({ filename, page, text, conditionContext }));
  const sentences = citations.length === 0 ? answer.sentences : [
    'These excerpts from your PDF may help answer the question. Open a page to check the wording in context.',
    ...answer.sentences.slice(1),
  ];
  return { ...answer, citations, sentences, warning };
}
