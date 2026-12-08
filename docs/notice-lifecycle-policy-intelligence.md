# Notice lifecycle and policy intelligence

This development slice adds a separate evidence-first intelligence layer for official-notice lifecycle events and policy rules. It is intentionally independent from the established comparison engine so new event families can be evaluated without silently changing existing matching semantics.

## Scope

Lifecycle extraction covers printed statements for application opening/closing, correction opening/closing, fee-payment closing, admit-card release, examination, answer-key release and objection closing, interview, document verification, medical examination, result, counselling, joining, and training start.

Policy extraction covers age relaxation, fee exemption, reservation, attempt limits, domicile, nationality, disability wording, certificate requirements, and category requirements.

The subsystem does not establish issuer authority, legal effect, applicant eligibility, entitlement, reservation validity, category membership, or whether a printed event will actually occur.

## Fail-closed behavior

- OCR-derived lifecycle/policy values remain review-only.
- Ambiguous numeric dates remain ambiguous.
- Multiple competing dates or policy values are not arbitrarily collapsed.
- Missing category scope keeps age-relaxation, fee-exemption and reservation records review-only.
- Added or removed statements are described as appearing in only one notice; they are not called official additions, withdrawals or cancellations.
- Text-policy wording changes are not promoted to semantic equivalence or material legal change.
- Every structured record retains the original page-linked evidence object.

## Local CLI

After integration, run:

```powershell
python -m noticebridge.notice_intelligence_cli old.pdf new.pdf --output intelligence.json
```

The full JSON report contains source quotations and should be treated as private evidence. The terminal receives only a quote-free count/fingerprint summary.

Optional OCR follows the same bounded page-selection semantics as the existing extractor:

```powershell
python -m noticebridge.notice_intelligence_cli old.pdf new.pdf `
  --output intelligence.json `
  --automatic-ocr `
  --original-ocr-pages "1,3" `
  --revised-ocr-pages "2"
```

## Private browser workbench

The new `notice-intelligence.html` page imports a saved JSON report locally. It does not upload the imported report to the comparison API. The workbench provides source/risk/search filters and exports a reduced review summary that keeps all authority, legal-effect, eligibility and release flags false.

## Synthetic benchmark

`backend/benchmarks/notice_intelligence_cases.json` contains hundreds of controlled lifecycle and policy strings. This corpus is only regression evidence. It is not a substitute for a permission-safe real-notice corpus, independent human review, held-out evaluation, or issuer-authenticated source validation.

The benchmark intentionally includes:

- earlier and later lifecycle dates;
- same-date time changes;
- ambiguous numeric dates;
- deferred/to-be-announced lifecycle wording;
- age-relaxation changes across explicit categories;
- fee-exemption wording;
- reservation percentage changes;
- attempt-limit changes;
- domicile/nationality/certificate/disability/category wording.

## Integration gates

Before committing the contribution locally, run at minimum:

```powershell
python -m pytest -q backend/tests/test_notice_lifecycle.py
python -m pytest -q backend/tests/test_policy_rules.py
python -m pytest -q backend/tests/test_notice_intelligence.py
python -m pytest -q backend/tests/test_notice_intelligence_benchmark.py
python -m ruff check backend/noticebridge/notice_lifecycle.py backend/noticebridge/policy_rules.py backend/noticebridge/notice_intelligence.py backend/noticebridge/notice_intelligence_cli.py backend/noticebridge/notice_intelligence_evaluation.py backend/tests/test_notice_lifecycle.py backend/tests/test_policy_rules.py backend/tests/test_notice_intelligence.py backend/tests/test_notice_intelligence_benchmark.py
cd frontend
npm run build
npx playwright test e2e/notice-intelligence.spec.ts
```

Then run the repository's complete CI-equivalent backend/frontend/E2E commands before treating the branch as merge-ready.
