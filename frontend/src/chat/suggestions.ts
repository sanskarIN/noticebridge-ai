import type { FindingCategory, Report } from '../comparison';

const QUESTION_BY_CATEGORY: Record<FindingCategory, string> = {
  deadline: 'Which deadlines changed?',
  exam_date: 'Which examination dates changed?',
  correction_window: 'Did the correction window change?',
  eligibility: 'What eligibility requirements changed?',
  fee: 'What changed about fees?',
  vacancy: 'Did the vacancy count change?',
  time: 'What time changes were recorded?',
  instruction: 'What instructions changed?',
  general: 'What other differences were recorded?',
};

/** Suggestions are derived from real report categories, not arbitrary prompts. */
export function suggestedQuestions(report: Report, limit = 4): string[] {
  const counts = new Map<FindingCategory, number>();
  for (const finding of report.findings) {
    counts.set(finding.category, (counts.get(finding.category) ?? 0) + 1);
  }
  const categories = [...counts.entries()].sort((a, b) =>
    b[1] - a[1] || a[0].localeCompare(b[0]));
  const suggestions = categories.slice(0, 3).map(([category]) => QUESTION_BY_CATEGORY[category]);
  const incomplete = report.text_coverage !== 'all_pages_have_text' ||
    report.documents.some(document => (document.pages_with_unchecked_images?.length ?? 0) > 0);
  if (report.checklist.length) suggestions.push('What should I do next?');
  if (incomplete) suggestions.push('Which PDF pages need checking?');
  else suggestions.push('Summarize all recorded changes.');
  suggestions.push('Which findings need human review?');
  return [...new Set(suggestions)].slice(0, Math.max(0, Math.min(8, limit)));
}
