import type { DocumentRole } from '../comparison';
import type { PagePassage, SourceTextCoverage } from './pdfText.ts';

export const OVERVIEW_QUESTION = 'What is this PDF about?';

export type OverviewIntent = { role: DocumentRole | null };

/** Recognize overview questions, not facts, changed topics, or filenames. */
export function parseOverviewQuestion(question: string): OverviewIntent | null {
  const q = question.normalize('NFKC').toLowerCase().replace(/[’']/gu, ' ')
    .replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
  if (!q || q.length > 500 || /\b(?:changed?|differences?|compared?|versus|why|should|can i)\b/u.test(q)) return null;
  const document = /\b(?:pdfs?|notices?|documents?|files?|original|updated|revised)\b/u;
  if (!document.test(q)) return null;
  const overview = /\b(?:what|which) (?:is |was |s |are )?(?:the |main )*(?:topic|subject|purpose) (?:of |about |is )(?:this |that |the |my |your |our )?(?:first |second |original |updated |revised )?(?:pdfs?|notices?|documents?|files?)$/u.test(q)
    || /\bwhat (?:is|s|are|was) (?:[\p{L}\p{N}]+ ){0,6}(?:pdfs?|notices?|documents?|files?|original|updated|revised) about$/u.test(q)
    || /\b(?:what|which) (?:topic|subject) (?:does|did) (?:this |that |the )?(?:original |updated |revised )?(?:pdf|notice|document|file) cover$/u.test(q)
    || /^(?:please )?(?:give me (?:a|an) |show me (?:a|an) )?(?:summary|overview) of (?:[\p{L}\p{N}]+ ){0,4}(?:pdfs?|notices?|documents?|files?|original|updated|revised)$/u.test(q)
    || /^(?:please )?summari[sz]e (?:[\p{L}\p{N}]+ ){0,4}(?:pdfs?|notices?|documents?|files?|original|updated|revised)$/u.test(q);
  if (!overview) return null;
  const original = /\b(?:original|older|first)\b/u.test(q);
  const revised = /\b(?:updated|revised|newer|second)\b/u.test(q);
  return { role: original === revised ? null : original ? 'original' : 'revised' };
}

export type PdfOverview = {
  coverage: SourceTextCoverage;
  openingPages: number;
  heading: PagePassage | null;
  purpose: PagePassage | null;
  openingQuotes: readonly PagePassage[];
};

const PURPOSE = /^(?:subject|topic|purpose|regarding|re)\s*[:–—]\s*(?=\p{L})/iu;
const BANNER = /^(?:page\s*\d+|\d+\s*of\s*\d+|official\s+notice|public\s+notice|notice|announcement|government|circular|memorandum)$/iu;
const ADMIN = /^(?:reference|ref|notice no|notice number|date|issued|published|original|updated|revised|application deadline|application fee|interview booking deadline|eligibility|required documents|application portal)\b|fictional notice|test document|synthetic content|https?:\/\//iu;

function meaningfulOpeningLine({ text }: PagePassage) {
  return !BANNER.test(text) && !ADMIN.test(text) &&
    (text.match(/\p{L}+/gu)?.length ?? 0) >= 2 && !/[\u0000-\u001f\u007f]/u.test(text);
}

/**
 * Show source excerpts, not an invented semantic summary. Only find a likely
 * title near the first readable opening and only treat explicit subject/purpose
 * lines as purpose. Never join lines, look at later pages, or use a filename.
 */
export function selectOverview(passages: readonly PagePassage[],
  coverage: SourceTextCoverage, openingPages: number): PdfOverview {
  const eligible = passages.filter(passage => passage.role === coverage.role &&
    passage.filename === coverage.filename && passage.page >= 1 && passage.page <= openingPages &&
    meaningfulOpeningLine(passage));
  const openingPage = eligible[0]?.page;
  const first = eligible.filter(passage => passage.page === openingPage).slice(0, 8);
  const purpose = first.find(passage => PURPOSE.test(passage.text)) ?? null;
  const heading = first.slice(0, 4).find(({ text }) => !PURPOSE.test(text) &&
    !/[.!?;:]$/u.test(text) && !/[:;]/u.test(text) &&
    text.length <= 110 && /^\p{Lu}/u.test(text) &&
    (text.match(/\p{L}+/gu)?.length ?? 0) <= 14) ?? null;
  return {
    coverage, openingPages, heading, purpose,
    openingQuotes: !heading && !purpose ? first.slice(0, 2) : [],
  };
}
