"""Private exported browser Q&A: every source citation is a report claim, never authority."""

from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from noticebridge.chat_transcript_replay import (
    MAX_TRANSCRIPT_BYTES,
    TranscriptReplayError,
    check_chat_transcript,
    transcript_summary,
)


@pytest.fixture
def scene():
    text = "Private fictional university deadline is 27 April 2027."
    old = "Private fictional university deadline is 24 April 2027."

    def evidence(role, quote):
        return SimpleNamespace(
            document_id=role,
            filename=f"{role}.pdf",
            page=1,
            text=quote,
            bbox=(43.0, 88.0, 450.0, 107.0),
            page_width=595.0,
            page_height=842.0,
            page_rotation=0,
            extraction_method="native",
        )

    a = evidence("original", old)
    b = evidence("revised", text)

    def source(role):
        return SimpleNamespace(
            id=role,
            sha256=hashlib.sha256(role.encode()).hexdigest(),
            filename=f"{role}.pdf",
            page_count=1,
        )

    report = SimpleNamespace(
        documents=[source("original"), source("revised")],
        findings=[SimpleNamespace(id="f1", original=a, revised=b, supporting_evidence=[])],
    )
    citation = {
        "finding_id": "f1",
        "document_id": "revised",
        "filename": "revised.pdf",
        "page": 1,
        "text": text,
        "extraction_method": "native",
        "bbox": [43.0, 88.0, 450.0, 107.0],
        "page_width": 595.0,
        "page_height": 842.0,
        "page_rotation": 0,
    }
    payload = {
        "schema_version": 1,
        "source": "noticebridge-report-only-local-chat",
        "report_fingerprint": "|".join(f"{doc.id}:{doc.sha256}" for doc in report.documents),
        "documents": [
            {"role": doc.id, "sha256": doc.sha256, "filename": doc.filename}
            for doc in report.documents
        ],
        "limitations": [
            "Extractive questions over comparison findings only; not a full PDF QA transcript.",
            "No official authority or issuer authentication was independently established.",
            "Do not treat unverified text, OCR or semantic suggestions as instructions.",
        ],
        "exchanges": [
            {
                "question": "What changed for filing?",
                "answer": {
                    "kind": "findings",
                    "certainty": "report_finding",
                    "heading": "Review source text before acting",
                    "paragraphs": ["The two PDFs print different dates."],
                    "bullets": ["Inspect original and revised."],
                    "finding_ids": ["f1"],
                    "limitation": "The issuer and amendments have not been verified.",
                    "citations": [citation],
                },
            }
        ],
    }
    return report, payload, text


def evaluate(scene, payload=None):
    report, original, _ = scene
    return check_chat_transcript(payload if payload is not None else original, report)


def test_exact_citation_matches_saved_report_but_not_official_source(scene):
    value = evaluate(scene)
    assert value["kind"] == "noticebridge-private-chat-citation-audit"
    assert value["exchange_count"] == 1
    assert value["citation_count"] == 1
    assert value["exact_report_citation_count"] == 1
    assert value["unsupported_citation_count"] == 0
    assert value["unrecognized_finding_id_count"] == 0
    assert value["citation_status_counts"]["exact_report_citation"] == 1
    assert value["citations"][0]["citation_result"] == "exact_report_citation"
    assert value["answer_text_independently_validated"] is False
    assert value["citation_matches_independent_pdf_bytes"] is False
    assert value["issuer_authenticated"] is False
    assert value["release_approved"] is False


def test_result_records_only_quote_hash_not_text(scene):
    report, payload, text = scene
    summary = evaluate(scene)
    raw = json.dumps(summary)
    assert text not in raw
    assert payload["exchanges"][0]["question"] not in raw
    assert payload["exchanges"][0]["answer"]["heading"] not in raw
    assert summary["citations"][0]["quote_sha256"] == hashlib.sha256(text.encode()).hexdigest()


def test_raw_json_bytes_are_supported_and_result_is_reproducible(scene):
    report, payload, _ = scene
    raw = json.dumps(payload, ensure_ascii=False).encode()
    answer = check_chat_transcript(raw, report)
    again = check_chat_transcript(raw, report)
    assert answer == again
    assert answer["transcript_sha256"] == hashlib.sha256(raw).hexdigest()


