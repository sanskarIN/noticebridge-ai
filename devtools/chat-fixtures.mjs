export function evidence(documentId, text, page = 1, overrides = {}) {
  return {
    document_id: documentId,
    filename: documentId === 'original' ? 'original-notice.pdf' : 'revised-notice.pdf',
    page, text,
    bbox: [24, 28, 412, 49],
    extraction_method: 'native',
    page_width: 612, page_height: 792, page_rotation: 0,
    ...overrides,
  };
}

export function finding({ id, category, status = 'confirmed_change', original, revised,
  matchMethod = 'deterministic', fieldChanges = [], supporting = [] }) {
  return {
    id, category, status,
    summary_en: `Reported ${category} difference`,
    summary_hi: '',
    original: original === null ? null : evidence('original', original ?? 'Original evidence text'),
    revised: revised === null ? null : evidence('revised', revised ?? 'Revised evidence text'),
    supporting_evidence: supporting,
    similarity: 0.95, match_method: matchMethod,
    authority_verified: false, field_changes: fieldChanges,
  };
}

export function valueChange(kind, oldValue, newValue, outcome = 'changed') {
  return {
    kind, outcome,
    original: { kind, raw: oldValue, canonical: oldValue, confidence: 'parsed' },
    revised: { kind, raw: newValue, canonical: newValue, confidence: 'parsed' },
  };
}

export function report(findings = undefined, overrides = {}) {
  const sample = findings ?? [
    finding({
      id: 'f1', category: 'deadline',
      original: 'Registration application deadline: 10 June 2026.',
      revised: 'Registration application deadline: 20 June 2026.',
      fieldChanges: [valueChange('date', '10 June 2026', '20 June 2026')],
    }),
    finding({
      id: 'f2', category: 'fee',
      original: 'Examination fee for general applicants: INR 400.',
      revised: 'Examination fee for general applicants: INR 450.',
      fieldChanges: [valueChange('amount', 'INR 400', 'INR 450')],
    }),
    finding({
      id: 'f3', category: 'eligibility', status: 'possible_change',
      original: 'Candidates in the physics stream must have a degree.',
      revised: 'Candidates in the physics stream should have a degree.',
    }),
    finding({
      id: 'f4', category: 'instruction', status: 'missing_information',
      original: 'Submit the offline verification form at the district office.',
      revised: null,
    }),
    finding({
      id: 'f5', category: 'time', status: 'possible_change', matchMethod: 'semantic_proposal',
      original: 'Morning hall entry begins at 09:00.',
      revised: 'Hall check-in begins at 09:30 in the morning.',
      fieldChanges: [valueChange('time', '09:00', '09:30', 'uncertain')],
    }),
  ];
  return {
    documents: [
      {
        id: 'original', filename: 'original-notice.pdf', page_count: 2, line_count: 20,
        sha256: 'a'.repeat(64), has_extractable_text: true, ocr_page_count: 0,
        ocr_pages: [], ocr_override_pages: [], pages_with_text: 2,
        pages_without_text: [], pages_with_unchecked_images: [],
      },
      {
        id: 'revised', filename: 'revised-notice.pdf', page_count: 2, line_count: 19,
        sha256: 'b'.repeat(64), has_extractable_text: true, ocr_page_count: 0,
        ocr_pages: [], ocr_override_pages: [], pages_with_text: 2,
        pages_without_text: [], pages_with_unchecked_images: [],
      },
    ],
    findings: sample,
    checklist: sample.filter(item => item.status !== 'confirmed_change').map(item => ({
      finding_id: item.id, description_en: 'Verify the source', description_hi: '',
      requires_human_verification: true,
    })),
    warnings: [], verification_policy: 'Official authority not verified',
    text_coverage: 'all_pages_have_text', fuzzy_matching_limited: false,
    semantic_assistance: 'proposals_added', automatic_ocr: false,
    ...overrides,
  };
}
