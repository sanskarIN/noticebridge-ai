/**
 * Turn the report's existing human-verification checklist into bounded review
 * prompts. It never authorizes a deadline, eligibility or payment action, and
 * never treats a review-completion checkbox as independently authenticated.
 */
import type { Evidence, Finding, Report } from '../comparison';
import { sourceEvidence } from './index.ts';

export type ReviewPriority = 'first' | 'important' | 'routine';

export type VerificationTask = {
  findingId: string;
  category: Finding['category'];
  status: Finding['status'];
  priority: ReviewPriority;
  task: string;
  sourcePages: readonly { role: Evidence['document_id']; page: number; filename: string }[];
  reasons: readonly string[];
  requiresHumanReview: true;
};

const CATEGORY_ORDER: Record<Finding['category'], number> = {
  deadline: 0, exam_date: 1, correction_window: 2, eligibility: 3, vacancy: 4, fee: 5, time: 6, instruction: 7, general: 8,
};

const MAX_TASKS = 2000;
const MAX_TASK_LENGTH = 450;

function taskReasons(finding: Finding): string[] {
  const reasons: string[] = [];
  if (finding.status === 'contradiction') reasons.push('Potentially conflicting information');
  else if (finding.status === 'possible_change') reasons.push('A proposed pairing needs confirmation');
  else if (finding.status === 'missing_information') reasons.push('No corresponding statement was paired');
  if (finding.match_method === 'semantic_proposal') reasons.push('Local AI proposal has not been verified');
  if (finding.match_method === 'explicit_amendment') reasons.push('Printed amendment wording needs source review');
  if (finding.field_changes.some(value => value.outcome === 'uncertain')) {
    reasons.push('Parsed values have an uncertain interpretation');
  }
  if ([finding.original, finding.revised, ...finding.supporting_evidence].some(
    source => source?.extraction_method === 'ocr',
  )) reasons.push('OCR transcription needs visual confirmation');
  if (!finding.original || !finding.revised) reasons.push('A missing counterpart does not prove a rule changed');
  if (!reasons.length) reasons.push('Verify text and issuer authority before acting');
  return reasons;
}

function priorityFor(finding: Finding): ReviewPriority {
  if (finding.status === 'contradiction' ||
    (['deadline', 'exam_date', 'correction_window'].includes(finding.category) &&
      finding.status !== 'confirmed_change') ||
    finding.field_changes.some(value => value.outcome === 'uncertain')) return 'first';
  if (
    ['deadline', 'exam_date', 'correction_window', 'eligibility', 'vacancy', 'fee'].includes(finding.category) ||
    (finding.category === 'instruction' &&
      finding.field_changes.some(value =>
        value.kind === 'modality' && value.outcome === 'changed')) ||
    finding.match_method === 'semantic_proposal' ||
    finding.status === 'missing_information'
  ) {
    return 'important';
  }
  return 'routine';
}

function score(task: VerificationTask): number {
  const priority = { first: 0, important: 1, routine: 2 }[task.priority];
  return priority * 10 + CATEGORY_ORDER[task.category];
}

/** Finds all existing tasks with real finding references and actual source evidence. */
export function buildVerificationQueue(report: Report, reviewed: ReadonlySet<string> = new Set()): VerificationTask[] {
  const byId = new Map(report.findings.map(finding => [finding.id, finding]));
  const seen = new Set<string>();
  const tasks: VerificationTask[] = [];
  for (const item of report.checklist.slice(0, MAX_TASKS)) {
    if (seen.has(item.finding_id) || reviewed.has(item.finding_id)) continue;
    const finding = byId.get(item.finding_id);
    if (!finding) continue;
    const sources = sourceEvidence(finding, report);
    if (!sources.length) continue;
    seen.add(item.finding_id);
    const sourcePages = sources.map(source => ({
      role: source.document_id, page: source.page, filename: source.filename,
    }));
    const unique = [...new Map(sourcePages.map(source => [`${source.role}:${source.page}`, source])).values()];
    const task = typeof item.description_en === 'string' && item.description_en.trim().length > 0
      ? item.description_en.trim().slice(0, MAX_TASK_LENGTH)
      : `Verify finding ${finding.id} against its printed PDF source`;
    tasks.push({
      findingId: finding.id, category: finding.category, status: finding.status,
      priority: priorityFor(finding), task, sourcePages: unique,
      reasons: taskReasons(finding), requiresHumanReview: true,
    });
  }
  // Sorting does not imply confidence or authority. Preserve report order on ties.
  return tasks.map((task, order) => ({ task, order }))
    .sort((a, b) => score(a.task) - score(b.task) || a.order - b.order)
    .map(item => item.task);
}

export function actionQueueSummary(report: Report, reviewed: ReadonlySet<string> = new Set()) {
  const tasks = buildVerificationQueue(report, reviewed);
  const priority = { first: 0, important: 0, routine: 0 };
  for (const task of tasks) priority[task.priority] += 1;
  return {
    pending: tasks.length,
    recorded: report.checklist.length,
    priority,
    hasUnindexedTasks: report.checklist.length > MAX_TASKS,
    tasks,
  };
}
