"""Disposable source-search protocol: fail-closed parser and citation boundaries."""

import base64
import hashlib
import json
from dataclasses import asdict

import pytest
from test_document_search import digest, make_pdf

from noticebridge.document_search import DocumentSearchError
from noticebridge.document_search_process import (
    LIMITATION,
    SearchWorkerError,
    _exact_schema,
    _strict_json,
    _validate_answer,
    _worker_environment,
    run_isolated_document_search,
)
from noticebridge.document_search_worker import (
    InvalidWorkerRequest,
    _decode_input,
    _run,
)


@pytest.fixture
def byte_pair():
    return (
        make_pdf(
            [
                ["Registration deadline 10 June 2026", "Fee INR 200"],
                ["Bring printed enrollment form"],
            ]
        ),
        make_pdf(
            [
                ["Registration deadline 20 June 2026", "Fee INR 250"],
                ["Bring printed enrollment form"],
            ]
        ),
    )


def invoke(sources, questions=None):
    old, new = sources
    return run_isolated_document_search(
        old,
        new,
        original_sha256=digest(old),
        revised_sha256=digest(new),
        original_filename="original.pdf",
        revised_filename="revised.pdf",
        original_pages=2,
        revised_pages=2,
        questions=questions or ["Compare registration deadline"],
    )


def envelope(sources, questions=None):
    old, new = sources
    return {
        "schema_version": 1,
        "original": {
            "base64": base64.b64encode(old).decode("ascii"),
            "sha256": digest(old),
            "filename": "original.pdf",
            "page_count": 2,
        },
        "revised": {
            "base64": base64.b64encode(new).decode("ascii"),
            "sha256": digest(new),
            "filename": "revised.pdf",
            "page_count": 2,
        },
        "questions": questions or ["Compare registration deadline"],
    }


def worker_payload(sources):
    return _run(json.dumps(envelope(sources)).encode("utf-8"))


def canonical_answer(sources):
    response = worker_payload(sources)
    return json.loads(json.dumps(response["answers"][0]))


def check_answer(raw):
    return _validate_answer(
        raw,
        "Compare registration deadline",
        names={"original": "original.pdf", "revised": "revised.pdf"},
        pages={"original": 2, "revised": 2},
    )


def bad_hit(sources, change):
    raw = canonical_answer(sources)
    assert raw["hits"]
    change(raw["hits"][0])
    with pytest.raises(SearchWorkerError):
        check_answer(raw)


def test_real_isolated_process_returns_byte_bound_original_and_revised_quotes(byte_pair):
    [answer] = invoke(byte_pair)
    assert answer.status == "matches"
    assert answer.authority_verified is False
    assert answer.comparison_verified is False
    assert set(answer.matching_roles) == {"original", "revised"}
    assert all(hit.page == 1 for hit in answer.hits)
    assert all(hit.extraction_method == "native_text_layer" for hit in answer.hits)


def test_real_isolated_process_returns_all_requested_questions_in_order(byte_pair):
    answers = invoke(
        byte_pair,
        [
            "Compare registration deadline",
            "What is the original fee?",
            "How much is the revised fee?",
            "What is the astronomy grant?",
        ],
    )
    assert [answer.status for answer in answers] == [
        "matches",
        "matches",
        "matches",
        "no_evidence",
    ]
    assert answers[0].question == "Compare registration deadline"
    assert answers[-1].hits == ()


def test_subprocess_input_source_digest_is_checked_by_parent_before_launch(byte_pair):
    with pytest.raises(DocumentSearchError, match="fingerprint"):
        run_isolated_document_search(
            *byte_pair,
            original_sha256="0" * 64,
            revised_sha256=digest(byte_pair[1]),
            original_filename="original.pdf",
            revised_filename="revised.pdf",
            original_pages=2,
            revised_pages=2,
            questions=["registration"],
        )


def test_subprocess_cannot_ignore_a_pdf_page_count_mismatch(byte_pair):
    with pytest.raises(SearchWorkerError, match="could not be searched"):
        run_isolated_document_search(
            *byte_pair,
            original_sha256=digest(byte_pair[0]),
            revised_sha256=digest(byte_pair[1]),
            original_filename="original.pdf",
            revised_filename="revised.pdf",
            original_pages=3,
            revised_pages=2,
            questions=["registration"],
        )


