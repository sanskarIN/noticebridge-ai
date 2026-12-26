import type { Evidence, Finding, Report } from '../comparison';
import { sourceEvidence } from './index.ts';
import { canonicalTokens, splitTokens } from './language.ts';
import type { QueryIntent } from './types.ts';

const CLOCK = /(?<![\p{L}\p{N}:+./-])(?<hour>\d{1,2})(?::(?<minute>\d{2})\s*(?<suffix>[ap]\.?m\.?)?|\s*(?<bare>[ap]\.?m\.?))(?![\p{L}\p{N}:]|\.\d|\/\d)/giu;
const CLOSING_CUE = /\b(?:(?:closing (?:time|hour)|deadline time|deadline|(?:applications?|registration|submissions?|filing)\s+(?:close[sd]?|ends?))(?:\s+on\s+\d{1,2}\s+[a-z]{3,12}\s+\d{4})?\s*(?::|\bat|\bby)|(?:application|registration)\s+deadline\s*:\s*\d{1,2}\s+[a-z]{3,12}\s+\d{4}\s+(?:at|by))\s*$/iu;

function printedClosingClock(text: string): string | null {
  const clocks = [...text.matchAll(CLOCK)];
  if (clocks.length !== 1) return null;
  const clock = clocks[0];
  const fields = clock.groups;
  const at = clock.index ?? -1;
  if (!fields?.hour || at < 0 || !CLOSING_CUE.test(text.slice(0, at)) ||
      /^\s*(?:to\b|[-–—])\s*\d/u.test(text.slice(at + clock[0].length))) return null;
  let hour = Number(fields.hour);
  const minute = Number(fields.minute ?? '0');
  const ampm = fields.suffix ?? fields.bare;
  if (minute > 59 || (ampm ? hour < 1 || hour > 12 : hour > 23 || fields.hour.length !== 2)) return null;
  if (ampm) hour = hour % 12 + (ampm.toLowerCase().startsWith('p') ? 12 : 0);
  return String(hour).padStart(2, '0') + ':' + String(minute).padStart(2, '0');
}

/** Printed clock, typed field and named topic must agree in the same primary source. */
export function closingClockEvidence(
  finding: Finding, report: Report, query: QueryIntent, specific: readonly string[],
): Evidence[] {
  if (finding.category !== 'deadline' || finding.status !== 'confirmed_change' ||
      finding.match_method !== 'deterministic') return [];
  const evidence = sourceEvidence(finding, report);
  const clockChanges = finding.field_changes.filter(change => change.kind === 'time');
  if (clockChanges.length !== 1) return [];
  const change = clockChanges[0];
  if (change.outcome === 'uncertain') return [];
  const isScoped = query.requestedRole !== null && !query.comparisonRequested;
  const anchors = [finding.original, finding.revised].filter((source): source is Evidence => {
    if (!source || (isScoped && source.document_id !== query.requestedRole) ||
        !evidence.includes(source) || source.extraction_method !== 'native') return false;
    const value = source.document_id === 'original' ? change.original : change.revised;
    const printed = printedClosingClock(source.text);
    if (value.confidence !== 'parsed' || !printed || printed !== value.canonical) return false;
    const terms = new Set(canonicalTokens(splitTokens(source.text)));
    return specific.every(term => terms.has(term));
  });
  if (!anchors.length || (query.comparisonRequested && new Set(anchors.map(a => a.document_id)).size !== 2)) return [];
  const context = finding.supporting_evidence.filter(s => anchors.some(a => a.document_id === s.document_id));
  // Never truncate a qualification or discard recorded same-source context.
  const group = [...new Set([...anchors, ...context])];
  return group.every(s => evidence.includes(s) && s.text.length <= 640) ? group : [];
}
