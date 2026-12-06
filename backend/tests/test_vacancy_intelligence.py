"""Evidence-grounded vacancy-count extraction and comparison regressions."""

import pytest

from noticebridge.classification import category_for
from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf
from noticebridge.facts import field_changes, vacancy_tokens
from noticebridge.models import Evidence, ExtractedLine


def _pair(pdf_bytes, original: str, revised: str):
    return (
        extract_pdf(pdf_bytes([[original]]), document_id="original", filename="old.pdf"),
        extract_pdf(pdf_bytes([[revised]]), document_id="revised", filename="new.pdf"),
    )


@pytest.mark.parametrize(
    "text",
    [
        "Vacancies: 120",
        "Total vacancies: 120",
        "Number of posts: 120",
        "Total posts: 120",
        "Posts available: 120",
        "Positions available: 120",
    ],
)
def test_explicit_vacancy_phrases_are_first_class_category(text):
    assert category_for(text) == "vacancy"


@pytest.mark.parametrize(
    ("text", "raw", "canonical"),
    [
        ("Vacancies: 1250", "1250", "1250"),
        ("Vacancies are 1,250", "1,250", "1250"),
        ("Vacancy: 1,25,000", "1,25,000", "125000"),
        ("Number of posts: 350", "350", "350"),
        ("25 positions", "25", "25"),
        ("Vacancies: १२५", "१२५", "125"),
    ],
)
def test_vacancy_tokens_require_labeled_count_context(text, raw, canonical):
    (value,) = vacancy_tokens(text)
    assert value.raw == raw
    assert value.canonical == canonical
    assert value.confidence == "parsed"


@pytest.mark.parametrize(
    "text",
    [
        "Post code 12",
        "Notice number 1250",
        "Application year 2026",
        "Vacancies 12.5",
    ],
)
def test_unlabeled_or_non_integer_numbers_are_not_vacancy_counts(text):
    assert vacancy_tokens(text) == []


def test_malformed_vacancy_grouping_stays_invalid():
    (value,) = vacancy_tokens("Vacancies: 1,2,3")
    assert value.canonical is None
    assert value.confidence == "invalid"


def test_vacancy_change_is_source_linked_and_quantified(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Total vacancies: 120", "Total vacancies: 150")
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    assert finding.category == "vacancy"
    (change,) = finding.field_changes
    assert (change.kind, change.outcome) == ("count", "changed")
    assert (change.original.canonical, change.revised.canonical) == ("120", "150")

    (impact,) = report.impact_summaries
    assert impact.finding_id == finding.id
    assert (impact.kind, impact.direction, impact.magnitude, impact.unit) == (
        "count",
        "increased",
        "30",
        "positions",
    )
    assert impact.summary_en == (
        "Vacancy count increased by 30 positions; "
        "verify the applicable post and category in the source notice."
    )
    assert (impact.original_filename, impact.original_page) == ("old.pdf", 1)
    assert (impact.revised_filename, impact.revised_page) == ("new.pdf", 1)
    assert report.checklist[0].finding_id == finding.id
    assert "vacancy" in report.checklist[0].description_en


def test_equivalent_vacancy_grouping_is_same_structured_value(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Vacancies: 1,250", "Vacancies: 1250")
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    (change,) = finding.field_changes
    assert change.kind == "count"
    assert change.outcome == "same_value"
    assert change.original.canonical == change.revised.canonical == "1250"
    assert report.impact_summaries == []


def test_vacancy_count_reduction_is_quantified_without_policy_inference(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Number of posts: 350", "Number of posts: 300")
    )
    (impact,) = report.impact_summaries
    assert (impact.direction, impact.magnitude, impact.unit) == (
        "decreased",
        "50",
        "positions",
    )
    assert "easier" not in impact.summary_en.casefold()
    assert "harder" not in impact.summary_en.casefold()


def test_extra_subgroup_numbers_prevent_automatic_vacancy_confirmation(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Total vacancies: 200 (UR 100, SC 60, ST 40)",
            "Total vacancies: 220 (UR 110, SC 65, ST 45)",
        )
    )
    paired = [finding for finding in report.findings if finding.original and finding.revised]
    assert paired
    assert all(finding.status == "possible_change" for finding in paired)
    assert report.impact_summaries == []


def test_multiple_labeled_counts_are_not_arbitrarily_aligned():
    assert (
        field_changes(
            "Vacancies: 100; positions available: 20",
            "Vacancies: 120; positions available: 25",
            category="vacancy",
        )
        == []
    )


def test_fuzzy_vacancy_pair_never_becomes_confirmed_count_change(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Vacancies for clerks: 10",
            "Vacancies for junior clerks: 12",
        )
    )
    assert report.findings
    assert all(finding.status != "confirmed_change" for finding in report.findings)
    assert report.impact_summaries == []


def test_ocr_vacancy_count_is_never_promoted_to_confirmed_impact(pdf_bytes):
    old, new = _pair(pdf_bytes, "Vacancies: 10", "Vacancies: 12")
    line = old.lines[0]
    old.lines[0] = ExtractedLine(
        text=line.text,
        evidence=Evidence(**{**line.evidence.model_dump(), "extraction_method": "ocr"}),
    )
    report = compare_documents(old, new)
    assert report.findings[0].status == "possible_change"
    assert report.impact_summaries == []