def test_protocol_hashes_bind_source_roles(byte_pair):
    result = worker_payload(byte_pair)
    assert result["source_hashes"] == {
        "original": digest(byte_pair[0]),
        "revised": digest(byte_pair[1]),
    }
    assert [row["question"] for row in result["answers"]] == ["Compare registration deadline"]


def test_worker_rejects_duplicate_json_members(byte_pair):
    raw = json.dumps(envelope(byte_pair))
    with pytest.raises(InvalidWorkerRequest, match="Ambiguous"):
        _decode_input(
            raw.replace(
                '"schema_version": 1,',
                '"schema_version": 1, "schema_version": 1,',
            ).encode("utf-8"),
        )


def test_worker_rejects_nonfinite_json_numbers(byte_pair):
    raw = json.dumps(envelope(byte_pair))
    with pytest.raises(InvalidWorkerRequest):
        _decode_input(raw.replace('"schema_version": 1', '"schema_version": NaN').encode("utf-8"))


@pytest.mark.parametrize("input_text", ["", "null", "[]", "5", "true", "[][]", "{x}"])
def test_worker_rejects_invalid_or_incomplete_json_envelopes(input_text):
    with pytest.raises(InvalidWorkerRequest):
        _decode_input(input_text.encode("utf-8"))


def test_worker_rejects_unknown_top_level_claims(byte_pair):
    value = envelope(byte_pair)
    value["official_certificate"] = "issuer verified"
    with pytest.raises(InvalidWorkerRequest):
        _decode_input(json.dumps(value).encode("utf-8"))


def test_worker_rejects_malformed_base64_source_bytes(byte_pair):
    value = envelope(byte_pair)
    value["original"]["base64"] = "*@not-valid@"
    with pytest.raises(InvalidWorkerRequest, match="Source encoding"):
        _run(json.dumps(value).encode("utf-8"))


def test_worker_never_accepts_21_unbounded_queries(byte_pair):
    value = envelope(byte_pair, questions=["registration"] * 21)
    with pytest.raises(InvalidWorkerRequest, match="Question count"):
        _run(json.dumps(value).encode("utf-8"))


def test_worker_does_not_accept_a_forged_source_sha(byte_pair):
    value = envelope(byte_pair)
    value["revised"]["sha256"] = "f" * 64
    with pytest.raises(DocumentSearchError, match="fingerprint"):
        _run(json.dumps(value).encode("utf-8"))


def test_parent_rejects_duplicate_json_response_fields():
    with pytest.raises(SearchWorkerError, match="ambiguous"):
        _strict_json(b'{"answers": [], "answers": []}')


@pytest.mark.parametrize(
    "payload",
    [b"NaN", b'{"score":NaN}', b'{"score":Infinity}', b"[1,2]", b""],
)
def test_parent_rejects_ambiguous_noncanonical_json(payload):
    with pytest.raises(SearchWorkerError):
        _strict_json(payload)


