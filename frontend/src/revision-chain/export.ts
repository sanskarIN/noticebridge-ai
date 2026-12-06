/** Explicit exports omit imported source notes and never claim official authority. */
import { aggregate, filterScopes, formatDelta, type Query } from './metrics.ts';
import type { RevisionAudit, RevisionIndex } from './types.ts';

export function exportSummary(data: RevisionAudit, query: Query, index: RevisionIndex | null) {
  const selected = filterScopes(data, query);
  return {
    kind: 'noticebridge-local-revision-explorer-summary', schema_version: 1,
    chain_sha256: data.chain_sha256,
    index_cross_checked: Boolean(index),
    metrics: aggregate(data),
    selected_scopes: selected.map(item => ({
      scope_id: item.scope_id, value_kind: item.value_kind,
      pattern: item.pattern, source_stages: item.source_occurrences.map(value => value.stage),
      finding_ids: item.source_occurrences.map(value => value.finding_id),
      printed_delta: item.net_printed_delta?.kind === 'date'
        ? { calendar_days: item.net_printed_delta.calendar_day_delta }
        : item.net_printed_delta?.kind === 'amount'
          ? { printed_inr: item.net_printed_delta.printed_inr_delta }
          : item.net_printed_delta?.kind === 'percentage'
            ? { percentage_points: item.net_printed_delta.printed_percentage_point_delta }
            : item.net_printed_delta?.kind === 'age'
              ? { age_years: item.net_printed_delta.printed_age_year_delta }
              : item.net_printed_delta?.kind === 'count'
                ? { positions: item.net_printed_delta.printed_position_delta }
                : item.net_printed_delta?.kind === 'experience'
                  ? { experience_months: item.net_printed_delta.printed_experience_month_delta }
                  : item.net_printed_delta?.kind === 'qualification'
                    ? { qualification_equivalence_inferred: false }
                    : item.net_printed_delta?.kind === 'modality'
                      ? { policy_effect_inferred: false }
                      : null,
      review_required: true, authority_verified: false,
      extracted_summary: formatDelta(item),
    })),
    authority_verified: false,
    latest_pdf_is_current: false,
    official_change_established: false,
    release_approved: false,
  };
}
export function exportSummaryJson(data: RevisionAudit, query: Query,
                                  index: RevisionIndex | null): string {
  return JSON.stringify(exportSummary(data, query, index), null, 2) + '\n';
}
export function exportSummaryText(data: RevisionAudit, query: Query,
                                  index: RevisionIndex | null): string {
  const summary = exportSummary(data, query, index);
  const rows = [
    'NOTICEBRIDGE — NON-AUTHORITATIVE SOURCE REVISION REVIEW',
    `Chain fingerprint: ${summary.chain_sha256}`,
    `Ordered comparisons: ${summary.metrics.stages}`,
    `Human-mapped scopes: ${summary.metrics.mappedScopes}`,
    `Unmapped source fields: ${summary.metrics.unmappedFields}`,
    `Chain index cross-checked: ${summary.index_cross_checked ? 'yes' : 'no'}`,
    '', 'Selected source review candidates:',
    ...summary.selected_scopes.map((scope, index) =>
      `${index + 1}. ${scope.scope_id} (${scope.value_kind}) — ${scope.extracted_summary}`),
    '', 'Source hashes do NOT prove issuer authenticity or policy authority.',
    'Every mapped change needs manual inspection of the cited PDF pages.',
    'No verified official deadline, release approval or legally binding change is implied.',
  ];
  return rows.join('\n') + '\n';
}
