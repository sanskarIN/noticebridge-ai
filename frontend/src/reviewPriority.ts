import type { Finding } from './comparison';

type ReviewPriority = {
  id: string;
  rank: number;
  title: string;
  detail: string;
};

const UNCERTAIN_SOURCE =
  'Inspect the quoted passages and verify the intended requirement with the issuer.';
const OCR_CAUTION = ' OCR transcription must be checked against the original PDF page.';

function sourceCaution(finding: Finding): string {
  const sources = [finding.original, finding.revised, ...finding.supporting_evidence];
  return sources.some(source => source?.extraction_method === 'ocr') ? OCR_CAUTION : '';
}

function describeFinding(finding: Finding): ReviewPriority | undefined {
  const { id, status, category } = finding;
  const clockPriority = describeClockFinding(finding);
  if (clockPriority) return clockPriority;
  if (status === 'contradiction') {
    return { id, rank: 0, title: 'Conflicting dates', detail: 'Check both dates in the same PDF.' };
  }

  const delta = finding.field_changes.find(change => change.outcome === 'changed');
  if (status === 'confirmed_change' &&
      (category === 'deadline' || category === 'exam_date' || category === 'correction_window') &&
      delta?.kind === 'date' && delta.original.canonical && delta.revised.canonical) {
    const days = (Date.parse(delta.revised.canonical) - Date.parse(delta.original.canonical)) / 86_400_000;
    if (Number.isSafeInteger(days) && days !== 0) {
      const count = Math.abs(days);
      return {
        id, rank: days < 0 ? 1 : 4,
        title: (category === 'exam_date' ? 'Examination date moved ' :
          category === 'correction_window' ? 'Correction-window date moved ' : 'Deadline moved ') +
          count + ' day' + (count === 1 ? '' : 's') + (days < 0 ? ' earlier' : ' later'),
        detail: delta.original.raw + ' → ' + delta.revised.raw,
      };
    }
  }

  if (category === 'deadline' || category === 'exam_date' || category === 'correction_window') {
    const dateLabel = category === 'exam_date' ? 'Examination date' :
      category === 'correction_window' ? 'Correction window' : 'Deadline';
    if (finding.match_method === 'explicit_amendment') {
      return {
        id, rank: 2, title: dateLabel + ' amendment needs verification',
        detail: 'The updated PDF states an amendment; confirm it with the issuer.',
      };
    }
    if (finding.field_changes.some(change => change.outcome === 'uncertain')) {
      return {
        id, rank: 2, title: dateLabel + ' needs verification',
        detail: 'Inspect the quoted dates and confirm the intended date with the issuer.' +
          sourceCaution(finding),
      };
    }
    if (status === 'missing_information') {
      return {
        id, rank: 3, title: 'Unmatched ' + dateLabel.toLowerCase() + ' statement',
        detail: 'A deadline appears in only one PDF. Do not assume it was added or withdrawn.' +
          sourceCaution(finding),
      };
    }
    if (status === 'possible_change') {
      return {
        id, rank: 3, title: 'Possible ' + dateLabel.toLowerCase() + ' wording change',
        detail: 'The source wording may differ without a reliably parsed date. ' +
          UNCERTAIN_SOURCE + sourceCaution(finding),
      };
    }
  }

  if (status === 'confirmed_change' && category === 'fee' && delta?.kind === 'amount') {
    return { id, rank: 5, title: 'Fee changed', detail: delta.original.raw + ' → ' + delta.revised.raw };
  }
  if (category === 'fee' && finding.match_method === 'explicit_amendment') {
    return {
      id, rank: 6, title: 'Fee amendment needs verification',
      detail: 'Check the quoted amounts in both notices.',
    };
  }
  if (category === 'fee' && status === 'missing_information') {
    return {
      id, rank: 6, title: 'Unmatched fee statement',
      detail: 'A fee statement appears in only one PDF. Confirm the applicable fee with the issuer.' +
        sourceCaution(finding),
    };
  }
  if (category === 'fee' && status === 'possible_change') {
    return {
      id, rank: 6, title: 'Possible fee wording change',
      detail: UNCERTAIN_SOURCE + sourceCaution(finding),
    };
  }
  const vacancyValue = finding.field_changes.find(change =>
    change.outcome === 'changed' && change.kind === 'count');
  if (category === 'vacancy' && status === 'confirmed_change' && vacancyValue) {
    return {
      id, rank: 4, title: 'Vacancy count changed',
      detail: vacancyValue.original.raw + ' → ' + vacancyValue.revised.raw +
        '. Verify the applicable post and category in the source notice.',
    };
  }
  if (category === 'vacancy') {
    return {
      id, rank: 6,
      title: status === 'missing_information' ? 'Unmatched vacancy statement' : 'Vacancy count needs review',
      detail: 'Do not infer the applicable post/category from an uncertain count. ' +
        UNCERTAIN_SOURCE + sourceCaution(finding),
    };
  }
  const eligibilityValue = finding.field_changes.find(change =>
    change.outcome === 'changed' &&
    (change.kind === 'percentage' || change.kind === 'age' ||
      change.kind === 'qualification' || change.kind === 'experience'));
  if (category === 'eligibility' && status === 'confirmed_change' && eligibilityValue) {
    const title = eligibilityValue.kind === 'qualification' ? 'Educational qualification changed'
      : eligibilityValue.kind === 'experience' ? 'Experience requirement changed'
        : 'Eligibility threshold changed';
    return {
      id, rank: eligibilityValue.kind === 'qualification' ? 2 : 3, title,
      detail: eligibilityValue.original.raw + ' → ' + eligibilityValue.revised.raw +
        '. Verify the exact criterion and applicability; this does not determine eligibility.',
    };
  }
  if (category === 'eligibility') {
    return {
      id, rank: 7,
      title: status === 'missing_information' ? 'Unmatched eligibility statement' : 'Eligibility needs review',
      detail: 'Do not infer eligibility or an exemption from the wording match. ' +
        UNCERTAIN_SOURCE + sourceCaution(finding),
    };
  }
  const modality = finding.field_changes.find(change =>
    change.kind === 'modality' && change.outcome === 'changed');
  if (category === 'instruction' && status === 'confirmed_change' && modality) {
    return {
      id, rank: 2, title: 'Instruction requirement changed',
      detail: modality.original.raw + ' → ' + modality.revised.raw +
        '. Verify the source wording and applicability before acting.',
    };
  }
  if ((category === 'time' || category === 'instruction') &&
      (status === 'possible_change' || status === 'missing_information')) {
    return {
      id, rank: 8,
      title: category === 'time' ? 'Schedule needs review' : 'Instructions need review',
      detail: UNCERTAIN_SOURCE + sourceCaution(finding),
    };
  }
  return undefined;
}

