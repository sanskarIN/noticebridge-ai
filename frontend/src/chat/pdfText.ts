/**
 * Optional, private, browser-side PDF text-layer indexing.
 *
 * This is separate from the server's comparison parser. It is not evidence of
 * an official change: different PDF text engines may order words differently,
 * and tables/scans may have missing or ambiguous text. We expose the exact
 * page and its extracted quotation, never a simulated highlight bbox.
 */
import type { DocumentRole, Report } from '../comparison';
import { canonicalTokens, normalizeText, splitTokens } from './language.ts';

export type BrowserPdfTextItem = {
  str: string;
  hasEOL?: boolean;
  transform?: number[];
  width?: number;
};
export type BrowserPdfPage = {
  getTextContent: () => Promise<{ items: readonly unknown[] }>;
};
export type BrowserPdfReader = {
  numPages: number;
  getPage: (number: number) => Promise<BrowserPdfPage>;
  destroy: () => Promise<void> | void;
};
export type BrowserPdfLoader = (data: Uint8Array, signal?: AbortSignal) => Promise<BrowserPdfReader>;
export type BrowserPdfOpener = (data: Uint8Array) => Promise<BrowserPdfReader>;

export type PagePassage = {
  role: DocumentRole;
  filename: string;
  page: number;
  text: string;
  textLayerOnly: true;
  /** Text block order in the browser parser, not a stable evidence ID. */
  ordinal: number;
};

export type SourceTextCoverage = {
  role: DocumentRole;
  filename: string;
  sha256: string;
  totalPages: number;
  pagesWithText: number;
  pagesWithoutText: readonly number[];
  extractedPassages: number;
  truncatedPassages: number;
  textCharacters: number;
  limitsReached: boolean;
};

export type BrowserSourceIndex = {
  passages: readonly PagePassage[];
  documents: readonly SourceTextCoverage[];
  limited: boolean;
  warnings: readonly string[];
};

export type LoadedPdf = { file: File; role: DocumentRole };

const MAX_PDF_BYTES = 10 * 1024 * 1024;
const MAX_PAGES = 80;
const MAX_PASSAGES = 12000;
const MAX_PAGE_ITEMS = 10000;
const MAX_PAGE_TEXT_CHARACTERS = 80000;
const MAX_TOTAL_CHARACTERS = 1_000_000;
const MAX_LINE_LENGTH = 800;
const MAX_SEGMENT_LENGTH = 320;
const MAX_SOURCES = 2;
const OVERVIEW_OPENING_PAGES = 2;

export class SourceIndexError extends Error {
  readonly role: DocumentRole | null;
  constructor(message: string, role: DocumentRole | null = null) {
    super(message);
    this.role = role;
    this.name = 'SourceIndexError';
  }
}

export function isTextItem(value: unknown): value is BrowserPdfTextItem {
  return value !== null && typeof value === 'object' &&
    'str' in value && typeof (value as { str: unknown }).str === 'string';
}

/** A line is bounded before building browser search terms, not only after. */
export function extractPageLines(items: readonly unknown[]): { lines: string[]; truncated: boolean } {
  // PDF streams may decompress to far more text than their compressed file
  // size suggests. Stop touching text after a strict per-page character cap.
  let consumedCharacters = 0;
  let truncated = items.length > MAX_PAGE_ITEMS;
  const result: string[] = [];
  let buffer = '';
  let previousY: number | null = null;
  let previousX: number | null = null;
  let previousEndX: number | null = null;
  const flush = () => {
    const text = buffer.replace(/\s+/gu, ' ').trim();
    if (text) result.push(text);
    buffer = '';
  };
  for (const item of items.slice(0, MAX_PAGE_ITEMS)) {
    if (!isTextItem(item)) continue;
    const remaining = MAX_PAGE_TEXT_CHARACTERS - consumedCharacters;
    if (remaining <= 0) { truncated = true; break; }
    // Slice before normalization so a pathological single PDF.js item cannot
    // expand this function's memory and CPU requirements without a bound.
    const raw = item.str.length > remaining ? item.str.slice(0, remaining) : item.str;
    consumedCharacters += raw.length;
    if (raw.length < item.str.length) truncated = true;
    const word = raw.replace(/\s+/gu, ' ').trim();
    const y = Array.isArray(item.transform) && typeof item.transform[5] === 'number' &&
      Number.isFinite(item.transform[5]) ? item.transform[5] : null;
    const x = Array.isArray(item.transform) && typeof item.transform[4] === 'number' &&
      Number.isFinite(item.transform[4]) ? item.transform[4] : null;
    const width = typeof item.width === 'number' && Number.isFinite(item.width) &&
      item.width >= 0 && item.width <= 100000 ? item.width : null;
    // Text positioned on another baseline must not be spliced into the same
    // factual sentence. Keep the rule conservative for table columns.
    if (y !== null && previousY !== null && Math.abs(y - previousY) > 3.5) flush();
    // PDF.js can emit an entire visual row from unrelated table columns.
    // A large geometrical gap or an abrupt backwards jump is a stronger
    // signal to separate quotations than a shared baseline is to join them.
    if (x !== null && previousX !== null && buffer) {
      if (x < previousX - 15 ||
          (previousEndX !== null && x > previousEndX + 80)) flush();
    }
    if (word.length > MAX_LINE_LENGTH) {
      flush();
      for (let start = 0; start < word.length; start += MAX_LINE_LENGTH) {
        result.push(word.slice(start, start + MAX_LINE_LENGTH));
      }
      previousY = y;
      continue;
    }
    if (word && buffer.length + word.length + 1 > MAX_LINE_LENGTH) flush();
    if (word) buffer += `${buffer ? ' ' : ''}${word}`;
    if (item.hasEOL) flush();
    if (y !== null) previousY = y;
    if (x !== null) previousX = x;
    previousEndX = x !== null && width !== null ? x + width : null;
    if (raw.length < item.str.length) break;
  }
  flush();
  return { lines: result, truncated };
}

