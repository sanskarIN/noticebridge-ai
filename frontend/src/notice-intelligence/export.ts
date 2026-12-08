import { filterPriorities, type Filters } from './metrics';
import type { IntelligenceReport } from './types';

export function exportSummary(report: IntelligenceReport, filters: Filters) {
  return {
    kind: 'noticebridge-notice-intelligence-review-summary',
    schema_version: 1,
    source_fingerprints: report.source_fingerprints,
    filters,
    summary: report.summary,
    selected_priorities: filterPriorities(report, filters).map(item => ({
      id: item.id,
      source: item.source,
      level: item.level,
      rank: item.rank,
      title: item.title,
      detail: item.detail,
      source_reference: {
        original_filename: item.original_filename,
        original_page: item.original_page,
        revised_filename: item.revised_filename,
        revised_page: item.revised_page,
      },
      authority_verified: false,
      action_determined: false,
    })),
    authority_verified: false,
    legal_effect_determined: false,
    eligibility_determined: false,
    release_approved: false,
  };
}

export function downloadJson(value: unknown, name: string) {
  const blob = new Blob([`${JSON.stringify(value, null, 2)}\n`], {
    type: 'application/json',
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
