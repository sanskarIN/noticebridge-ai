/** Cohort-bound view models; never transform an engineering pass into release permission. */
import {
  GATE_GROUPS, type Assessment, type CategoryStatus, type Gate,
  type GateGroup, type GateName, type PairMetrics,
} from './types.ts';

export const GROUP_LABELS: Record<GateGroup, string> = {
  corpus: 'Source corpus',
  human: 'Independent review',
  answer: 'Evidence Q&A and search',
  operations: 'Operations and release checks',
};

export function categories(assessment: Assessment): CategoryStatus[] {
  const byName = new Map(assessment.gates.map(gate => [gate.gate, gate]));
  return (Object.keys(GATE_GROUPS) as GateGroup[]).map(group => {
    const entries = GATE_GROUPS[group].map(name => byName.get(name)!);
    const passed = entries.filter(gate => gate.passed).length;
    return { group, total: entries.length, passed,
      failed: entries.length - passed, failing: entries.filter(gate => !gate.passed) };
  });
}

export function failedGateSummary(assessment: Assessment) {
  const groups = categories(assessment);
  return {
    failed: assessment.failed_gates.length,
    passed: assessment.gates.length - assessment.failed_gates.length,
    total: assessment.gates.length,
    percentages: groups.map(group => ({
      group: group.group,
      passedPercentage: Math.round(100 * group.passed / group.total),
      failedPercentage: Math.round(100 * group.failed / group.total),
    })),
    engineeringPassOnly: assessment.passed_engineering_gates,
    releaseApproval: false as const,
  };
}

export function visibleValue(value: number | boolean | null): string {
  if (value === null) return 'Not measurable';
  if (typeof value === 'boolean') return value ? 'Yes (self-recorded)' : 'No';
  if (!Number.isFinite(value)) return 'Invalid measurement';
  return value.toLocaleString('en-US', {
    maximumFractionDigits: Number.isInteger(value) ? 0 : 6,
  });
}

export function gateSearch(assessment: Assessment, query: string,
                           group: GateGroup | 'all', state: 'all' | 'failed' | 'passed'): Gate[] {
  const text = query.normalize('NFKC').toLowerCase().trim();
  const inGroup = group === 'all' ? undefined : new Set<GateName>(GATE_GROUPS[group]);
  return assessment.gates.filter(entry => {
    if (inGroup && !inGroup.has(entry.gate)) return false;
    if (state === 'failed' && entry.passed) return false;
    if (state === 'passed' && !entry.passed) return false;
    return !text || `${entry.gate} ${entry.explanation}`.toLowerCase().includes(text);
  });
}

export type Diagnostic = {
  severity: 'critical' | 'attention' | 'informational';
  message: string;
  gate?: GateName;
};

export function diagnostics(assessment: Assessment): Diagnostic[] {
  const result: Diagnostic[] = [];
  if (assessment.passed_engineering_gates) {
    result.push({
      severity: 'informational',
      message: 'All configured engineering gates passed. This is not approval to publish.',
    });
  }
  if (!assessment.evaluated_review_batches) {
    result.push({ severity: 'critical',
      message: 'No independent review batch was supplied for this assessment.' });
  }
  const pair = assessment.pair_metrics;
  if (pair.evaluated === 0) {
    result.push({ severity: 'critical',
      message: 'No resolved human-labeled cases are available to score confirmed changes.' });
  }
  if (pair.precision === null) {
    result.push({ severity: 'attention',
      message: 'Confirmed-change precision is undefined because no positive predictions were evaluated.' });
  }
  if (pair.recall === null) {
    result.push({ severity: 'attention',
      message: 'Material-change recall is undefined because no positive human labels were available.' });
  }
  if (pair.ambiguous_excluded > 0) {
    result.push({ severity: 'attention',
      message: `${pair.ambiguous_excluded} unresolved or ambiguous review cases were excluded from accuracy scoring.` });
  }
  if (pair.false_positive > 0) {
    result.push({ severity: 'critical',
      message: `${pair.false_positive} machine-confirmed claims were not supported by resolved human labels.`,
      gate: 'unsupported_confirmed_changes' });
  }
  if (pair.false_negative > 0) {
    result.push({ severity: 'attention',
      message: `${pair.false_negative} resolved human material changes were not machine-confirmed.`,
      gate: 'minimum_material_change_recall' });
  }
  if (assessment.failed_gates.includes('explicit_source_permissions')) {
    result.push({ severity: 'critical',
      message: 'One or more source documents lack an acceptable reuse-permission record.',
      gate: 'explicit_source_permissions' });
  }
  if (assessment.failed_gates.includes('required_ci_jobs')) {
    result.push({ severity: 'attention',
      message: 'At least one required CI job was not recorded as passing; CI results are still self-attested.',
      gate: 'required_ci_jobs' });
  }
  if (assessment.failed_gates.includes('cross_cohort_near_duplicates')) {
    result.push({ severity: 'attention',
      message: 'Possible development/held-out near-duplicates need an independent inspection.',
      gate: 'cross_cohort_near_duplicates' });
  }
  if (assessment.failed_gates.includes('manual_windows_smoke_test')) {
    result.push({ severity: 'attention',
      message: 'Manual Windows upload, PDF viewing and export checks remain outstanding.',
      gate: 'manual_windows_smoke_test' });
  }
  return result;
}

export function confusionDisplay(metrics: PairMetrics) {
  return [
    { key: 'TP', count: metrics.true_positive, title: 'Confirmed + human material change',
      detail: 'Machine-confirmed with resolved positive human label' },
    { key: 'FP', count: metrics.false_positive, title: 'Unsupported confirmed change',
      detail: 'Machine-confirmed but human label is not material change' },
    { key: 'FN', count: metrics.false_negative, title: 'Missed material change',
      detail: 'Human material-change label without machine confirmation' },
    { key: 'TN', count: metrics.true_negative, title: 'Neither marked as changed',
      detail: 'Neither source labeled a confirmed material change' },
  ];
}

export function metricsDescription(metrics: PairMetrics): string[] {
  const output = [
    `Evaluated: ${metrics.evaluated} resolved human-labeled cases.`,
    `Excluded as ambiguous: ${metrics.ambiguous_excluded} cases.`,
    `Machine-confirmed: ${metrics.machine_confirmed_changes} cases.`,
    `Human-labeled material changes: ${metrics.human_material_changes} cases.`,
  ];
  if (metrics.precision === null || metrics.recall === null) {
    output.push('Undefined precision or recall is not proof of perfect model performance.');
  }
  output.push('Human identities and PDF publishers have not been authenticated.');
  return output;
}