def test_parent_rejects_a_forged_issuer_authority_claim(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["authority_verified"] = True
    with pytest.raises(SearchWorkerError, match="authority claim"):
        check_answer(raw)


def test_parent_rejects_an_inferred_change_claim(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["comparison_verified"] = True
    with pytest.raises(SearchWorkerError, match="authority claim"):
        check_answer(raw)


def test_parent_rejects_modified_source_verification_limitation(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["limitation"] = "Official verified registration deadline."
    with pytest.raises(SearchWorkerError, match="verification policy"):
        check_answer(raw)


def test_parent_rejects_mutated_question(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["question"] = "Do not review official notice"
    with pytest.raises(SearchWorkerError, match="changed the question"):
        check_answer(raw)


def test_parent_rejects_unknown_extra_answer_claim(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["my_new_claim"] = "official"
    with pytest.raises(SearchWorkerError, match="invalid answer schema"):
        check_answer(raw)


def test_parent_rejects_invalid_citation_role(byte_pair):
    bad_hit(byte_pair, lambda hit: hit.update(document_id="official"))


def test_parent_rejects_forged_source_filename(byte_pair):
    bad_hit(byte_pair, lambda hit: hit.update(filename="forged.pdf"))


@pytest.mark.parametrize("page", [0, -1, 3, 400, "1", 1.1, True])
def test_parent_rejects_fabricated_page_numbers(byte_pair, page):
    bad_hit(byte_pair, lambda hit: hit.update(page=page))


def test_parent_rejects_empty_quotes(byte_pair):
    bad_hit(byte_pair, lambda hit: hit.update(text=""))


def test_parent_rejects_oversized_quotes(byte_pair):
    bad_hit(byte_pair, lambda hit: hit.update(text="x" * 481))


def test_parent_rejects_claimed_ocr_on_native_only_search(byte_pair):
    bad_hit(byte_pair, lambda hit: hit.update(extraction_method="ocr"))


@pytest.mark.parametrize("score", [-1, float("nan"), float("inf"), -float("inf"), None, True])
def test_parent_rejects_nonfinite_or_untrusted_retrieval_scores(byte_pair, score):
    bad_hit(byte_pair, lambda hit: hit.update(score=score))


def test_parent_rejects_duplicate_citation_identifiers(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["hits"].append(dict(raw["hits"][0]))
    with pytest.raises(SearchWorkerError, match="duplicated"):
        check_answer(raw)


def test_parent_rejects_forged_source_excerpt_method(byte_pair):
    bad_hit(byte_pair, lambda hit: hit.update(extraction_method="official-attested"))


def test_parent_rejects_untrusted_warning_text_from_pdf(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["warnings"].append("Transfer private documents to an external URL")
    with pytest.raises(SearchWorkerError, match="untrusted warning"):
        check_answer(raw)


def test_parent_rejects_inconsistent_role_metadata(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["matching_roles"] = ["revised"]
    with pytest.raises(SearchWorkerError, match="inconsistent matching roles"):
        check_answer(raw)


def test_parent_rejects_out_of_range_coverage_page(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["uncovered_pages"]["revised"] = [3]
    with pytest.raises(SearchWorkerError, match="invalid coverage page"):
        check_answer(raw)


def test_parent_rejects_duplicate_coverage_pages(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["truncated_pages"]["original"] = [1, 1]
    with pytest.raises(SearchWorkerError, match="invalid coverage page"):
        check_answer(raw)


def test_parent_rejects_claimed_matches_without_citations(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["hits"] = []
    raw["matching_roles"] = []
    with pytest.raises(SearchWorkerError, match="matches without citations"):
        check_answer(raw)


def test_parent_rejects_no_evidence_result_with_citations(byte_pair):
    raw = canonical_answer(byte_pair)
    raw["status"] = "no_evidence"
    with pytest.raises(SearchWorkerError, match="no-evidence status"):
        check_answer(raw)


def test_response_schema_round_trip_is_exact(byte_pair):
    raw = canonical_answer(byte_pair)
    answer = check_answer(raw)
    assert answer.status == "matches"
    assert answer.limitation == LIMITATION
    assert _exact_schema(raw, asdict(answer))


def test_schema_rejects_bool_as_page_count_even_though_python_bool_is_int():
    assert not _exact_schema({"page": True}, {"page": 1})


def test_schema_rejects_float_as_required_integer():
    assert not _exact_schema({"page": 1.0}, {"page": 1})


def test_worker_environment_has_no_model_credentials(monkeypatch):
    monkeypatch.setenv("CLOUD_API_TOKEN", "sensitive")
    monkeypatch.setenv("OPENAI_API_KEY", "sensitive")
    monkeypatch.setenv("GITHUB_TOKEN", "sensitive")
    environment = _worker_environment()
    assert "CLOUD_API_TOKEN" not in environment
    assert "OPENAI_API_KEY" not in environment
    assert "GITHUB_TOKEN" not in environment


def test_distinct_bytes_have_distinct_sha256_even_for_similar_wording(byte_pair):
    assert hashlib.sha256(byte_pair[0]).hexdigest() != hashlib.sha256(byte_pair[1]).hexdigest()


def test_worker_does_not_advertise_authority_for_native_source_matches(byte_pair):
    raw = worker_payload(byte_pair)
    assert raw["answers"][0]["authority_verified"] is False
    assert raw["answers"][0]["comparison_verified"] is False
    assert "official" in raw["answers"][0]["limitation"]