export function linesFromTextItems(items: readonly unknown[]): string[] {
  return extractPageLines(items).lines;
}

/** Split long browser text lines, without combining distinct PDF pages. */
export function passagesFromLines(lines: readonly string[], role: DocumentRole,
  filename: string, page: number, startOrdinal = 0): PagePassage[] {
  const results: PagePassage[] = [];
  for (const line of lines) {
    const normalized = line.replace(/\s+/gu, ' ').trim();
    if (!normalized) continue;
    if (normalized.length <= MAX_SEGMENT_LENGTH) {
      results.push({ role, filename, page, text: normalized, textLayerOnly: true,
        ordinal: startOrdinal + results.length });
      continue;
    }
    // Word-boundary splits ensure the user sees the exact contiguous source
    // span; no ellipsis is inserted into a citation as if it were PDF text.
    let rest = normalized;
    while (rest.length) {
      let boundary = Math.min(MAX_SEGMENT_LENGTH, rest.length);
      if (boundary < rest.length) {
        const wordBreak = rest.lastIndexOf(' ', boundary);
        if (wordBreak >= Math.floor(MAX_SEGMENT_LENGTH / 2)) boundary = wordBreak;
      }
      const part = rest.slice(0, boundary).trim();
      if (part) {
        results.push({ role, filename, page, text: part, textLayerOnly: true,
          ordinal: startOrdinal + results.length });
      }
      rest = rest.slice(boundary).trimStart();
    }
  }
  return results;
}

export async function sha256Hex(bytes: Uint8Array): Promise<string> {
  if (!globalThis.crypto?.subtle) {
    throw new SourceIndexError('Local cryptographic verification is unavailable in this browser.');
  }
  const safeCopy = bytes.slice();
  const digest = await globalThis.crypto.subtle.digest('SHA-256', safeCopy);
  return [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
}

function indexingAborted(): DOMException {
  return new DOMException('Local source indexing was cancelled', 'AbortError');
}

function abortIfNeeded(signal?: AbortSignal): void {
  if (signal?.aborted) throw indexingAborted();
}

/** Consume a late rejection, or hand a late resource to its owner for cleanup. */
function awaitWithAbort<T>(pending: Promise<T>, signal?: AbortSignal, disposeLate?: (value: T) => void): Promise<T> {
  if (!signal) return pending;
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(indexingAborted());
    signal.addEventListener('abort', onAbort, { once: true });
    if (signal.aborted) onAbort();
    void pending.then(value => {
      signal.removeEventListener('abort', onAbort);
      if (signal.aborted && disposeLate) disposeLate(value);
      else resolve(value);
    }, error => {
      signal.removeEventListener('abort', onAbort);
      reject(error);
    });
  });
}

function destroyOnce(destroy: () => Promise<void> | void): () => Promise<void> {
  let disposal: Promise<void> | undefined;
  return () => (disposal ??= Promise.resolve().then(destroy));
}

function discardCleanup(disposal: Promise<void>): void {
  // Cancellation must not be replaced by a worker teardown error.
  void disposal.catch(() => {});
}

type ExpectedPdf = { filename: string; sha256: string; page_count: number };

