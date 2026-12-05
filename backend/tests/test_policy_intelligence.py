"""Evidence-first eligibility and instruction change intelligence."""

import pytest

from noticebridge.classification import category_for
from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf
from noticebridge.facts import age_tokens, field_changes, modality_tokens, percentage_tokens


def _pair(pdf_bytes, original: str, revised: str):
    return (
        extract_pdf(pdf_bytes([[original]]), document_id="original", filename="old.pdf"),
        extract_pdf(pdf_bytes([[revised]]), document_id="revised", filename="new.pdf"),
    )


@pytest.mark.parametrize(
    "text",
    [
        "Minimum age: 18 years",
        "Maximum age: 30 years",
        "Age limit: 25 years",
        "Minimum percentage: 60%",
        "Minimum marks: 60%",
        "Qualifying marks: 55%",
    ],
)
def test_eligibility_threshold_phrases_are_classified(text):
    assert category_for(text) == "eligibility"


@pytest.mark.parametrize(
    "text",
    [
        "Candidates shall upload the certificate",
        "Photograph is mandatory",
        "Paper copy is optional",
        "Late entry is prohibited",
        "Online correction is permitted",
    ],
)
def test_instruction_modality_phrases_are_classified(text):
    assert category_for(text) == "instruction"


def test_month_name_may_is_not_misclassified_as_instruction():
    assert category_for("The event is on May 13, 2026") == "general"


def test_submit_by_date_is_classified_as_deadline_not_instruction():
    assert category_for("Submit by May 13, 2026") == "deadline"


@pytest.mark.parametrize(
    ("text", "canonical"),
    [
        ("Eligibility: 60%", "60"),
        ("Minimum marks: 72.50 percent", "72.50"),
        ("Minimum percentage: 100 percentage", "100"),
    ],
)
def test_percentage_tokens_are_bounded_and_preserve_source_text(text, canonical):
    (value,) = percentage_tokens(text)
    assert value.canonical == canonical
    assert value.confidence == "parsed"


def test_percentage_above_one_hundred_is_not_verified():
    (value,) = percentage_tokens("Eligibility: 120%")
    assert value.canonical is None
    assert value.confidence == "invalid"


def test_age_token_requires_explicit_age_context():
    assert age_tokens("Eligibility: 5 years of experience") == []
    (value,) = age_tokens("Minimum age: 18 years")
    assert value.raw == "18 years"
    assert value.canonical == "18"


def test_age_range_is_not_collapsed_to_one_endpoint():
    assert age_tokens("Age: 18 to 21 years") == []


@pytest.mark.parametrize(
    ("text", "canonical"),
    [
        ("Candidates must submit the form", "required"),
        ("Candidates shall submit the form", "required"),
        ("Submission is mandatory", "required"),
        ("Submission is compulsory", "required"),
        ("Submission is not mandatory", "optional"),
        ("Submission is not compulsory", "optional"),
        ("Submission is not optional", "required"),
        ("Candidates may submit the form", "permitted"),
        ("Submission is allowed", "permitted"),
        ("Candidates must not enter", "prohibited"),
        ("Entry is not permitted", "prohibited"),
        ("Attachment is not required", "optional"),
        ("Attachment is optional", "optional"),
    ],
)
def test_instruction_modality_is_syntactic_not_authority_claim(text, canonical):
    (value,) = modality_tokens(text)
    assert value.canonical == canonical
    assert value.confidence == "parsed"


def test_calendar_month_may_is_not_a_permission_modality():
    assert modality_tokens("Submit by May 13, 2026") == []
    assert modality_tokens("Candidates may submit by 13 June 2026")[0].canonical == "permitted"


def test_not_prohibited_is_not_promoted_to_affirmative_permission():
    (value,) = modality_tokens("Late entry is not prohibited")
    assert value.canonical is None
    assert value.confidence == "ambiguous"


def test_not_prohibited_change_stays_uncertain_and_has_no_impact(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Late entry is prohibited",
            "Late entry is not prohibited",
        )
    )
    (finding,) = report.findings
    assert finding.category == "instruction"
    assert finding.field_changes[0].outcome == "uncertain"
    assert report.impact_summaries == []