def test_fake_quotation_is_not_accepted_as_report_evidence(scene):
    report, payload, _ = scene
    forged = copy.deepcopy(payload)
    forged["exchanges"][0]["answer"]["citations"][0]["text"] = "Forged source quotation"
    result = evaluate(scene, forged)
    assert result["exact_report_citation_count"] == 0
    assert result["unsupported_citation_count"] == 1
    assert result["citations"][0]["citation_result"] == "citation_not_in_finding"


def test_source_bbox_change_is_detected_even_when_quote_is_identical(scene):
    report, payload, _ = scene
    forged = copy.deepcopy(payload)
    forged["exchanges"][0]["answer"]["citations"][0]["bbox"] = [1, 2, 3, 4]
    assert evaluate(scene, forged)["citations"][0]["citation_result"] == "citation_not_in_finding"


def test_duplicate_source_citation_is_not_credited_twice(scene):
    report, payload, _ = scene
    altered = copy.deepcopy(payload)
    citation = altered["exchanges"][0]["answer"]["citations"][0]
    altered["exchanges"][0]["answer"]["citations"].append(copy.deepcopy(citation))
    with pytest.raises(TranscriptReplayError, match="Duplicate source citation"):
        evaluate(scene, altered)


def test_unknown_finding_id_cannot_inflate_supported_citations(scene):
    report, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["exchanges"][0]["answer"]["citations"][0]["finding_id"] = "f9999"
    altered["exchanges"][0]["answer"]["finding_ids"] = ["f9999"]
    result = evaluate(scene, altered)
    assert result["unsupported_citation_count"] == 1
    assert result["unrecognized_finding_id_count"] == 1
    assert result["citations"][0]["citation_result"] == "unknown_report_finding"


def test_quote_from_other_pdf_role_cannot_be_relabelled(scene):
    report, payload, _ = scene
    altered = copy.deepcopy(payload)
    citation = altered["exchanges"][0]["answer"]["citations"][0]
    citation["document_id"] = "original"
    citation["filename"] = "original.pdf"
    result = evaluate(scene, altered)
    assert result["unsupported_citation_count"] == 1


def test_human_authority_claim_inside_answer_is_not_independently_certified(scene):
    report, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["exchanges"][0]["answer"]["paragraphs"] = ["Officially verified by the university!"]
    result = evaluate(scene, altered)
    assert result["exact_report_citation_count"] == 1
    assert result["answer_text_independently_validated"] is False
    assert result["issuer_authenticated"] is False


def test_no_evidence_answer_has_no_sources_and_does_not_claim_truth(scene):
    report, payload, _ = scene
    altered = copy.deepcopy(payload)
    answer = altered["exchanges"][0]["answer"]
    answer.update(kind="no_evidence", certainty="not_found", finding_ids=[], citations=[])
    result = evaluate(scene, altered)
    assert result["citation_count"] == 0
    assert result["answer_text_independently_validated"] is False


def test_two_followup_questions_are_independently_audited(scene):
    report, payload, _ = scene
    altered = copy.deepcopy(payload)
    second = copy.deepcopy(altered["exchanges"][0])
    second["question"] = "And what about the original?"
    second["answer"]["citations"][0].update(
        document_id="original", filename="original.pdf", text=report.findings[0].original.text
    )
    altered["exchanges"].append(second)
    result = evaluate(scene, altered)
    assert result["exchange_count"] == 2
    assert result["citation_count"] == 2
    assert result["exact_report_citation_count"] == 2
    assert result["exchanges"][0]["question_sha256"] != result["exchanges"][1]["question_sha256"]