export function reviewPriorities(
  findings: Finding[], reviewable: ReadonlySet<string>, checked: ReadonlySet<string>,
): ReviewPriority[] {
  return findings.flatMap(finding => {
    if (checked.has(finding.id) || !reviewable.has(finding.id)) return [];
    return describeFinding(finding) ?? [];
  }).sort((first, second) => first.rank - second.rank);
}

function describeClockFinding(finding: Finding): ReviewPriority | undefined {
  const { id, category, field_changes: values } = finding;
  const clock = values.find(change => change.kind === 'time');
  if (!clock || clock.outcome === 'same_value') return undefined;

  if (finding.match_method === 'explicit_amendment') {
    return {
      id, rank: 5, title: 'Scheduled time amendment needs verification',
      detail: `${clock.original.raw} → ${clock.revised.raw}. ` +
        'The updated notice states a time amendment. Verify the date, time zone and applicability with the issuer.' +
        sourceCaution(finding),
    };
  }

  const isDeadline = category === 'deadline';
  const isExamDate = category === 'exam_date';
  const isCorrectionWindow = category === 'correction_window';
  const calendar = values.find(change => change.kind === 'date');
  if (calendar?.outcome === 'changed' && clock.outcome === 'changed') {
    // Crossing a calendar date can move a cutoff by only a few minutes.
    return {
      id, rank: 1,
      title: isExamDate ? 'Examination date and time changed' :
        isCorrectionWindow ? 'Correction-window date and time changed' : 'Deadline date and time changed',
      detail: `${calendar.original.raw} at ${clock.original.raw} → ` +
        `${calendar.revised.raw} at ${clock.revised.raw}`,
    };
  }

  if (clock.outcome === 'changed' && calendar?.outcome !== 'uncertain') {
    return {
      id, rank: isDeadline || isExamDate || isCorrectionWindow ? 1 : 5,
      title: isDeadline ? 'Deadline time changed' :
        isExamDate ? 'Examination time changed' :
          isCorrectionWindow ? 'Correction-window time changed' : 'Scheduled time changed',
      detail: `${clock.original.raw} → ${clock.revised.raw}`,
    };
  }

  const usesOcr = [finding.original, finding.revised].some(source => source?.extraction_method === 'ocr');
  return {
    id, rank: isDeadline || isExamDate || isCorrectionWindow ? 2 : 5,
    title: isDeadline ? 'Deadline needs verification' :
      isExamDate ? 'Examination schedule needs verification' :
        isCorrectionWindow ? 'Correction window needs verification' : 'Scheduled time needs verification',
    detail: usesOcr
      ? 'Check the machine transcription against the source PDF and verify the intended time.'
      : 'Inspect the quoted passages and confirm the intended date and time with the issuer.',
  };
}