async function extractBrowserPdf(
  input: LoadedPdf, doc: ExpectedPdf | null, loader: BrowserPdfLoader, signal?: AbortSignal,
  pageBudget = MAX_PAGES,
): Promise<{ passages: PagePassage[]; coverage: SourceTextCoverage; warnings: string[] }> {
  abortIfNeeded(signal);
  const { file, role } = input;
  const filename = doc?.filename ?? (file.name.normalize('NFKC')
    .replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/gu, '').slice(0, 180).trim() || 'Attached PDF');
  // The backend NFKC-normalizes, strips control characters and truncates
  // display filenames. Hash verification, not the browser File.name, binds
  // these bytes to the exact PDF in the comparison report. Display only
  // the server's sanitized name on evidence cards.
  if (file.size < 1 || file.size > MAX_PDF_BYTES) {
    throw new SourceIndexError('The source PDF is empty or exceeds the 10 MiB browser limit.', role);
  }
  const data = new Uint8Array(await awaitWithAbort(file.arrayBuffer(), signal));
  abortIfNeeded(signal);
  if (data.byteLength !== file.size) {
    throw new SourceIndexError('The local PDF bytes are incomplete.', role);
  }
  // Reject obvious non-PDF uploads before parsing; a filename extension is not proof.
  const firstKilobyte = new TextDecoder('latin1').decode(data.slice(0, 1024));
  if (!firstKilobyte.includes('%PDF-')) {
    throw new SourceIndexError('Selected source does not have a PDF header.', role);
  }
  const hash = await awaitWithAbort(sha256Hex(data), signal);
  if (doc && hash !== doc.sha256) {
    throw new SourceIndexError('Selected PDF bytes do not match the comparison report fingerprint.', role);
  }
  abortIfNeeded(signal);
  let destroyReader: (() => Promise<void>) | undefined;
  const warnings: string[] = [];
  try {
    const reader = await awaitWithAbort(loader(data, signal), signal, late =>
      discardCleanup(Promise.resolve().then(() => late.destroy())));
    destroyReader = destroyOnce(() => reader.destroy());
    abortIfNeeded(signal);
    if (!Number.isInteger(reader.numPages) || reader.numPages < 1 || reader.numPages > MAX_PAGES) {
      throw new SourceIndexError('The PDF has an unsupported number of pages.', role);
    }
    if (doc && doc.page_count !== reader.numPages) {
      throw new SourceIndexError('Browser and server disagree on the number of PDF pages.', role);
    }
    const passages: PagePassage[] = [];
    const pagesWithoutText: number[] = [];
    let textCharacters = 0;
    let pagesWithText = 0;
    let truncatedPassages = 0;
    let limitsReached = false;
    for (let pageNumber = 1; pageNumber <= Math.min(reader.numPages, pageBudget); pageNumber += 1) {
      abortIfNeeded(signal);
      const page = await awaitWithAbort(reader.getPage(pageNumber), signal);
      abortIfNeeded(signal);
      const content = await awaitWithAbort(page.getTextContent(), signal);
      abortIfNeeded(signal);
      if (!Array.isArray(content.items)) {
        throw new SourceIndexError('The PDF text layer returned an invalid page.', role);
      }
      if (content.items.length > MAX_PAGE_ITEMS) {
        warnings.push(`${role} page ${pageNumber} contained too many browser text items; later items were not indexed.`);
        truncatedPassages += content.items.length - MAX_PAGE_ITEMS;
      }
      const extraction = extractPageLines(content.items);
      if (extraction.truncated) {
        warnings.push(`${role} page ${pageNumber} exceeded the browser text extraction budget; some text was not indexed.`);
        truncatedPassages += 1;
      }
      const parts = passagesFromLines(extraction.lines, role, filename, pageNumber, passages.length);
      if (parts.length) pagesWithText += 1;
      else pagesWithoutText.push(pageNumber);
      for (const part of parts) {
        if (passages.length >= MAX_PASSAGES || textCharacters + part.text.length > MAX_TOTAL_CHARACTERS) {
          limitsReached = true;
          truncatedPassages += parts.length;
          break;
        }
        passages.push(part);
        textCharacters += part.text.length;
      }
      if (limitsReached) break;
    }
    if (limitsReached) warnings.push(`${role}: browser text index reached its size limit; answers may omit later source passages.`);
    if (pagesWithoutText.length) warnings.push(`${role}: ${pagesWithoutText.length} PDF page(s) have no embedded text; browser indexing does not perform OCR.`);
    return {
      passages, warnings,
      coverage: {
        role, filename, sha256: hash, totalPages: reader.numPages,
        pagesWithText, pagesWithoutText, extractedPassages: passages.length,
        truncatedPassages, textCharacters, limitsReached,
      },
    };
  } finally {
    // Always destroy the PDF.js document and its worker-side buffers.
    if (destroyReader) {
      const disposal = destroyReader();
      if (signal?.aborted) discardCleanup(disposal);
      else await awaitWithAbort(disposal, signal);
    }
  }
}

