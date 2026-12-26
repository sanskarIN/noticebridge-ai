/** Local full-text PDF questions, distinct from comparison-report findings. */
import type { DocumentRole } from '../comparison';
import { parseIntent } from './intent.ts';
import { canonicalTokens, importantTokens, normalizeText, plural, quotedExcerpt, splitTokens } from './language.ts';
import type { BrowserSourceIndex, PagePassage } from './pdfText.ts';
import { tokensForPassage } from './pdfText.ts';
import type { QueryIntent } from './types';

export type FullTextCitation = {
  role: DocumentRole;
  filename: string;
  page: number;
  text: string;
  source: 'browser_text_layer';
  /** Verbatim neighboring deadline conditions on this same citation page. */
  conditionContext?: readonly string[];
};
export type FullTextAnswer = {
  heading: string;
  sentences: readonly string[];
  citations: readonly FullTextCitation[];
  status: 'sources_found' | 'not_found' | 'incomplete';
  warning: string;
};

type PassageEntry = {
  passage: PagePassage;
  tokens: ReadonlySet<string>;
  length: number;
  order: number;
};

export type FullTextIndex = {
  source: BrowserSourceIndex;
  entries: readonly PassageEntry[];
  documentFrequency: ReadonlyMap<string, number>;
  averageLength: number;
};

const COMMON_QUERY = new Set([
  'date', 'amount', 'fee', 'deadline', 'eligibility', 'time', 'instruction',
  'change', 'revised', 'original', 'find', 'where', 'which',
]);

type FeeScope = 'application' | 'exam' | 'admission' | 'late' | 'late application';

// Match a contiguous fee label, not a pair of words found independently.
// Longest alternatives keep a late application fee separate from the base fee.
const FEE_LABEL = /\b(late (?:application|registration)|application|registration|exam(?:ination)?|admission|late) (?:processing )?(?:fees?|charges?)\b/gu;

function feeScopeOf(label: string): FeeScope | null {
  const scope = normalizeText(label);
  if (scope === 'registration') return 'application';
  if (scope === 'examination') return 'exam';
  if (scope === 'late registration') return 'late application';
  if (scope === 'application' || scope === 'exam' || scope === 'admission' ||
      scope === 'late' || scope === 'late application') return scope;
  return null;
}

function feeScopes(text: string): Set<FeeScope> {
  const scopes = new Set<FeeScope>();
  for (const match of text.matchAll(FEE_LABEL)) {
    const scope = feeScopeOf(match[1]);
    if (scope) scopes.add(scope);
  }
  return scopes;
}

// Keep raw spans for evidence bounds and currency marks. Named scope alone
// isn't proof that an amount was disclosed or that it belongs to a cohort.
const FEE_SOURCE_LABEL = /\b(late[ -]+(?:application|registration)|application|registration|exam(?:ination)?|admission|late)[ -]+(?:processing[ -]+)?(?:fees?|charges?)\b/giu;
const FEE_NOT_STATED_BEFORE = /\b(?:(?:do|does|did) not|(?:don|doesn|didn) t) (?:state|list|specify|provide|publish|quote|mention|include|show|disclose)(?: (?:a|an|the|any|current|applicable|specific|separate|amount|of|for)){0,5}$/u;
const FEE_NEGATED_DISCLOSURE = /\bno(?: (?:specific|applicable|current|separate)){0,2}$/u;
const FEE_DISCLOSURE_VERB = /^(?:(?:amount|details) )?(?:(?:is|was|are|were|has been|have been) )?(?:stated|listed|specified|provided|published|quoted|mentioned|included|disclosed|known|available|set)\b/u;
const FEE_NOT_STATED_AFTER = /^(?:(?:amount|details) )?(?:(?:is|was|are|were|has|have|had) )?(?:not (?:yet )?(?:been )?(?:stated|listed|specified|provided|published|quoted|mentioned|included|disclosed|known|available|set)|unknown|unavailable|to be announced|tbd)\b/u;

