"""Integrated real-PDF page atlas and independently extracted quote checks."""

from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace

import pymupdf
import pytest
from test_page_coverage import document, task

from noticebridge.evidence_assurance import (
    AssuranceError,
    build_assurance,
    export_assurance,
)


def pdf(text: str):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 90), text)
    box = page.get_text("blocks")[0][:4]
    contents = doc.tobytes()
    doc.close()
    return contents, box


def comparison(*, bad_quote=False, shifted=False, missing_original=False):
    a, old_box = pdf("Fictional registration closes 20 December 2026")
    b, new_box = pdf("Fictional registration closes 25 December 2026")
    old = document("original", pages=1, lines=1)
    revised = document("revised", pages=1, lines=1)
    old.sha256 = hashlib.sha256(a).hexdigest()
    revised.sha256 = hashlib.sha256(b).hexdigest()

    def quote(role, text, bbox):
        return SimpleNamespace(
            document_id=role,
            page=1,
            text=text,
            bbox=tuple(bbox),
            extraction_method="native",
            page_width=595.0,
            page_height=842.0,
            page_rotation=0,
        )

    if bad_quote:
        old_text = "No such source statement is in the fictional PDF"
    else:
        old_text = "Fictional registration closes 20 December 2026"
    if shifted:
        old_box = (old_box[0] + 100, old_box[1], old_box[2] + 100, old_box[3])
    old_evidence = quote("original", old_text, old_box)
    new_evidence = quote("revised", "Fictional registration closes 25 December 2026", new_box)
    item = SimpleNamespace(
        id="f1",
        status="confirmed_change",
        match_method="deterministic",
        original=None if missing_original else old_evidence,
        revised=new_evidence,
        supporting_evidence=[],
        authority_verified=False,
    )
    report = SimpleNamespace(documents=[old, revised], findings=[item], checklist=[task()])
    return report, a, b


def test_real_source_pdf_quotes_pass_independent_native_checks():
    report, a, b = comparison()
    result = build_assurance(report, original=a, revised=b)
    assert result["kind"] == "noticebridge-independent-evidence-assurance"
    assert result["coverage_summary"]["pages"] == 2
    assert result["independent_quote_audit"]["checked"] == 2
    assert result["independent_quote_audit"]["native_bbox_matches"] == 2
    assert result["no_source_quotes_exported"] is True
    assert result["issuer_identity_verified"] is False
    assert result["release_approved"] is False


def test_independent_failure_to_find_quote_propagates_to_attention_queue():
    report, a, b = comparison(bad_quote=True)
    result = build_assurance(report, original=a, revised=b)
    item = next(row for row in result["page_queue"] if row["role"] == "original")
    assert item["quote_audit_counts"]["native_quote_not_found"] == 1
    assert item["quote_audit_manual_review_count"] == 1
    assert any("did not match" in reason for reason in item["attention_reasons"])
    assert item["official_authority_verified"] is False


def test_misplaced_quote_stays_review_only_even_when_text_is_on_same_page():
    report, a, b = comparison(shifted=True)
    result = build_assurance(report, original=a, revised=b)
    item = next(row for row in result["page_queue"] if row["role"] == "original")
    assert item["quote_audit_counts"]["native_quote_elsewhere_on_page"] == 1
    assert item["quote_audit_manual_review_count"] == 1
    assert any("different part" in text for text in item["attention_reasons"])


def test_one_sided_evidence_does_not_create_an_imaginary_original_quote():
    report, a, b = comparison(missing_original=True)
    result = build_assurance(report, original=a, revised=b)
    assert result["independent_quote_audit"]["checked"] == 1
    assert result["independent_quote_audit"]["native_bbox_matches"] == 1
    original = next(row for row in result["page_queue"] if row["role"] == "original")
    assert all(value == 0 for value in original["quote_audit_counts"].values())