async function openAndExtract(
  input: LoadedPdf, report: Report, loader: BrowserPdfLoader, signal?: AbortSignal,
  pageBudget = MAX_PAGES,
) {
  const doc = report.documents.find(candidate => candidate.id === input.role);
  if (!doc) throw new SourceIndexError('The source role does not occur in this comparison.', input.role);
  return extractBrowserPdf(input, doc, loader, signal, pageBudget);
}

/** Index one locally selected PDF without representing it as a comparison report. */
export function extractStandaloneBrowserPdf(file: File, loader: BrowserPdfLoader, signal?: AbortSignal) {
  return extractBrowserPdf({ file, role: 'original' }, null, loader, signal);
}

/** Read up to two opening pages of one report-bound PDF, not the other file. */
export async function extractBrowserPdfOpening(
  input: LoadedPdf, report: Report, loader: BrowserPdfLoader, signal?: AbortSignal,
) {
  const result = await openAndExtract(input, report, loader, signal, OVERVIEW_OPENING_PAGES);
  return { ...result, openingPages: Math.min(result.coverage.totalPages, OVERVIEW_OPENING_PAGES) };
}

/**
 * Do not silently use only one document if the other fails: a question about
 * comparisons requires both files to be from the actual report.
 */
export async function buildBrowserSourceIndex(
  files: readonly LoadedPdf[], report: Report, loader: BrowserPdfLoader,
  signal?: AbortSignal,
): Promise<BrowserSourceIndex> {
  if (files.length !== MAX_SOURCES ||
    files[0].role !== 'original' || files[1].role !== 'revised' ||
    files[0].file === files[1].file) {
    throw new SourceIndexError('Select distinct original and revised source PDFs.');
  }
  const passages: PagePassage[] = [];
  const documents: SourceTextCoverage[] = [];
  const warnings: string[] = [];
  for (const file of files) {
    abortIfNeeded(signal);
    const result = await openAndExtract(file, report, loader, signal);
    passages.push(...result.passages);
    documents.push(result.coverage);
    warnings.push(...result.warnings);
  }
  return {
    passages, documents, warnings,
    limited: documents.some(document => document.limitsReached || document.truncatedPassages > 0),
  };
}

/** Dynamic import keeps the PDF parser off the initial route's critical path. */
export async function makeBrowserPdfLoader(): Promise<BrowserPdfLoader> {
  const { getDocument, GlobalWorkerOptions } = await import('pdfjs-dist');
  const worker = await import('pdfjs-dist/build/pdf.worker.min.mjs?url');
  GlobalWorkerOptions.workerSrc = worker.default;
  return async (data: Uint8Array, signal?: AbortSignal) => {
    abortIfNeeded(signal);
    // Match the source preview's conservative PDF.js parser settings.
    const task = getDocument({
      data, isEvalSupported: false, enableXfa: false,
      disableAutoFetch: true, disableStream: true,
    });
    // PDFDocumentProxy.destroy delegates to this same loading task. Destroy
    // once, including while its initial worker handshake is still pending.
    const destroy = destroyOnce(() => task.destroy());
    const cancelOpening = () => discardCleanup(destroy());
    signal?.addEventListener('abort', cancelOpening, { once: true });
    try {
      const document = await awaitWithAbort(task.promise, signal);
      abortIfNeeded(signal);
      return {
        numPages: document.numPages,
        getPage: number => document.getPage(number),
        destroy,
      };
    } catch (error) {
      discardCleanup(destroy());
      throw error;
    } finally {
      signal?.removeEventListener('abort', cancelOpening);
    }
  };
}

/** Compact diagnostics without exposing user PDF contents. */
export function sourceIndexSummary(index: BrowserSourceIndex) {
  return index.documents.map(document => ({
    role: document.role,
    pages: document.totalPages,
    readable: document.pagesWithText,
    empty: document.pagesWithoutText.length,
    passages: document.extractedPassages,
    limited: document.limitsReached,
  }));
}

/** Normalized index vocabulary used only for matching, never quoted to users. */
export function tokensForPassage(passage: PagePassage): ReadonlySet<string> {
  return new Set(canonicalTokens(splitTokens(normalizeText(passage.text))));
}
