/** Shareable *derived* status digest, never raw private PDF text or review labels. */
import { categories, diagnostics } from './metrics.ts';
import { type Assessment, type AssessmentComparison } from './types.ts';

export function safeReadinessSummary(assessment: Assessment) {
  return {
    kind: 'noticebridge-non-authoritative-readiness-summary' as const,
    schema_version: 1,
    plan_sha256: assessment.plan_sha256,
    corpus_sha256: assessment.corpus_sha256,
    candidate_reference: assessment.candidate_reference,
    evaluated_review_batches: assessment.evaluated_review_batches,
    human_review_cases: assessment.human_review_cases,
    categories: categories(assessment).map(group => ({
      group: group.group, total: group.total, passed: group.passed,
      failed: group.failed, failing_ids: group.failing.map(item => item.gate),
    })),
    pair_counts: {
      evaluated: assessment.pair_metrics.evaluated,
      false_positive: assessment.pair_metrics.false_positive,
      false_negative: assessment.pair_metrics.false_negative,
      ambiguous_excluded: assessment.pair_metrics.ambiguous_excluded,
    },
    failures: [...assessment.failed_gates],
    engineering_gates_passed: assessment.passed_engineering_gates,
    manual_release_approval: false as const,
    release_approved: false as const,
    issuer_authority_verified: false as const,
    independent_human_identity_verified: false as const,
    restrictions: [
      'This is a self-recorded engineering readiness report, not a production release approval.',
      'Publishing authority and reviewer identity were not independently authenticated.',
    ],
  };
}

export function safeComparisonSummary(previous: Assessment, current: Assessment,
                                      comparison: AssessmentComparison) {
  return {
    kind: 'noticebridge-evaluation-delta-summary',
    schema_version: 1,
    previous_plan: previous.plan_sha256,
    current_plan: current.plan_sha256,
    previous_corpus: previous.corpus_sha256,
    current_corpus: current.corpus_sha256,
    comparable: comparison.comparable,
    reason: comparison.reason,
    improved: comparison.improved,
    regressed: comparison.regressed,
    unchanged: comparison.unchanged,
    release_approved: false,
    authority_verified: false,
  };
}

export function exportReadinessJson(assessment: Assessment): string {
  return JSON.stringify(safeReadinessSummary(assessment), null, 2) + '\n';
}

export function exportReadinessText(assessment: Assessment): string {
  const items = safeReadinessSummary(assessment);
  const rows = [
    'NoticeBridge engineering review — UNVERIFIED, NOT RELEASE APPROVAL',
    `Candidate: ${items.candidate_reference}`,
    `Plan SHA-256: ${items.plan_sha256}`,
    `Corpus SHA-256: ${items.corpus_sha256}`,
    `Human cases: ${items.human_review_cases}`,
    `Engineering gates passed: ${items.engineering_gates_passed ? 'yes' : 'no'}`,
    `Failed gates: ${items.failures.length}`,
    '',
    ...items.categories.map(category =>
      `${category.group}: ${category.passed}/${category.total} gates passed`),
    '',
    'This report cannot authenticate issuers, reviewers, or current official notices.',
    'Owner approval is always required for publication and submission.',
  ];
  return rows.join('\n') + '\n';
}

export function readinessWarningCount(assessment: Assessment): number {
  return diagnostics(assessment).filter(entry => entry.severity !== 'informational').length;
}
