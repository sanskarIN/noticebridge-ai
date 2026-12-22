import { selectOverview } from './pdfOverview.ts';
import type { DocumentChatAnswer } from './documentChat.ts';
import type { PagePassage } from './pdfText.ts';
import type { FullTextIndex } from './sourceAnswers.ts';

const MAX_OPENING_PASSAGES = 16;
const LABEL = /^(?:abstract|executive summary|summary|overview|introduction|subject|topic|purpose|regarding)[\s]*[:\u2013\u2014-]\s*/iu;
const BANNER = /^(?:contents|table of contents|index|abstract|executive summary|summary|overview|introduction|purpose|page\s*\d+|\d+\s*of\s*\d+|official notice|public notice)$/iu;
const ADMIN = /^(?:date|issued|publication date|contact|addresses|page|copyright|all rights reserved|disclaimer|application (?:fee|deadline)|deadline|effective date|eligibility)\b/iu;
const NON_PROSE = /[\u0000-\u001f\u007f\ufffd]|\u2026|\.{3}|https?:\/\/|\b(?:page deliberately left blank|all rights reserved)\b/iu;

/** Whole, general requests only. Specific-section or cross-document questions do not enter this path. */
export function isDocumentOverviewQuestion(question: string): boolean {
  const q = question.normalize('NFKC').toLowerCase().replace(/['\u2018\u2019]/gu, ' ')
    .replace(/[^\p{L}\p{N}]+/gu, ' ').trim().replace(/^please /u, '').replace(/ please$/u, '');
  const target = '(?:it|(?:this|the|attached|my)(?: (?:attached |uploaded )?(?:pdf|document|file|notice))?)';
  return new RegExp('^(?:what (?:(?:is|s) )?(?:in|inside) ' + target +
    '|what (?:is|s) ' + target + ' about' +
    '|what does ' + target + ' (?:cover|contain)' +
    '|what is (?:the )?(?:main )?(?:topic|subject|purpose) of ' + target +
    '|summari[sz]e ' + target +
    '|(?:give me (?:a|an) |show me (?:a|an) )?(?:brief )?(?:summary|overview) of ' + target + ')$', 'u').test(q);
}

function exactOpeningProse(passage: PagePassage): boolean {
  const { text } = passage;
  return passage.page === 1 && text.length >= 55 && text.length <= 300 &&
    (text.match(/\p{L}+/gu)?.length ?? 0) >= 9 &&
    /^\p{Lu}/u.test(text) && /[.!?]$/u.test(text) &&
    !ADMIN.test(text) && !NON_PROSE.test(text) && !/[:;]/u.test(text);
}

export function answerDocumentOverview(index: FullTextIndex, warning: string): DocumentChatAnswer {
  const coverage = index.source.documents[0];
  const pages = Math.min(coverage.totalPages, 2);
  const openingPages = index.source.passages.filter(item => item.page >= 1 && item.page <= pages &&
    item.role === coverage.role && item.filename === coverage.filename);
  const opening = openingPages.slice(0, MAX_OPENING_PASSAGES);
  const advertised = openingPages.filter(item => LABEL.test(item.text));
  const explicit = advertised.length === 1 && opening.includes(advertised[0]) ? advertised[0] : undefined;
  const labelText = explicit?.text.replace(LABEL, '') ?? '';
  // Explicit labels may be headlines rather than full sentences. Unlike unlabeled material, an
  // intact labeled line can be quoted as-is, but not if the source index had to truncate passages.
  const labeled = explicit && (labelText.match(/\p{L}+/gu)?.length ?? 0) >= 3 &&
    !NON_PROSE.test(labelText) && !/^see\b/iu.test(labelText) && coverage.truncatedPassages === 0 ? explicit : undefined;
  const heading = selectOverview(opening, coverage, pages).heading;
  const initialBody = opening.find(p => p.page === 1 && !BANNER.test(p.text) && p.ordinal !== heading?.ordinal);
  // Never skip unrecognized body prose to find a later "good-looking" sentence. The PDF supplies
  // extraction order, not certified column order, so a contents/index page is not body evidence.
  const hasContents = openingPages.some(p => p.page === 1 && /^(?:table of contents|contents|index)$/iu.test(p.text));
  const prose = advertised.length === 0 && !hasContents && initialBody && exactOpeningProse(initialBody) ? initialBody : undefined;
  const supported = labeled ?? prose;
  if (!supported) return {
    heading: 'No supported overview found',
    sentences: ['The first two pages did not provide a clear opening excerpt. Try asking about a specific detail in the PDF.'],
    citations: [], status: 'not_found', warning,
  };
  const excerpts = heading && !LABEL.test(heading.text) && !BANNER.test(heading.text) && !NON_PROSE.test(heading.text) &&
    heading.ordinal < supported.ordinal && heading.page === supported.page &&
    !opening.some(item => item.ordinal < heading.ordinal && item.page === heading.page && !BANNER.test(item.text))
    ? [heading, supported] : [supported];
  return {
    heading: 'Document overview',
    sentences: [
      'Here are opening excerpts from the PDF. This is not a full-document summary; open the cited page to read the text in context.',
      ...(index.source.limited ? ['Some pages or passages may not be readable.'] : []),
    ],
    citations: excerpts.map(({ filename, page, text }) => ({ filename, page, text })),
    status: index.source.limited ? 'incomplete' : 'sources_found', warning,
  };
}
