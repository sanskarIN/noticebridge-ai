"""Structured educational-qualification and experience intelligence regressions."""

import pytest

from noticebridge.classification import category_for
from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf
from noticebridge.facts import (
    age_tokens,
    experience_tokens,
    field_changes,
    qualification_tokens,
)
from noticebridge.models import Evidence, ExtractedLine


def _pair(pdf_bytes, original: str, revised: str):
    return (
        extract_pdf(pdf_bytes([[original]]), document_id="original", filename="old.pdf"),
        extract_pdf(pdf_bytes([[revised]]), document_id="revised", filename="new.pdf"),
    )


@pytest.mark.parametrize(
    "text",
    [
        "Required qualification: B.Tech",
        "Qualification: Master's degree",
        "Minimum experience: 2 years",
        "Work experience: 18 months",
        "Professional experience: 3 years",
    ],
)
def test_qualification_and_experience_are_eligibility_intelligence(text):
    assert category_for(text) == "eligibility"


@pytest.mark.parametrize(
    ("text", "canonical"),
    [
        ("Required qualification: B.Tech", "btech"),
        ("Qualification: Bachelor of Technology", "btech"),
        ("Qualification: Master's degree", "master"),
        ("Required degree: M.Sc.", "msc"),
        ("Qualification: Class XII", "senior_secondary"),
        ("Qualification: Matriculation", "secondary"),
        ("Qualification: Ph.D.", "doctorate"),
    ],
)
def test_qualification_tokens_are_bounded_and_canonical(text, canonical):
    (value,) = qualification_tokens(text)
    assert value.canonical == canonical
    assert value.confidence == "parsed"


@pytest.mark.parametrize(
    ("text", "raw", "months"),
    [
        ("Minimum experience: 2 years", "2 years", "24"),
        ("Experience: 18 months", "18 months", "18"),
        ("3 yrs of relevant experience", "3 yrs", "36"),
        ("Required work experience is 6 months", "6 months", "6"),
    ],
)
def test_experience_tokens_require_explicit_context(text, raw, months):
    (value,) = experience_tokens(text)
    assert value.raw == raw
    assert value.canonical == months
    assert value.confidence == "parsed"


@pytest.mark.parametrize("text", ["21 years", "Notice year 2026", "Course duration: 2 years"])
def test_unlabeled_durations_are_not_promoted_to_experience(text):
    assert experience_tokens(text) == []


def test_experience_duration_is_not_misread_as_age():
    assert age_tokens("Minimum experience: 5 years") == []
    (value,) = experience_tokens("Minimum experience: 5 years")
    assert value.canonical == "60"


def test_qualification_change_is_confirmed_only_from_native_unique_context(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Required qualification: B.Tech", "Required qualification: M.Tech")
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    assert finding.category == "eligibility"
    (change,) = finding.field_changes
    assert (change.kind, change.outcome) == ("qualification", "changed")
    assert (change.original.canonical, change.revised.canonical) == ("btech", "mtech")
    (impact,) = report.impact_summaries
    assert impact.kind == "qualification"
    assert impact.direction == "changed"
    assert impact.magnitude is None
    assert impact.unit is None
    assert "equivalency" in impact.summary_en
    assert impact.original_filename == "old.pdf"
    assert impact.revised_filename == "new.pdf"


def test_equivalent_qualification_wording_is_same_structured_value(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Required qualification: B.Tech",
            "Required qualification: Bachelor of Technology",
        )
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    (change,) = finding.field_changes
    assert change.kind == "qualification"
    assert change.outcome == "same_value"
    assert change.original.canonical == change.revised.canonical == "btech"
    assert report.impact_summaries == []


def test_experience_change_is_quantified_in_months_without_eligibility_inference(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Minimum experience: 2 years", "Minimum experience: 3 years")
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    (change,) = finding.field_changes
    assert (change.kind, change.outcome) == ("experience", "changed")
    assert (change.original.canonical, change.revised.canonical) == ("24", "36")
    (impact,) = report.impact_summaries
    assert (impact.kind, impact.direction, impact.magnitude, impact.unit) == (
        "experience",
        "increased",
        "12",
        "months",
    )
    assert "role, field and equivalency" in impact.summary_en
    assert "eligible" not in impact.summary_en.casefold()


def test_year_and_month_experience_can_be_same_syntactic_value(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Work experience: 2 years", "Work experience: 24 months")
    )
    (finding,) = report.findings
    (change,) = finding.field_changes
    assert change.kind == "experience"
    assert change.outcome == "same_value"
    assert report.impact_summaries == []


def test_multiple_qualification_options_never_auto_confirm_one_pair(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Required qualification: B.Tech or B.E.",
            "Required qualification: M.Tech or M.E.",
        )
    )
    assert report.findings
    assert all(finding.status != "confirmed_change" for finding in report.findings)
    assert report.impact_summaries == []


def test_age_and_experience_are_separate_structured_eligibility_fields():
    changes = field_changes(
        "Minimum age: 18 years; minimum experience: 2 years",
        "Minimum age: 21 years; minimum experience: 3 years",
        category="eligibility",
    )
    assert [(change.kind, change.outcome) for change in changes] == [
        ("age", "changed"),
        ("experience", "changed"),
    ]
    assert changes[0].original.canonical == "18"
    assert changes[1].original.canonical == "24"


def test_ocr_qualification_is_never_promoted_to_confirmed_impact(pdf_bytes):
    old, new = _pair(
        pdf_bytes,
        "Required qualification: B.Tech",
        "Required qualification: M.Tech",
    )
    line = old.lines[0]
    old.lines[0] = ExtractedLine(
        text=line.text,
        evidence=Evidence(**{**line.evidence.model_dump(), "extraction_method": "ocr"}),
    )
    report = compare_documents(old, new)
    assert report.findings
    assert all(finding.status != "confirmed_change" for finding in report.findings)
    assert report.impact_summaries == []
