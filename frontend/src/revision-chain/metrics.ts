/** Presentation-only projections. No official schedule, verification or countdown. */
import { PATTERNS, PATTERN_LABELS, type Pattern, type RevisionAudit,
  type RevisionIndex, type Scope, type ValueKind } from './types.ts';

export type Query = { search: string; pattern: Pattern | 'all'; kind: ValueKind | 'all';
  onlyUncertain: boolean };
export const EMPTY_QUERY: Query = { search: '', pattern: 'all', kind: 'all', onlyUncertain: false };
export function filterScopes(data: RevisionAudit, query: Query): Scope[] {
  const term = query.search.normalize('NFKC').toLocaleLowerCase('en').trim();
  return data.scopes.filter(scope =>
    (query.pattern === 'all' || scope.pattern === query.pattern) &&
    (query.kind === 'all' || scope.value_kind === query.kind) &&
    (!query.onlyUncertain || scope.uncertainty_reasons.length > 0 ||
      scope.pattern === 'unresolved') &&
    (!term || scope.scope_id.toLocaleLowerCase('en').includes(term) ||
      scope.source_occurrences.some(item => item.finding_id.toLowerCase().includes(term)) ||
      PATTERN_LABELS[scope.pattern].toLowerCase().includes(term)));
}
export type Insight = { key: string; text: string; severity: 'note' | 'review' };
export function insights(data: RevisionAudit, index: RevisionIndex | null): Insight[] {
  const results: Insight[] = [{
    key: 'authority', severity: 'review',
    text: 'All sources require issuer verification. A matching SHA-256 only identifies identical local bytes.',
  }];
  if (data.unmapped_source_fields > 0) results.push({
    key: 'unmapped', severity: 'review',
    text: `${data.unmapped_source_fields} extracted value fields were not assigned a cross-version scope.`,
  });
  if (data.pattern_counts.printed_value_reversion_candidate > 0) results.push({
    key: 'reversals', severity: 'review',
    text: `${data.pattern_counts.printed_value_reversion_candidate} scopes may return to an earlier printed value. This is not proof of policy reversal.`,
  });
  if (data.pattern_counts.oscillating_printed_value_candidate > 0) results.push({
    key: 'oscillating', severity: 'review',
    text: `${data.pattern_counts.oscillating_printed_value_candidate} scopes repeat a previously printed value.`,
  });
  const conflicts = data.scopes.filter(scope => scope.uncertainty_reasons.length > 0);
  if (conflicts.length) results.push({
    key: 'conflicts', severity: 'review',
    text: `${conflicts.length} mapped scopes have unresolved evidence continuity or extraction limitations.`,
  });
  if (data.scope_count === 0) results.push({
    key: 'none', severity: 'note',
    text: 'There are no manually mapped requirements. No cross-version change can be inferred.',
  });
  if (!index) results.push({
    key: 'index', severity: 'note',
    text: 'Import the matching chain index to cross-check mapped PDF fingerprints and page counts.',
  });
  results.push({
    key: 'current', severity: 'note',
    text: 'The final uploaded PDF may not be the newest, complete, or legally controlling issuer notice.',
  });
  return results;
}
export function stageSummary(data: RevisionIndex): { label: string; original: string;
  revised: string; findings: number; fields: number }[] {
  return data.stages.map(stage => ({
    label: `Stage ${stage.index + 1}`,
    original: stage.original_sha256,
    revised: stage.revised_sha256,
    findings: stage.finding_count,
    fields: stage.timeline_event_count,
  }));
}
export function aggregate(data: RevisionAudit) {
  const kinds: Record<ValueKind, number> = {
    date: 0, time: 0, amount: 0, percentage: 0, age: 0, count: 0,
    qualification: 0, experience: 0, modality: 0,
  };
  const patterns = {} as Record<Pattern, number>;
  for (const scope of data.scopes) kinds[scope.value_kind]++;
  for (const key of PATTERNS) patterns[key] = data.pattern_counts[key];
  return { stages: data.stage_count, mappedScopes: data.scope_count,
    mappedFields: data.mapped_source_fields, unmappedFields: data.unmapped_source_fields,
    kinds, patterns,
    unresolvedScopes: data.scopes.filter(s => s.pattern === 'unresolved').length,
    humanReviewRequired: true, authorityVerified: false, releaseApproved: false };
}
export function formatDelta(scope: Scope): string {
  if (!scope.net_printed_delta) return 'Cannot compute a supported net value; inspect the PDF';
  const net = scope.net_printed_delta;
  if (net.kind === 'date') return `${net.calendar_day_delta} calendar day(s) between printed dates`;
  if (net.kind === 'amount') return `INR ${net.printed_inr_delta} between printed amounts`;
  if (net.kind === 'percentage') return `${net.printed_percentage_point_delta} percentage point(s) between printed values`;
  if (net.kind === 'age') return `${net.printed_age_year_delta} year(s) between printed age values`;
  if (net.kind === 'count') return `${net.printed_position_delta} position(s) between printed vacancy counts`;
  if (net.kind === 'experience') return `${net.printed_experience_month_delta} month(s) between printed experience requirements`;
  if (net.kind === 'qualification') return `Printed qualification changed from ${net.first_printed} to ${net.last_printed}; equivalence unverified`;
  if (net.kind === 'modality') return `Printed instruction modality changed from ${net.first_printed} to ${net.last_printed}; policy effect unverified`;
  return `Printed clock changed from ${net.first_printed} to ${net.last_printed}; time zone unverified`;
}
export function safeNarrative(data: RevisionAudit, scope: Scope): string[] {
  const from = scope.source_occurrences[0].stage + 1;
  const to = scope.source_occurrences[scope.source_occurrences.length - 1].stage + 1;
  return [
    `Human-mapped scope ${scope.scope_id} appears in comparison stages ${from}–${to}.`,
    `${PATTERN_LABELS[scope.pattern]}; no issuing authority or policy effect was established.`,
    formatDelta(scope),
    `${data.stage_count} ordered comparisons were supplied, which may omit other revisions.`,
  ];
}