type FeeCurrency = 'INR' | 'USD' | 'CAD' | 'AUD' | 'GBP' | 'EUR';
const FEE_CURRENCY_NAMES: ReadonlyArray<readonly [FeeCurrency, RegExp]> = [
  ['INR', /\b(?:inr|indian rupees?)\b/u],
  ['USD', /\b(?:usd|u s dollars?|us dollars?|american dollars?)\b/u],
  ['CAD', /\b(?:cad|canadian dollars?)\b/u],
  ['AUD', /\b(?:aud|australian dollars?)\b/u],
  ['GBP', /\b(?:gbp|british pounds?|pounds? sterling)\b/u],
  ['EUR', /\b(?:eur|euros?)\b/u],
];
const CODE_CURRENCY_MARK: Readonly<Record<FeeCurrency, string>> = {
  INR: '\u20b9', USD: '$', CAD: '$', AUD: '$', GBP: '\u00a3', EUR: '\u20ac',
};
const CURRENCY_QUALIFIER_TERMS = new Set(canonicalTokens(splitTokens(
  'inr indian rupees usd us dollars american cad canadian aud australian gbp british pounds sterling eur euros',
)));

function requestedFeeCurrency(intent: QueryIntent): FeeCurrency | null {
  const currencies = new Set(FEE_CURRENCY_NAMES.filter(([, name]) => name.test(intent.normalized))
    .map(([currency]) => currency));
  if (intent.raw.includes('\u20ac')) currencies.add('EUR');
  if (intent.raw.includes('\u20b9')) currencies.add('INR');
  return currencies.size === 1 ? (currencies.values().next().value ?? null) : null;
}

type ApplicantGroup = 'domestic' | 'overseas';
const APPLICANT_GROUP = /\b(domestic|overseas|international) (?:applicants?|candidates?|students?|participants?)\b/gu;
const LEADING_GROUP = /^(?:(?:for|payable by) )?(domestic|overseas|international) (?:applicants?|candidates?|students?|participants?)$/u;
const FEE_GROUP_PREFIX = /^(?:(?:for|payable by)\s+)(domestic|overseas|international)\s+(?:applicants?|candidates?|students?|participants?)\b/iu;
const FEE_GROUP_SUFFIX = /^(?:(?:is|was)\s+)?(?:(?:(?:INR|USD|CAD|AUD|GBP|EUR|Rs\.?|US\$|CA\$|AU\$|[$\u00a3\u20ac\u20b9])\s*)?\d[\d.,]*(?:\s*(?:INR|USD|CAD|AUD|GBP|EUR))?|waived|not required)\s+for\s+(domestic|overseas|international)\s+(?:applicants?|candidates?|students?|participants?)\b[.!]?$/iu;
const GROUP_QUALIFIER_TERMS = new Set(canonicalTokens(splitTokens(
  'domestic overseas international applicants candidates students participants',
)));

function groupOf(text: string): ApplicantGroup {
  return text.toLowerCase() === 'domestic' ? 'domestic' : 'overseas';
}

function requestedApplicantGroup(text: string): ApplicantGroup | null {
  const groups = new Set(Array.from(text.matchAll(APPLICANT_GROUP), match => groupOf(match[1])));
  return groups.size === 1 ? (groups.values().next().value ?? null) : null;
}

function printedFeeCurrency(raw: string): FeeCurrency | null {
  const tail = raw.normalize('NFKC').replace(/^[\s:=,]+/u, '')
    .replace(/^(?:(?:is|was|will be)\s+)?(?:set at|payable at)\s+|^(?:is|was|will be|of)\s+/iu, '');
  const codeFirst = /^(INR|USD|CAD|AUD|GBP|EUR)\b\s*([$\u00a3\u20ac\u20b9])?\s*(?=\d)/iu.exec(tail);
  if (codeFirst) {
    const code = codeFirst[1].toUpperCase() as FeeCurrency;
    return !codeFirst[2] || codeFirst[2] === CODE_CURRENCY_MARK[code] ? code : null;
  }
  const explicitDollar = /^(US|CA|AU)\$\s*(?=\d)/iu.exec(tail);
  if (explicitDollar) return (explicitDollar[1].toUpperCase() + 'D') as FeeCurrency;
  const codeLast = /^\d[\d.,]*\s*(INR|USD|CAD|AUD|GBP|EUR)\b/iu.exec(tail);
  if (codeLast) return codeLast[1].toUpperCase() as FeeCurrency;
  if (/^\u20ac\s*\d|^\d[\d.,]*\s*\u20ac/u.test(tail)) return 'EUR';
  if (/^\u20b9\s*\d|^\d[\d.,]*\s*\u20b9/u.test(tail)) return 'INR';
  // A bare dollar or pound mark doesn't establish an ISO currency.
  return null;
}