def test_mandatory_to_not_mandatory_is_optional_change(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Certificate upload is mandatory",
            "Certificate upload is not mandatory",
        )
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    (change,) = finding.field_changes
    assert change.original.canonical == "required"
    assert change.revised.canonical == "optional"
    assert change.outcome == "changed"
    assert report.impact_summaries[0].summary_en.startswith(
        "Instruction modality changed from required to optional"
    )


def test_required_to_permitted_is_a_structured_modality_change():
    (change,) = field_changes(
        "Candidates must submit the photograph",
        "Candidates may submit the photograph",
        category="instruction",
    )
    assert change.kind == "modality"
    assert change.original.canonical == "required"
    assert change.revised.canonical == "permitted"
    assert change.outcome == "changed"


def test_must_to_shall_is_same_modality_not_semantic_change():
    (change,) = field_changes(
        "Candidates must submit the photograph",
        "Candidates shall submit the photograph",
        category="instruction",
    )
    assert change.outcome == "same_value"


def test_eligibility_percentage_change_is_source_linked_and_quantified(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Eligibility: minimum marks 60%",
            "Eligibility: minimum marks 65%",
        )
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    assert finding.category == "eligibility"
    (change,) = finding.field_changes
    assert (change.kind, change.outcome) == ("percentage", "changed")
    (impact,) = report.impact_summaries
    assert impact.finding_id == finding.id
    assert (impact.direction, impact.magnitude, impact.unit) == (
        "increased",
        "5",
        "percentage_points",
    )
    assert impact.original_page == impact.revised_page == 1
    assert "verify how the criterion applies" in impact.summary_en


def test_eligibility_age_change_is_quantified_without_stricter_claim(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Minimum age: 18 years", "Minimum age: 21 years")
    )
    (impact,) = report.impact_summaries
    assert (impact.kind, impact.direction, impact.magnitude, impact.unit) == (
        "age",
        "increased",
        "3",
        "years",
    )
    assert "stricter" not in impact.summary_en.casefold()
    assert "easier" not in impact.summary_en.casefold()


def test_instruction_modality_change_requires_exact_unique_context(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Candidates must submit the photograph",
            "Candidates may submit the photograph",
        )
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    assert finding.category == "instruction"
    (change,) = finding.field_changes
    assert (change.kind, change.outcome) == ("modality", "changed")
    (impact,) = report.impact_summaries
    assert impact.direction == "changed"
    assert impact.unit is None
    assert "required to permitted" in impact.summary_en


def test_fuzzy_instruction_pair_never_becomes_confirmed_policy_change(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Candidates must submit the photograph",
            "Students may submit the photograph",
        )
    )
    assert report.findings
    assert all(finding.status != "confirmed_change" for finding in report.findings)
    assert report.impact_summaries == []


def test_multiple_percentage_values_are_not_arbitrarily_aligned(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Eligibility: 60% in mathematics and 70% overall",
            "Eligibility: 65% in mathematics and 75% overall",
        )
    )
    paired = [finding for finding in report.findings if finding.original and finding.revised]
    assert paired
    assert all(finding.status == "possible_change" for finding in paired)
    assert report.impact_summaries == []


def test_age_range_wording_change_gets_no_single_threshold_impact(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Age limit: 18 to 21 years", "Age limit: 19 to 21 years")
    )
    assert report.findings
    assert report.impact_summaries == []


def test_ocr_eligibility_threshold_is_not_promoted_to_confirmed_impact(pdf_bytes):
    from noticebridge.models import Evidence, ExtractedLine

    old, new = _pair(pdf_bytes, "Minimum age: 18 years", "Minimum age: 21 years")
    line = old.lines[0]
    old.lines[0] = ExtractedLine(
        text=line.text,
        evidence=Evidence(**{**line.evidence.model_dump(), "extraction_method": "ocr"}),
    )
    report = compare_documents(old, new)
    assert report.findings[0].status == "possible_change"
    assert report.impact_summaries == []
