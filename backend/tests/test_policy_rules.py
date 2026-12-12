"""Policy intelligence regressions for bounded official-notice wording."""

import pytest

from noticebridge.extract import extract_pdf
from noticebridge.policy_rules import (
    build_policy_report,
    extract_policy_rules,
    policy_counts,
    policy_scopes,
)


def _document(pdf_bytes, role: str, *lines: str):
    return extract_pdf(
        pdf_bytes([list(lines)]),
        document_id=role,
        filename=f"{role}.pdf",
    )


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Age relaxation for SC: 5 years", "age_relaxation"),
        ("Fee exemption for PwBD candidates", "fee_exemption"),
        ("Reservation for EWS: 10%", "reservation"),
        ("Maximum number of attempts: 6", "attempt_limit"),
        ("Domicile: resident of Uttar Pradesh", "domicile"),
        ("Nationality: citizen of India", "nationality"),
        ("PwBD candidates require a disability certificate", "disability"),
        ("OBC candidates must provide a non-creamy layer certificate", "certificate_requirement"),
        ("Eligible categories: SC and ST", "category_requirement"),
    ],
)
def test_policy_families_are_source_linked(pdf_bytes, text, kind):
    rules = extract_policy_rules(_document(pdf_bytes, "original", text))
    assert len(rules) == 1
    rule = rules[0]
    assert rule.kind == kind
    assert rule.evidence.page == 1
    assert rule.authority_verified is False
    assert rule.eligibility_determined is False


@pytest.mark.parametrize(
    ("text", "scope"),
    [
        ("Reservation for SC", ["sc"]),
        ("Reservation for ST", ["st"]),
        ("Reservation for OBC", ["obc"]),
        ("Reservation for OBC-NCL", ["obc_ncl"]),
        ("Reservation for EWS", ["ews"]),
        ("Reservation for PwBD", ["pwbd"]),
        ("Reservation for SC, ST and OBC", ["sc", "st", "obc"]),
        ("Fee exemption for women and PwBD candidates", ["women", "pwbd"]),
    ],
)
def test_category_scopes_are_explicit_only(text, scope):
    assert policy_scopes(text) == scope


def test_age_relaxation_numeric_change(pdf_bytes):
    first = _document(pdf_bytes, "original", "Age relaxation for SC: 5 years")
    second = _document(pdf_bytes, "revised", "Age relaxation for SC: 3 years")
    change = build_policy_report(first, second).changes[0]
    assert change.kind == "age_relaxation"
    assert change.change == "value_changed"
    assert change.numeric_delta == "-2"
    assert change.eligibility_determined is False


def test_age_relaxation_scope_change_is_not_called_numeric_only(pdf_bytes):
    first = _document(pdf_bytes, "original", "Age relaxation for SC: 5 years")
    second = _document(pdf_bytes, "revised", "Age relaxation for ST: 5 years")
    report = build_policy_report(first, second)
    assert len(report.changes) == 2
    assert {item.change for item in report.changes} == {"added", "removed"}


def test_reservation_percentage_change_is_syntactic(pdf_bytes):
    first = _document(pdf_bytes, "original", "Reservation for EWS: 10%")
    second = _document(pdf_bytes, "revised", "Reservation for EWS: 12%")
    change = build_policy_report(first, second).changes[0]
    assert change.change == "value_changed"
    assert change.numeric_delta == "2"
    assert "printed structured value" in change.summary


def test_attempt_limit_change_is_quantified(pdf_bytes):
    first = _document(pdf_bytes, "original", "Maximum number of attempts: 6")
    second = _document(pdf_bytes, "revised", "Maximum number of attempts: 4")
    change = build_policy_report(first, second).changes[0]
    assert change.change == "value_changed"
    assert change.numeric_delta == "-2"


def test_text_policy_change_is_wording_change_not_semantic_value_claim(pdf_bytes):
    first = _document(pdf_bytes, "original", "Nationality: citizen of India")
    second = _document(pdf_bytes, "revised", "Nationality: Indian citizen")
    change = build_policy_report(first, second).changes[0]
    assert change.change == "wording_changed"
    assert change.numeric_delta is None


def test_policy_without_explicit_scope_is_review_only(pdf_bytes):
    document = _document(pdf_bytes, "original", "Age relaxation: 5 years")
    rule = extract_policy_rules(document)[0]
    assert rule.status == "review_only"
    assert any("category scope" in reason for reason in rule.review_reasons)


def test_ambiguous_multiple_relaxations_are_not_arbitrarily_collapsed(pdf_bytes):
    document = _document(
        pdf_bytes,
        "original",
        "Age relaxation for SC: 5 years and age relaxation for PwBD: 10 years",
    )
    rule = extract_policy_rules(document)[0]
    assert rule.status == "ambiguous"
    assert rule.value is not None
    assert rule.value.canonical is None


def test_ocr_policy_statement_is_review_only(pdf_bytes):
    from noticebridge.models import Evidence, ExtractedLine

    document = _document(pdf_bytes, "original", "Reservation for EWS: 10%")
    line = document.lines[0]
    document.lines[0] = ExtractedLine(
        text=line.text,
        evidence=Evidence(**{**line.evidence.model_dump(), "extraction_method": "ocr"}),
    )
    rule = extract_policy_rules(document)[0]
    assert rule.status == "review_only"
    assert any("OCR" in reason for reason in rule.review_reasons)


def test_negated_policy_is_not_promoted(pdf_bytes):
    document = _document(pdf_bytes, "original", "No age relaxation for SC candidates")
    rule = extract_policy_rules(document)[0]
    assert rule.status == "negated"


def test_added_fee_exemption_does_not_determine_eligibility(pdf_bytes):
    first = _document(pdf_bytes, "original", "General fee instructions")
    second = _document(pdf_bytes, "revised", "Fee exemption for PwBD candidates")
    change = build_policy_report(first, second).changes[0]
    assert change.change == "added"
    assert change.eligibility_determined is False
    assert "applicability is not inferred" in change.summary


def test_removed_reservation_does_not_infer_withdrawal(pdf_bytes):
    first = _document(pdf_bytes, "original", "Reservation for EWS: 10%")
    second = _document(pdf_bytes, "revised", "General category information")
    change = build_policy_report(first, second).changes[0]
    assert change.change == "removed"
    assert "withdrawal is not inferred" in change.summary


def test_policy_counts_are_deterministic(pdf_bytes):
    document = _document(
        pdf_bytes,
        "original",
        "Reservation for EWS: 10%",
        "Age relaxation for SC: 5 years",
        "Age relaxation for ST: 5 years",
    )
    assert policy_counts(extract_policy_rules(document)) == {
        "age_relaxation": 2,
        "reservation": 1,
    }


@pytest.mark.parametrize(
    "text",
    [
        "The reservation desk is open",
        "Fee payment is Rs 500",
        "Age limit: 30 years",
        "Certificate number 12345",
        "Attempt to upload the file again",
        "Resident doctor interview",
    ],
)
def test_unrelated_policy_words_are_not_promoted(pdf_bytes, text):
    assert extract_policy_rules(_document(pdf_bytes, "original", text)) == []
