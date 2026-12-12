import type { IntelligenceReport, PriorityItem, RiskLevel } from './types';

export type Filters = {
  search: string;
  source: 'all' | 'lifecycle' | 'policy';
  level: 'all' | RiskLevel;
  reviewOnly: boolean;
};

export const DEFAULT_FILTERS: Filters = {
  search: '',
  source: 'all',
  level: 'all',
  reviewOnly: true,
};

export function filterPriorities(
  report: IntelligenceReport,
  filters: Filters,
): PriorityItem[] {
  const query = filters.search.trim().toLocaleLowerCase();
  return report.priorities.filter(item => {
    if (filters.source !== 'all' && item.source !== filters.source) return false;
    if (filters.level !== 'all' && item.level !== filters.level) return false;
    if (filters.reviewOnly && item.action_determined) return false;
    if (!query) return true;
    return `${item.title} ${item.detail}`.toLocaleLowerCase().includes(query);
  });
}

export function levelCounts(items: readonly PriorityItem[]): Record<RiskLevel, number> {
  const result: Record<RiskLevel, number> = {
    critical: 0,
    high: 0,
    medium: 0,
    low: 0,
    review: 0,
  };
  for (const item of items) result[item.level]++;
  return result;
}

export function sourceLabel(item: PriorityItem): string {
  const left = item.original_filename && item.original_page
    ? `${item.original_filename} p.${item.original_page}`
    : 'not present';
  const right = item.revised_filename && item.revised_page
    ? `${item.revised_filename} p.${item.revised_page}`
    : 'not present';
  return `${left} → ${right}`;
}
