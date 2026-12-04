/** Compare assessment snapshots only when their frozen evaluation basis matches. */
import {
  type Assessment, type AssessmentComparison, type GateDelta, type GateName,
} from './types.ts';

export function assessComparability(previous: Assessment, current: Assessment): string | null {
  if (previous.plan_sha256 !== current.plan_sha256) {
    return 'The two assessments use different predeclared acceptance plans.';
  }
  if (previous.corpus_sha256 !== current.corpus_sha256) {
    return 'The two assessments use different frozen source corpora.';
  }
  if (previous.candidate_reference !== current.candidate_reference) {
    return 'The two assessments describe different release candidates.';
  }
  if (previous.evaluated_review_batches !== current.evaluated_review_batches ||
      previous.human_review_cases !== current.human_review_cases) {
    return 'The two assessments use different human-review cohort sizes.';
  }
  if (previous.pair_metrics.evaluated !== current.pair_metrics.evaluated ||
      previous.pair_metrics.ambiguous_excluded !== current.pair_metrics.ambiguous_excluded) {
    return 'The scored human-review population changed between assessments.';
  }
  return null;
}

export function compareAssessments(previous: Assessment, current: Assessment): AssessmentComparison {
  const incompatible = assessComparability(previous, current);
  if (incompatible !== null) {
    return {
      comparable: false, reason: incompatible,
      prior: previous.candidate_reference,
      current: current.candidate_reference,
      improved: [], regressed: [], unchanged: [], deltas: [],
    };
  }
  const deltas: GateDelta[] = previous.gates.map((prior, index) => {
    const next = current.gates[index];
    const state = prior.passed === next.passed
      ? prior.passed ? 'unchanged_pass' : 'unchanged_fail'
      : next.passed ? 'improved' : 'regressed';
    return {
      gate: prior.gate, previous: prior.passed, current: next.passed,
      state, prior_observed: prior.observed, current_observed: next.observed,
    };
  });
  const ofState = (state: GateDelta['state']) =>
    deltas.filter(item => item.state === state).map(item => item.gate);
  return {
    comparable: true,
    reason: 'The frozen source, candidate, declared plan and scored review cohort sizes match.',
    prior: previous.candidate_reference,
    current: current.candidate_reference,
    improved: ofState('improved'), regressed: ofState('regressed'),
    unchanged: [...ofState('unchanged_pass'), ...ofState('unchanged_fail')],
    deltas,
  };
}

export type ChangeDetail = {
  kind: 'improved' | 'regressed' | 'changed_value' | 'stable';
  gate: GateName;
  detail: string;
};

export function changedGateDetails(previous: Assessment,
                                   current: Assessment): ChangeDetail[] {
  const compared = compareAssessments(previous, current);
  if (!compared.comparable) return [];
  return compared.deltas.map(item => {
    const kind = item.state === 'improved' ? 'improved' :
      item.state === 'regressed' ? 'regressed' :
        item.prior_observed !== item.current_observed ? 'changed_value' : 'stable';
    return {
      kind, gate: item.gate,
      detail: kind === 'improved' ? 'Recorded engineering gate changed from fail to pass.' :
        kind === 'regressed' ? 'Recorded engineering gate changed from pass to fail.' :
          kind === 'changed_value' ? 'Observed metric changed; the pass/fail state did not.' :
            'No change in the recorded engineering gate state.',
    };
  });
}