def test_terminal_summary_never_contains_private_question_or_quote(scene):
    report, payload, text = scene
    summary = transcript_summary(evaluate(scene))
    raw = json.dumps(summary)
    assert text not in raw
    assert "What changed" not in raw
    assert "citations" not in summary
    assert summary["exact_report_citations"] == 1
    assert summary["answer_text_independently_validated"] is False


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("source", "fake-chat"),
        ("report_fingerprint", "fake"),
        ("documents", []),
        ("documents", {}),
        ("limitations", []),
        ("limitations", None),
        ("exchanges", []),
        ("exchanges", None),
    ],
)
def test_transcript_header_tampering_rejected(scene, path, value):
    _, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered[path] = value
    with pytest.raises(TranscriptReplayError):
        evaluate(scene, altered)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("role", "updated"),
        ("sha256", "z" * 64),
        ("filename", "wrong.pdf"),
    ],
)
def test_source_pdf_metadata_tampering_rejected(scene, path, value):
    _, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["documents"][0][path] = value
    with pytest.raises(TranscriptReplayError):
        evaluate(scene, altered)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("kind", "officially_verified"),
        ("certainty", "confirmed_by_government"),
        ("heading", ""),
        ("heading", None),
        ("paragraphs", None),
        ("paragraphs", [42]),
        ("bullets", [None]),
        ("bullets", "not a list"),
        ("finding_ids", "f1"),
        ("finding_ids", ["invalid"]),
        ("finding_ids", ["f1", "f1"]),
        ("citations", None),
        ("citations", [1]),
        ("limitation", 42),
        ("limitation", ""),
    ],
)
def test_invalid_answer_data_is_rejected(scene, path, value):
    _, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["exchanges"][0]["answer"][path] = value
    with pytest.raises((TranscriptReplayError, TypeError)):
        evaluate(scene, altered)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("finding_id", "not-a-finding"),
        ("document_id", "wrong"),
        ("filename", "a.pdf"),
        ("page", 0),
        ("page", 81),
        ("page", True),
        ("text", None),
        ("text", ""),
        ("text", "x" * 8001),
        ("extraction_method", "fake"),
        ("bbox", [1, 2, 3]),
        ("bbox", [1, 1, 0, 2]),
        ("bbox", [1, 2, 3, "bad"]),
        ("page_width", -1),
        ("page_width", False),
        ("page_height", 0),
        ("page_rotation", 45),
        ("page_rotation", True),
    ],
)
def test_invalid_source_citation_rejected(scene, path, value):
    _, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["exchanges"][0]["answer"]["citations"][0][path] = value
    with pytest.raises((TranscriptReplayError, TypeError)):
        evaluate(scene, altered)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("question", ""),
        ("question", None),
        ("question", 100),
        ("question", "x" * 501),
        ("answer", None),
        ("answer", "random"),
    ],
)
def test_invalid_exchange_rejected(scene, path, value):
    _, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["exchanges"][0][path] = value
    with pytest.raises((TranscriptReplayError, TypeError)):
        evaluate(scene, altered)


@pytest.mark.parametrize(
    "invalid",
    [
        b"",
        b"{}",
        b"[]",
        b"null",
        b"true",
        b'{"x":1,"x":2}',
        b'{"x":NaN}',
        b'{"x":1e309}',
        b"\xff",
        b"no JSON",
    ],
)
def test_untrusted_raw_transcript_rejected(scene, invalid):
    report, _, _ = scene
    with pytest.raises((TranscriptReplayError, TypeError)):
        check_chat_transcript(invalid, report)


def test_large_transcript_is_refused_before_parsing(scene):
    report, _, _ = scene
    with pytest.raises(TranscriptReplayError):
        check_chat_transcript(b" " * (MAX_TRANSCRIPT_BYTES + 1), report)


def test_invalid_report_role_order_rejected(scene):
    report, _, _ = scene
    report.documents.reverse()
    with pytest.raises(TranscriptReplayError):
        evaluate(scene)


def test_extra_answer_claim_cannot_extend_supported_schema(scene):
    _, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["exchanges"][0]["answer"]["authority_verified"] = True
    with pytest.raises(TranscriptReplayError):
        evaluate(scene, altered)


def test_chat_export_cannot_extend_root_authority_schema(scene):
    _, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["issuer_official"] = True
    with pytest.raises(TranscriptReplayError):
        evaluate(scene, altered)