def test_source_bytes_mismatch_rejected_before_any_evidence_export():
    report, a, b = comparison()
    with pytest.raises(AssuranceError, match="could not be completed"):
        build_assurance(report, original=b, revised=a)


def test_full_integrated_export_writes_no_pdf_quotes(tmp_path):
    report, a, b = comparison()
    path = tmp_path / "assurance.json"
    summary = export_assurance(report, original=a, revised=b, output=path)
    assert summary["native_bbox_matches"] == 2
    assert summary["no_source_quotes_exported"]
    assert not summary["issuer_identity_verified"]
    private = path.read_text()
    assert "Fictional registration closes" not in private
    assert "20 December 2026" not in private
    assert "25 December 2026" not in private
    output = json.loads(private)
    assert output["page_queue"][0]["source_sha256"] in (
        report.documents[0].sha256,
        report.documents[1].sha256,
    )


def test_no_overwrite_of_previous_private_assurance_export(tmp_path):
    report, a, b = comparison()
    path = tmp_path / "assurance.json"
    export_assurance(report, original=a, revised=b, output=path)
    prior = path.read_bytes()
    with pytest.raises(AssuranceError, match="atomically"):
        export_assurance(report, original=a, revised=b, output=path)
    assert path.read_bytes() == prior


def test_integrated_report_does_not_mutate_original_report():
    report, a, b = comparison()
    prior = copy.deepcopy(report)
    build_assurance(report, original=a, revised=b)
    assert report == prior


def test_quote_check_warnings_are_not_factual_accuracy_probability():
    report, a, b = comparison(bad_quote=True)
    result = build_assurance(report, original=a, revised=b)
    assert result["pdf_text_layer_complete"] is False
    assert result["official_changes_verified"] is False
    assert any("not factual-confidence" in item for item in result["limitations"])


def test_invalid_source_page_number_from_report_is_not_accepted():
    report, a, b = comparison()
    report.findings[0].original.page = 10
    with pytest.raises(AssuranceError):
        build_assurance(report, original=a, revised=b)


def test_wrong_finding_authority_flag_cannot_be_a_verified_comparison():
    report, a, b = comparison()
    report.findings[0].authority_verified = True
    with pytest.raises(AssuranceError):
        build_assurance(report, original=a, revised=b)


def test_report_with_ocr_claim_on_native_page_is_rejected():
    report, a, b = comparison()
    report.findings[0].original.extraction_method = "ocr"
    with pytest.raises(AssuranceError):
        build_assurance(report, original=a, revised=b)


def test_no_finding_case_never_asserts_all_pdf_content_is_equivalent():
    report, a, b = comparison()
    report.findings = []
    report.checklist = []
    result = build_assurance(report, original=a, revised=b)
    assert result["coverage_summary"]["pages_with_source_linked_findings"] == 0
    assert result["independent_quote_audit"]["checked"] == 0
    assert result["pdf_text_layer_complete"] is False
    assert result["official_changes_verified"] is False


def test_evidence_queue_budget_does_not_erase_coverage_counts():
    report, a, b = comparison()
    result = build_assurance(report, original=a, revised=b, max_queue=1)
    assert result["coverage_summary"]["pages"] == 2
    assert result["coverage_summary"]["omitted_pages"] == 1
    assert len(result["page_queue"]) == 1


def test_assurance_quote_budget_records_omitted_sources():
    report, a, b = comparison()
    result = build_assurance(report, original=a, revised=b, max_quotes=1)
    assert result["independent_quote_audit"]["checked"] == 1
    assert result["independent_quote_audit"]["uninspected_by_budget"] == 1
    assert result["issuer_identity_verified"] is False


def test_assurance_failure_never_leaks_quote_in_exception():
    report, a, b = comparison()
    secret = "Confidential fictional source text with ID Z123"
    report.findings[0].original.text = secret
    report.findings[0].original.page = 100
    with pytest.raises(AssuranceError) as exc:
        build_assurance(report, original=a, revised=b)
    assert secret not in str(exc.value)
