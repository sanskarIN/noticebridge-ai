"""Run the complete synthetic lifecycle/policy corpus without PDF rendering overhead."""

import hashlib
import json
from pathlib import Path

from noticebridge.extract import ExtractedDocument
from noticebridge.models import DocumentSummary, Evidence, ExtractedLine
from noticebridge.notice_lifecycle import extract_lifecycle_events
from noticebridge.policy_rules import extract_policy_rules

CASES = Path(__file__).parents[1] / "benchmarks" / "notice_intelligence_cases.json"


def _document(role: str, lines: list[str]) -> ExtractedDocument:
    joined = "\n".join(lines).encode()
    extracted = []
    for index, text in enumerate(lines):
        extracted.append(
            ExtractedLine(
                text=text,
                evidence=Evidence(
                    document_id=role,
                    filename=f"{role}.pdf",
                    page=1,
                    text=text,
                    bbox=(60.0, 80.0 + index * 24, 540.0, 96.0 + index * 24),
                    extraction_method="native",
                    page_width=595.0,
                    page_height=842.0,
                    page_rotation=0,
                ),
            )
        )
    return ExtractedDocument(
        summary=DocumentSummary(
            id=role,
            filename=f"{role}.pdf",
            page_count=1,
            line_count=len(lines),
            has_extractable_text=bool(lines),
            sha256=hashlib.sha256(joined).hexdigest(),
            pages_with_text=1 if lines else 0,
            pages_without_text=[] if lines else [1],
        ),
        lines=extracted,
        warnings=[],
    )


def _cases() -> list[dict]:
    value = json.loads(CASES.read_text(encoding="utf-8"))
    assert len(value) >= 350
    assert len({case["id"] for case in value}) == len(value)
    return value


def test_all_synthetic_cases_extract_the_declared_family():
    failures = []
    for case in _cases():
        original = _document("original", case["original"])
        revised = _document("revised", case["revised"])
        extractor = (
            extract_lifecycle_events if case["domain"] == "lifecycle" else extract_policy_rules
        )
        first = extractor(original)
        second = extractor(revised)
        if not first or not second:
            failures.append((case["id"], "missing extraction"))
            continue
        if first[0].kind != case["expected_kind"] or second[0].kind != case["expected_kind"]:
            failures.append((case["id"], first[0].kind, second[0].kind, case["expected_kind"]))
            continue
        review = first[0].status != "parsed" or second[0].status != "parsed"
        if review != case["expected_review_only"]:
            failures.append((case["id"], "review flag", review, case["expected_review_only"]))
    assert failures == []


def test_corpus_covers_every_lifecycle_family():
    expected = {
        "application_open",
        "application_close",
        "correction_open",
        "correction_close",
        "fee_payment_close",
        "admit_card_release",
        "exam",
        "answer_key_release",
        "answer_key_objection_close",
        "interview",
        "document_verification",
        "medical_exam",
        "result",
        "counselling",
        "joining",
        "training_start",
    }
    observed = {case["expected_kind"] for case in _cases() if case["domain"] == "lifecycle"}
    assert observed == expected


def test_corpus_covers_every_policy_family():
    expected = {
        "age_relaxation",
        "fee_exemption",
        "reservation",
        "attempt_limit",
        "domicile",
        "nationality",
        "disability",
        "certificate_requirement",
        "category_requirement",
    }
    observed = {case["expected_kind"] for case in _cases() if case["domain"] == "policy"}
    assert observed == expected


def test_corpus_is_explicitly_synthetic_and_not_an_accuracy_claim():
    # The benchmark only contains controlled strings.  It has no issuer identity,
    # source URL, publication signature, reviewer identity or real-world label.
    for case in _cases():
        assert set(case) == {
            "id",
            "domain",
            "original",
            "revised",
            "expected_kind",
            "expected_change",
            "expected_review_only",
        }