type FeeFilter = { scope: FeeScope; currency: FeeCurrency | null; group: ApplicantGroup | null };

function supportsFeeComparison(text: string, filter: FeeFilter): boolean {
  // A later sentence, a semicolon, or the next explicit fee label can't
  // lend this fee its amount or cohort. Preserve the whole original quote
  // for display; these spans are only used to decide whether it is relevant.
  return text.split(/[;\r\n]+|(?<=[.!?])\s+(?=[A-Z])|\s+(?:but|however)\s+/iu).some(clause => {
    const labels = Array.from(clause.matchAll(FEE_SOURCE_LABEL));
    return labels.some((label, i) => {
      if (feeScopeOf(label[1]) !== filter.scope) return false;
      const before = normalizeText(clause.slice(i ? labels[i - 1].index + labels[i - 1][0].length : 0, label.index));
      if (FEE_NOT_STATED_BEFORE.test(before)) return false;
      let tail = clause.slice(label.index + label[0].length, labels[i + 1]?.index).replace(/^[\s:=,]+/u, '');
      const leading = i === 0 ? LEADING_GROUP.exec(before) : null;
      const afterLabel = FEE_GROUP_PREFIX.exec(tail);
      const trailing = FEE_GROUP_SUFFIX.exec(tail.trim());
      if (afterLabel) tail = tail.slice(afterLabel[0].length).replace(/^[\s:=,]+/u, '');
      // Non-disclosure is not zero or a waiver. "No fee is required" and
      // explicit waiver text stay printable when no currency is requested.
      const feeText = normalizeText(tail);
      if (FEE_NOT_STATED_AFTER.test(feeText) ||
          (FEE_NEGATED_DISCLOSURE.test(before) && FEE_DISCLOSURE_VERB.test(feeText))) return false;
      if (filter.group) {
        const stated = new Set([leading, afterLabel, trailing].flatMap(match => match ? [groupOf(match[1])] : []));
        if (stated.size !== 1 || !stated.has(filter.group)) return false;
      }
      return !filter.currency || printedFeeCurrency(tail) === filter.currency;
    });
  });
}