def test_cannot_exceed_exchange_budget(scene):
    report, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["exchanges"] *= 21
    with pytest.raises(TranscriptReplayError):
        evaluate(scene, altered)


def test_custom_budget_enforced(scene):
    report, payload, _ = scene
    altered = copy.deepcopy(payload)
    altered["exchanges"] *= 2
    with pytest.raises(TranscriptReplayError):
        check_chat_transcript(altered, report, maximum_exchanges=1)


def test_empty_summary_is_rejected():
    with pytest.raises(TranscriptReplayError):
        transcript_summary({})


def test_dict_shaped_saved_report_is_supported_without_changing_citation_results(scene):
    """Offline JSON reports are dictionaries rather than Pydantic model objects."""
    report, transcript, _ = scene

    def to_json(value):
        if isinstance(value, SimpleNamespace):
            return {key: to_json(item) for key, item in vars(value).items()}
        if isinstance(value, (tuple, list)):
            return [to_json(item) for item in value]
        return value

    raw_report = to_json(report)
    from_namespace = check_chat_transcript(transcript, report)
    from_json = check_chat_transcript(transcript, raw_report)
    assert from_json == from_namespace
    assert from_json["exact_report_citation_count"] == 1
    assert from_json["source_fingerprints"] == {
        doc["id"]: doc["sha256"] for doc in raw_report["documents"]
    }


@pytest.mark.parametrize("page_count", [True, 0, -1, 81, "1", 1.5, None])
def test_untrusted_report_page_count_fails_closed(scene, page_count):
    report, transcript, _ = scene
    report = copy.deepcopy(report)
    report.documents[0].page_count = page_count
    with pytest.raises(TranscriptReplayError, match="page count"):
        check_chat_transcript(transcript, report)


def test_json_report_rejects_source_hash_tampering(scene):
    report, transcript, _ = scene
    copied = copy.deepcopy(report)
    source = {
        "documents": [vars(d).copy() for d in copied.documents],
        "findings": [vars(item).copy() for item in copied.findings],
    }
    source["documents"][1]["sha256"] = "0" * 64
    with pytest.raises(TranscriptReplayError, match="fingerprints"):
        check_chat_transcript(transcript, source)


def test_saved_report_with_null_evidence_coordinates_is_not_credited(scene):
    report, transcript, _ = scene
    copied = copy.deepcopy(report)
    copied.findings[0].revised.bbox = None
    result = check_chat_transcript(transcript, copied)
    assert result["citation_status_counts"]["citation_not_in_finding"] == 1
    assert result["exact_report_citation_count"] == 0


@pytest.mark.parametrize(
    ("raw", "display"),
    [
        ("Application  deadline is 17 February 2027.", "Application deadline is 17 February 2027."),
        ("A" * 850, "A" * 799 + "."),
        ("\U0001f642" * 401, "\U0001f642" * 401 + "."),
    ],
)
def test_browser_display_excerpt_is_not_mistaken_for_unsupported(scene, raw, display):
    report, payload, _ = scene
    report.findings[0].revised.text = raw
    citation = payload["exchanges"][0]["answer"]["citations"][0]
    citation["text"] = display
    result = check_chat_transcript(payload, report)
    assert result["exact_report_citation_count"] == 0
    assert result["report_excerpt_citation_count"] == 1
    assert result["unsupported_citation_count"] == 0
    assert result["citations"][0]["citation_result"] == "report_excerpt_citation"
    assert result["exchanges"][0]["report_excerpt_citation_count"] == 1
    assert result["citation_matches_independent_pdf_bytes"] is False
    assert transcript_summary(result)["report_excerpt_citations"] == 1

    changed = copy.deepcopy(payload)
    changed["exchanges"][0]["answer"]["citations"][0]["text"] = "X" + display[1:]
    assert check_chat_transcript(changed, report)["unsupported_citation_count"] == 1

    changed = copy.deepcopy(payload)
    changed["exchanges"][0]["answer"]["citations"][0]["bbox"][0] += 1
    assert check_chat_transcript(changed, report)["unsupported_citation_count"] == 1