const APPLICATION_DEADLINE_TOPIC = /^(?:last (?:day|date) to (?:apply|register|submit applications?)|closing (?:date|day) for (?:applications?|registration)|(?:application|registration) (?:submission )?(?:deadline|cutoff|cut off|closing date))$/u;
const APPLICATION_DEADLINE_QUESTION = /^when (?:do|does|did) (?:the )?(?:applications?|registration) (?:close|end)$/u;
const APPLICATION_DEADLINE_PHRASE = /\b(?:(?:applications?|registration) (?:submissions? )?(?:(?:will )?(?:close[sd]?|end[sd]?)|(?:deadline|cutoff|cut off|closing date))|(?:deadline|last (?:day|date)) to (?:apply|register|submit applications?)|closing (?:date|day) for (?:applications?|registration))\b/gu;
const DEADLINE_MONTH = '(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)';
const DEADLINE_DAY = '(?:0?[1-9]|[12][0-9]|3[01])(?:st|nd|rd|th)?';
const DEADLINE_YEAR_SEPARATOR = String.raw`(?:[^\S\r\n]*,[^\S\r\n]*|[^\S\r\n]+)`;
const PRINTED_DEADLINE_DATE = new RegExp(
  String.raw`\b(?:20\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])|(?:${DEADLINE_DAY}[^\S\r\n]+${DEADLINE_MONTH}|${DEADLINE_MONTH}\.?[^\S\r\n]+${DEADLINE_DAY})(?:${DEADLINE_YEAR_SEPARATOR}\d{4})?(?!${DEADLINE_YEAR_SEPARATOR}\d{4}\b))\b`,
  'giu',
);
const DEADLINE_MONTH_INDEX = ['jan', 'feb', 'mar', 'apr', 'may', 'jun',
  'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];

function isPossiblePrintedDate(text: string): boolean {
  const iso = /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/u.exec(text);
  let year: number | null = null;
  let month: number;
  let day: number;
  if (iso) {
    year = Number(iso[1]);
    month = Number(iso[2]);
    day = Number(iso[3]);
  } else {
    const parts = normalizeText(text).split(' ');
    if (parts.length !== 2 && parts.length !== 3) return false;
    const dayFirst = /^\d/u.test(parts[0]);
    const printedDay = /^(\d{1,2})(st|nd|rd|th)?$/u.exec(parts[dayFirst ? 0 : 1]);
    if (!printedDay) return false;
    day = Number(printedDay[1]);
    const expectedOrdinal = day >= 11 && day <= 13 ? 'th' :
      ({ 1: 'st', 2: 'nd', 3: 'rd' } as Record<number, string>)[day % 10] ?? 'th';
    if (printedDay[2] && printedDay[2] !== expectedOrdinal) return false;
    month = DEADLINE_MONTH_INDEX.indexOf(parts[dayFirst ? 1 : 0].slice(0, 3)) + 1;
    if (parts.length === 3) year = Number(parts[2]);
  }
  // A missing year is not inferred; February 29 is possible in some years.
  if (month < 1 || month > 12 || day < 1 || year === 0) return false;
  const leap = year === null || (year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0));
  return day <= [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
}

// Recognize a printed clock (and optional zone) only as a bridge to a
// printed date. Neither offsets nor ambiguous abbreviations are converted.
const PRINTED_DEADLINE_CLOCK = /\bat[^\S\r\n]+(?:(?:0?[1-9]|1[0-2])(?::[0-5]\d)?[^\S\r\n]*(?:a\.?m\.?|p\.?m\.?)|(?:[01]?\d|2[0-3]):[0-5]\d)(?:[^\S\r\n]+(?:(?:UTC|GMT)(?:[^\S\r\n]*[+-](?:(?:0?\d|1[0-3])(?::?[0-5]\d)?|14(?::?00)?))?|IST|BST|CET|CEST|EST|EDT|CST|CDT|MST|MDT|PST|PDT|AEST|AEDT|NZST|NZDT|JST|KST|local time))?(?=$|[\s,;]|[.!?](?!\p{N}))/giu;
const DEADLINE_DATE_BRIDGE = /^(?:(?:is|was|will be|falls|no later than|by|before|on|until|through|changed to|moved to|extended to)(?: |$))?(?:(?:at deadlineclock)(?: |$))?(?:(?:on|by|before)(?: |$))?(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)?$/u;
const DEADLINE_NONDISCLOSURE_BEFORE = /\b(?:(?:do|does|did) not|(?:don|doesn|didn) t) (?:state|list|provide|specify|publish|announce)(?: (?:a|an|the|any|current|applicable|specific)){0,3}$/u;
const DEADLINE_NONDISCLOSURE_AFTER = /^(?:(?:is|was|has been) )?(?:not (?:stated|listed|provided|specified|published|announced)|unknown|to be announced|tbd)\b/u;

function applicationDeadlineQuestion(intent: QueryIntent): boolean {
  if (intent.findingId || (intent.requestedRole && intent.comparisonRequested)) return false;
  let topic = intent.normalized.replace(/^(?:(?:compare|find|show)(?: me)?|what (?:is|was)|when (?:is|was)) (?:the )?/u, '');
  if (intent.comparisonRequested) {
    topic = topic.replace(/ (?:in|from) (?:the )?(?:original and revised|revised and original|both) (?:notices|documents|pdfs)$/u, '')
      .replace(/ (deadlines|cutoffs)$/u, value => value.slice(0, -1));
  } else if (intent.requestedRole) {
    topic = topic.replace(/ (?:in|from) (?:the )?(?:original|old|previous|earlier|revised|updated|new|latest) (?:notice|document|pdf)$/u, '');
  }
  // A leading source qualifier is safe to remove because selection still
  // filters that exact role. Do not erase applicant or geographic qualifiers.
  const sourceScoped = intent.requestedRole
    ? topic.replace(/^(?:original|old|previous|earlier|revised|updated|new|latest) /u, '')
    : topic;
  return APPLICATION_DEADLINE_TOPIC.test(sourceScoped) || APPLICATION_DEADLINE_QUESTION.test(intent.normalized) ||
    (sourceScoped !== topic && sourceScoped === 'deadline');
}

function asksWhichDeadlineControls(text: string): boolean {
  return /\b(?:which|what|is|are|do|does|did)\b/u.test(text) &&
    /\b(?:deadline|deadlines|cutoff|cut off|closing (?:date|time)|last (?:day|date) to (?:apply|register))\b/u.test(text) &&
    /\b(?:authoritative|legally binding|(?:currently )?in force|(?:is|are) (?:still )?current|takes precedence|supersed(?:e|es|ed)|controls)\b/u.test(text);
}

const DATE_LEADING_APPLICATION_CLOSE = /^(?:the )?(?:applications?|registration)(?: submissions?)? (?:will )?(?:close[sd]?|end[sd]?)(?: at deadlineclock)?$/u;
const DATE_ALTERNATIVE_TAIL = new RegExp(
  String.raw`^\s*(?:[-‐‑–—/&]|(?:to|through|and(?:/or)?|or)\b)\s*(?:\d{4}-\d{2}-\d{2}|(?:${DEADLINE_MONTH}\.?\s+)?${DEADLINE_DAY})(?![\p{L}\p{N}])`,
  'iu',
);

type PrintedApplicationDate = 'single' | 'alternatives';

function printedApplicationDate(text: string): PrintedApplicationDate | null {
  // Keep raw citation offsets for dates and punctuation. Normalized tokens
  // alone cannot establish that the date precedes its closing clause.
  const marked = text.replace(/\bdeadlineclock\b/giu, 'unrecognizedtime')
    .replace(PRINTED_DEADLINE_CLOCK, 'at deadlineclock');
  let result: PrintedApplicationDate | null = null;
  for (const clause of marked.split(/[;\r\n]+|(?<=[.!?])\s+(?=[A-Z])|\s+(?:but|however)\s+/u)) {
    for (const date of clause.matchAll(PRINTED_DEADLINE_DATE)) {
      if (!isPossiblePrintedDate(date[0])) continue;
      const beforeDate = normalizeText(clause.slice(0, date.index));
      const afterDate = clause.slice(date.index + date[0].length);
      const dateLeading = beforeDate === 'on' && /^\s*,/u.test(afterDate) &&
        !/\?\s*$/u.test(afterDate) &&
        DATE_LEADING_APPLICATION_CLOSE.test(normalizeText(afterDate));
      const dateFollowing = Array.from(beforeDate.matchAll(APPLICATION_DEADLINE_PHRASE)).some(match => {
        const beforeLabel = beforeDate.slice(0, match.index).trimEnd();
        const bridge = beforeDate.slice(match.index + match[0].length).trim();
        return !/\blate$/u.test(beforeLabel) && !DEADLINE_NONDISCLOSURE_BEFORE.test(beforeLabel) &&
          !DEADLINE_NONDISCLOSURE_AFTER.test(bridge) && DEADLINE_DATE_BRIDGE.test(bridge);
      });
      if (!dateLeading && !dateFollowing) continue;
      if (result || DATE_ALTERNATIVE_TAIL.test(afterDate)) return 'alternatives';
      result = 'single';
    }
  }
  return result;
}

function hasPrintedApplicationDeadline(text: string): boolean {
  return printedApplicationDate(text) !== null;
}

const DEADLINE_CONDITION = /^(?:(?:is |remains |will (?:be |remain )?|applies |takes effect |becomes effective )?(?:only if|if|provided that|subject to|pending|unless|provisional|tentative|conditional|not yet (?:approved|effective|final)|withdrawn|suspended)\b)/u;
const ADJACENT_DEADLINE_SUBJECT = /^(?:the )?(?:(original|old|previous|revised|updated|new) )?(?:(application|registration) )?(?:submission )?(?:deadline|cutoff|cut off|closing date)\b/u;

function nearOnSamePage(index: FullTextIndex, entry: PassageEntry, offset: number): PassageEntry | undefined {
  const neighbor = index.entries[entry.order + offset];
  if (!neighbor) return undefined;
  const { role, filename, page, ordinal } = entry.passage;
  const peer = neighbor.passage;
  return role === peer.role && filename === peer.filename && page === peer.page &&
    ordinal + offset === peer.ordinal ? neighbor : undefined;
}

function isAdjacentDeadlineCondition(text: string, role: DocumentRole): boolean {
  const normalized = normalizeText(text);
  const subject = ADJACENT_DEADLINE_SUBJECT.exec(normalized);
  // Require an explicit application/registration subject or an exact role
  // plus an immediate deadline label. Generic approvals do not link evidence.
  if (!subject || (!subject[1] && !subject[2])) return false;
  if (subject[1] && (['original', 'old', 'previous'].includes(subject[1]) ? 'original' : 'revised') !== role) {
    return false;
  }
  return DEADLINE_CONDITION.test(normalized.slice(subject[0].length).trimStart());
}

function hasInlineDeadlineCondition(text: string): boolean {
  return text.split(/[;\r\n]+|[.!?]\s+(?=[A-Z])/u).some(clause => {
    if (!hasPrintedApplicationDeadline(clause)) return false;
    const comma = clause.indexOf(',');
    if (comma >= 0 && /^(?:subject to|pending|only if|if|provided that)\b/u.test(normalizeText(clause.slice(0, comma))) &&
        hasPrintedApplicationDeadline(clause.slice(comma + 1))) return true;
    for (const date of clause.matchAll(PRINTED_DEADLINE_DATE)) {
      if (isPossiblePrintedDate(date[0]) &&
          DEADLINE_CONDITION.test(normalizeText(clause.slice(date.index + date[0].length)))) return true;
    }
    return false;
  });
}

// Do not attach text across physical pages: a neighboring notice could own it.
function mayHaveNextPageDeadlineCondition(index: FullTextIndex, entry: PassageEntry): boolean {
  const next = index.entries[entry.order + 1]?.passage;
  const date = entry.passage;
  return Boolean(next && next.role === date.role && next.filename === date.filename &&
    next.page === date.page + 1 && next.ordinal === date.ordinal + 1 &&
    isAdjacentDeadlineCondition(next.text, date.role));
}

function deadlineCondition(index: FullTextIndex, entry: PassageEntry) {
  const inline = hasInlineDeadlineCondition(entry.passage.text);
  const nearby: string[] = [];
  let ambiguous = false;
  for (const offset of [-1, 1]) {
    const neighbor = nearOnSamePage(index, entry, offset);
    if (!neighbor || !isAdjacentDeadlineCondition(neighbor.passage.text, entry.passage.role)) continue;
    // A qualifier between two dated entries cannot safely be assigned to
    // either. Do not associate an independent dated statement as context.
    if (hasPrintedApplicationDeadline(neighbor.passage.text) ||
        hasPrintedApplicationDeadline(nearOnSamePage(index, neighbor, offset)?.passage.text ?? '')) {
      ambiguous = true;
      continue;
    }
    if (!nearby.includes(neighbor.passage.text)) nearby.push(neighbor.passage.text);
  }
  return { inline, nearby, ambiguous };
}

// A shared trailing word can scope both nouns: "application and exam fees".
// Without this guard, only the final contiguous label is recognized.
const FEE_KIND = '(?:late (?:application|registration)|application|registration|exam(?:ination)?|admission|late)';
const COORDINATED_FEE_LABELS = new RegExp(
  '\\b{KIND}(?: (?:processing )?(?:fees?|charges?))? (?:and|or|versus|vs) {KIND} (?:processing )?(?:fees?|charges?)\\b'
    .replaceAll('{KIND}', FEE_KIND),
  'u',
);

function asksForMultipleFeeScopes(intent: QueryIntent): boolean {
  return intent.comparisonRequested &&
    (feeScopes(intent.normalized).size > 1 || COORDINATED_FEE_LABELS.test(intent.normalized));
}

function comparisonFeeScope(intent: QueryIntent): FeeScope | null {
  if (!intent.comparisonRequested || intent.requestedRole) return null;
  const scopes = feeScopes(intent.normalized);
  return scopes.size === 1 ? (scopes.values().next().value ?? null) : null;
}

export function buildFullTextIndex(source: BrowserSourceIndex): FullTextIndex {
  const entries: PassageEntry[] = [];
  const frequency = new Map<string, number>();
  for (const passage of source.passages) {
    if (!passage.text.trim() || passage.text.length > 1000) continue;
    const tokens = tokensForPassage(passage);
    entries.push({ passage, tokens, length: tokens.size, order: entries.length });
    for (const token of tokens) frequency.set(token, (frequency.get(token) ?? 0) + 1);
  }
  const averageLength = entries.length ? entries.reduce((sum, entry) => sum + entry.length, 0) /
    entries.length : 0;
  return { source, entries, documentFrequency: frequency, averageLength };
}

function tokenWeights(index: FullTextIndex, intent: QueryIntent): Array<[string, number]> {
  const tokens = canonicalTokens(importantTokens(splitTokens(intent.normalized)));
  return tokens.map(token => [
    token, Math.log(1 + (index.entries.length - (index.documentFrequency.get(token) ?? 0) + 0.5) /
      ((index.documentFrequency.get(token) ?? 0) + 0.5)),
  ]);
}

function findBestPassages(index: FullTextIndex, intent: QueryIntent, count: number,
  feeFilter: FeeFilter | null,
  applicationDeadline: boolean): PassageEntry[] {
  const weights = tokenWeights(index, intent);
  const specific = weights.filter(([token]) => !COMMON_QUERY.has(token) &&
    !(feeFilter?.currency && CURRENCY_QUALIFIER_TERMS.has(token)) &&
    !(feeFilter?.group && GROUP_QUALIFIER_TERMS.has(token)));
  const candidates: Array<{ entry: PassageEntry; score: number }> = [];
  for (const entry of index.entries) {
    if (intent.requestedRole && !intent.comparisonRequested &&
        entry.passage.role !== intent.requestedRole) continue;
    if (applicationDeadline && !hasPrintedApplicationDeadline(entry.passage.text)) continue;
    if (feeFilter && (!entry.tokens.has('fee') || !supportsFeeComparison(entry.passage.text, feeFilter))) continue;
    let score = 0;
    let specificMatches = 0;
    for (const [token, weight] of weights) {
      if (!entry.tokens.has(token)) continue;
      score += weight;
      if (specific.some(([candidate]) => candidate === token)) specificMatches += 1;
    }
    if (applicationDeadline) {
      // Equivalent printed expressions need not share any ranking tokens.
      score += 1;
    } else {
      if (!score || (specific.length > 0 && specificMatches === 0)) continue;
      if (specific.length >= 2 && specificMatches < Math.ceil(specific.length / 2)) continue;
    }
    score /= (1 + 0.02 * Math.max(0, entry.length - index.averageLength));
    candidates.push({ entry, score });
  }
  candidates.sort((a, b) => b.score - a.score || a.entry.order - b.entry.order);
  if (!candidates.length) return [];
  const bestScore = candidates[0].score;
  // Structured narrow matches already passed their source guard; an IDF
  // floor can otherwise drop valid short quotes from a two-page source.
  const minScore = applicationDeadline || feeFilter ? 0 : Math.max(0.5, bestScore * (specific.length ? .3 : .15));
  const seen = new Set<string>();
  const needsBoth = intent.comparisonRequested && !intent.requestedRole;
  const roleCounts = { original: 0, revised: 0 };
  const selected: typeof candidates = [];
  for (const item of candidates) {
    if (item.score < minScore) break;
    const passage = item.entry.passage;
    if (needsBoth && roleCounts[passage.role] >= 3) continue;
    const { role, page, text } = passageCitation(passage);
    const key = `${role}:${page}:${text}`;
    if (seen.has(key)) continue;
    seen.add(key);
    selected.push(item);
    roleCounts[role] += 1;
    if (!needsBoth && selected.length >= count) break;
    if (needsBoth && roleCounts.original === 3 && roleCounts.revised === 3) break;
  }
  if (needsBoth && count >= 2 && roleCounts.original && roleCounts.revised) {
    // A tight citation limit must not let one role crowd out the other.
    const required = new Set([
      selected.find(item => item.entry.passage.role === 'original'),
      selected.find(item => item.entry.passage.role === 'revised'),
    ]);
    for (const item of selected) {
      if (required.size >= count) break;
      required.add(item);
    }
    return selected.filter(item => required.has(item)).map(item => item.entry);
  }
  return selected.slice(0, count).map(item => item.entry);
}

function passageCitation(passage: PagePassage): FullTextCitation {
  return {
    role: passage.role, filename: passage.filename,
    page: passage.page, text: quotedExcerpt(passage.text, 400),
    source: 'browser_text_layer',
  };
}

const DISCLAIMER = 'Browser-extracted text is not a certified quotation or interpretation. Text order in multi-column tables may be ambiguous. Check the original PDF page and issuer; scanned images need OCR or visual review.';

export function answerFromFullText(index: FullTextIndex, question: string, count = 6): FullTextAnswer {
  if (question.trim().length < 2 || question.trim().length > 500) {
    return {
      heading: 'Enter a question about source text',
      sentences: ['Use a question between 2 and 500 characters.'],
      citations: [], status: 'not_found', warning: DISCLAIMER,
    };
  }
  const intent = parseIntent(question);
  if (intent.focus === 'authority' || asksWhichDeadlineControls(intent.normalized)) {
    return {
      heading: 'Official publication verification',
      sentences: ['A PDF text layer does not establish authenticity. Check the issuer’s official publication and later amendments.'],
      citations: [], status: 'incomplete', warning: DISCLAIMER,
    };
  }
  if (asksForMultipleFeeScopes(intent)) {
    return {
      heading: 'Choose one fee type',
      sentences: ['This search can compare one specific fee type at a time. Ask separate questions for each fee type.'],
      citations: [], status: 'incomplete', warning: DISCLAIMER,
    };
  }
  const feeScope = comparisonFeeScope(intent);
  const feeFilter: FeeFilter | null = feeScope ? {
    scope: feeScope, currency: requestedFeeCurrency(intent), group: requestedApplicantGroup(intent.normalized),
  } : null;
  const applicationDeadline = applicationDeadlineQuestion(intent);
  const sourceEntries = findBestPassages(index, intent, Math.max(1, Math.min(10, count)),
    feeFilter, applicationDeadline);
  if (!sourceEntries.length) {
    return {
      heading: 'No matching source passage',
      sentences: ['The local PDF text layer did not yield a passage matching this question. This does not prove the statement is absent.'],
      citations: [], status: 'not_found', warning: DISCLAIMER,
    };
  }
  let conditionalDeadline = false;
  let ambiguousCondition = false;
  let nextPageCondition = false;
  let dateAlternatives = false;
  const citations = sourceEntries.map(entry => {
    const citation = passageCitation(entry.passage);
    if (!applicationDeadline) return citation;
    if (printedApplicationDate(entry.passage.text) === 'alternatives') dateAlternatives = true;
    const { inline, nearby, ambiguous } = deadlineCondition(index, entry);
    nextPageCondition ||= mayHaveNextPageDeadlineCondition(index, entry);
    if (ambiguous) ambiguousCondition = true;
    if (inline || nearby.length) conditionalDeadline = true;
    return nearby.length ? { ...citation, conditionContext: nearby } : citation;
  });
  const usedRoles = new Set(citations.map(citation => citation.role));
  const bothNeeded = intent.comparisonRequested && !intent.requestedRole;
  const oneSided = bothNeeded && usedRoles.size < 2;
  const limited = index.source.limited || index.source.documents.some(document =>
    document.pagesWithoutText.length > 0);
  const sentences = [
    `Found ${plural(citations.length, 'matching passage')} in the local PDF text layers. The quotations below are source excerpts, not a generated interpretation or official answer.`,
  ];
  if (oneSided) {
    sentences.push('Matching excerpts are shown from only one document. Do not assume the other document lacks this rule or that the rule changed.');
  }
  if (applicationDeadline) {
    sentences.push('These are printed application dates. The search does not decide which notice is current.');
  }
  if (dateAlternatives) {
    sentences.push('A quoted passage gives a date range or alternatives. Read the dates together; this does not establish a single deadline.');
  }
  if (conditionalDeadline) {
    sentences.push('The PDF text includes a deadline condition or provisional wording. Check the cited page and issuer before treating a printed deadline as effective.');
  }
  if (nextPageCondition) {
    sentences.push('There may be a deadline condition across a PDF page boundary. This search has not linked it to the printed date. Check the PDF before relying on the date.');
  }
  if (ambiguousCondition) {
    sentences.push('Nearby deadline wording could relate to more than one printed date. Check the cited PDF page rather than assigning it to either date here.');
  }
  if (feeScope && !oneSided) {
    sentences.push('Matching fee excerpts do not establish which amount applies. Verify applicant category, dates, and the controlling notice.');
  }
  if (limited) sentences.push('Some source text is unavailable or indexing was limited. This search is not exhaustive.');
  return {
    heading: 'Matching PDF text passages', sentences, citations,
    status: limited || oneSided || dateAlternatives || conditionalDeadline || ambiguousCondition || nextPageCondition
      ? 'incomplete' : 'sources_found', warning: DISCLAIMER,
  };
}

/** Exporting these quotations never includes the full uploaded PDF byte arrays. */
export function exportableFullTextAnswer(answer: FullTextAnswer): Record<string, unknown> {
  return {
    heading: answer.heading, status: answer.status,
    sentences: answer.sentences, citations: answer.citations, warning: answer.warning,
  };
}
