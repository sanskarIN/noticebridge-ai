"""Native-PDF search: source fingerprint binding, retrieval and abstention."""

import hashlib
import json
from dataclasses import asdict

import pymupdf
import pytest

from noticebridge.document_search import (
    MAX_QUERY_CHARS,
    DocumentSearchError,
    _chunks,
    _normalize,
    _requested_roles,
    _tokenize,
    build_index,
    extract_document,
    search_documents,
    search_pdf_pair,
)


def make_pdf(pages):
    document = pymupdf.open()
    for text_lines in pages:
        page = document.new_page()
        for index, line in enumerate(text_lines):
            page.insert_text((40, 70 + 22 * index), line, fontsize=10)
    data = document.tobytes()
    document.close()
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def sources():
    return (
        make_pdf(
            [
                [
                    "Registration deadline for science candidates: 10 June 2026.",
                    "Examination fee for applicants is INR 200.",
                ],
                ["Applicants must submit original proof of residence."],
            ]
        ),
        make_pdf(
            [
                [
                    "Registration deadline for science candidates: 20 June 2026.",
                    "Examination fee for applicants is INR 250.",
                ],
                ["Applicants may submit original proof of residence."],
            ]
        ),
    )


def corpus(sources):
    old, new = sources
    first = extract_document(
        old,
        role="original",
        sha256=digest(old),
        filename="original.pdf",
        expected_pages=2,
    )
    second = extract_document(
        new,
        role="revised",
        sha256=digest(new),
        filename="revised.pdf",
        expected_pages=2,
    )
    return build_index(first, second)


def ask(sources, question, **options):
    return search_documents(corpus(sources), question, **options)


def test_byte_bound_source_index_recovers_text_from_both_pdf_roles(sources):
    index = corpus(sources)
    assert index.total_pages == 4
    assert [document.document_id for document in index.documents] == ["original", "revised"]
    assert index.documents[0].sha256 == digest(sources[0])
    assert index.documents[1].sha256 == digest(sources[1])
    assert len(index.passages) >= 6
    assert all(item.text for item in index.passages)


def test_query_deadline_returns_original_and_revised_page_excerpts(sources):
    answer = ask(sources, "Compare registration deadline")
    assert answer.status == "matches"
    assert answer.matching_roles == ("original", "revised")
    assert answer.hits[0].document_id in ("original", "revised")
    assert any("10 June 2026" in hit.text for hit in answer.hits)
    assert any("20 June 2026" in hit.text for hit in answer.hits)
    assert all(hit.page == 1 for hit in answer.hits)
    assert answer.authority_verified is False
    assert answer.comparison_verified is False


def test_fees_return_the_actual_printed_values_not_synthesized_comparison(sources):
    answer = ask(sources, "What was examination fee?")
    text = " ".join(item.text for item in answer.hits)
    assert "200" in text
    assert "250" in text
    assert "verification" in answer.limitation.lower() or "issuer" in answer.limitation.lower()
    assert answer.comparison_verified is False


def test_unchanged_passage_remains_searchable_without_new_change_finding(sources):
    answer = ask(sources, "residence proof")
    assert len(answer.hits) >= 2
    assert all(item.page == 2 for item in answer.hits)
    assert answer.status == "matches"


def test_role_specific_search_only_quotes_original(sources):
    answer = ask(sources, "What was the original registration deadline?")
    assert len(answer.hits) >= 1
    assert {item.document_id for item in answer.hits} == {"original"}


def test_role_specific_search_only_quotes_revised(sources):
    answer = ask(sources, "What is the revised registration deadline?")
    assert len(answer.hits) >= 1
    assert {item.document_id for item in answer.hits} == {"revised"}


def test_new_old_role_query_stays_limited_to_relevant_document(sources):
    assert {item.document_id for item in ask(sources, "New registration deadline").hits} == {
        "revised"
    }
    assert {item.document_id for item in ask(sources, "Old registration deadline").hits} == {
        "original"
    }


def test_comparison_question_cannot_claim_a_determined_change(sources):
    answer = ask(sources, "What changed in examination fee between the PDFs?")
    assert answer.comparison_verified is False
    assert all(hit.extraction_method == "native_text_layer" for hit in answer.hits)
    assert "not an interpreted comparison" in answer.limitation


def test_unrelated_question_abstains_without_citations(sources):
    answer = ask(sources, "Explain Jovian orbital theorem galaxies")
    assert answer.status == "no_evidence"
    assert answer.hits == ()
    assert any("does not prove" in message.lower() for message in answer.warnings)


def test_generic_question_with_only_stopwords_never_guesses(sources):
    answer = ask(sources, "What is the PDF? Show me information")
    assert answer.status == "no_evidence"
    assert answer.hits == ()
    assert "no searchable source-specific terms" in " ".join(answer.warnings)


def test_multi_topic_request_does_not_match_a_single_generic_term(sources):
    answer = ask(sources, "What is the science lunar dissertation grant?")
    assert answer.status == "no_evidence"
    assert answer.hits == ()


def test_results_contain_only_source_page_numbers_and_not_invented_geometry(sources):
    answer = ask(sources, "deadline for registration")
    exported = answer.to_dict()
    assert "bbox" not in json.dumps(exported)
    assert all(hit["page"] in (1, 2) for hit in exported["hits"])
    assert all(hit["filename"].endswith(".pdf") for hit in exported["hits"])


def test_machine_summary_excludes_private_question_text_file_names_and_source_quotes(sources):
    answer = ask(sources, "What is revised examination fee?")
    output = answer.to_dict(with_quotes=False)
    assert output["question"] is None
    assert all(hit["text"] is None for hit in output["hits"])
    assert all(hit["filename"] is None for hit in output["hits"])
    assert all(hit["query_matches"] == [] for hit in output["hits"])
    assert "INR 250" not in json.dumps(output)


def test_request_limited_to_a_single_hit(sources):
    answer = ask(sources, "Compare registration deadline", max_hits=1)
    assert len(answer.hits) == 1


@pytest.mark.parametrize("count", [0, -1, 9, 10, False, True, 1.1, "2"])
def test_invalid_max_hits_is_rejected(sources, count):
    with pytest.raises(DocumentSearchError, match="between 1 and 8"):
        ask(sources, "registration", max_hits=count)


@pytest.mark.parametrize("question", ["", "  ", "\n", 45, None, "Q" * (MAX_QUERY_CHARS + 1)])
def test_empty_invalid_or_oversized_questions_are_rejected(sources, question):
    with pytest.raises(DocumentSearchError, match="1 to 500"):
        ask(sources, question)


def test_disallowed_role_is_rejected_before_opening_pdf(sources):
    old = sources[0]
    with pytest.raises(DocumentSearchError, match="Unknown source"):
        extract_document(
            old,
            role="extra",
            sha256=digest(old),
            filename="x.pdf",
            expected_pages=2,
        )


def test_changed_sha256_fails_closed_before_parsing(sources):
    old = sources[0]
    with pytest.raises(DocumentSearchError, match="fingerprint"):
        extract_document(
            old,
            role="original",
            sha256="a" * 64,
            filename="original.pdf",
            expected_pages=2,
        )


def test_empty_data_is_rejected(sources):
    with pytest.raises(DocumentSearchError, match="nonempty"):
        extract_document(
            b"",
            role="original",
            sha256=digest(b""),
            filename="original.pdf",
            expected_pages=2,
        )


def test_bytes_without_pdf_signature_are_rejected(sources):
    data = b"ordinary text not a PDF"
    with pytest.raises(DocumentSearchError, match="recognized PDF"):
        extract_document(
            data,
            role="original",
            sha256=digest(data),
            filename="original.pdf",
            expected_pages=2,
        )


def test_report_page_count_mismatch_is_rejected(sources):
    data = sources[0]
    with pytest.raises(DocumentSearchError, match="page count differs"):
        extract_document(
            data,
            role="original",
            sha256=digest(data),
            filename="original.pdf",
            expected_pages=1,
        )


@pytest.mark.parametrize("expected", [None, 0, -1, 81, "2", 1.0, True])
def test_invalid_report_page_count_is_rejected(sources, expected):
    data = sources[0]
    with pytest.raises(DocumentSearchError, match="page count is not supported"):
        extract_document(
            data,
            role="original",
            sha256=digest(data),
            filename="original.pdf",
            expected_pages=expected,
        )


def test_password_protected_pdf_is_rejected_without_secret_leak():
    pdf = pymupdf.open()
    pdf.new_page().insert_text((40, 50), "Sensitive notice contents")
    data = pdf.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner",
        user_pw="private",
    )
    pdf.close()
    with pytest.raises(DocumentSearchError, match="Password-protected") as error:
        extract_document(
            data,
            role="original",
            sha256=digest(data),
            filename="original.pdf",
            expected_pages=1,
        )
    assert "Sensitive" not in str(error.value)


def test_image_only_pdf_produces_uncovered_page_warning():
    data = make_pdf([[], ["Application fee INR 250"]])
    first = extract_document(
        data, role="original", sha256=digest(data), filename="first.pdf", expected_pages=2
    )
    second = extract_document(
        data, role="revised", sha256=digest(data), filename="second.pdf", expected_pages=2
    )
    assert first.pages_without_text == (1,)
    answer = search_documents(build_index(first, second), "application fee")
    assert answer.uncovered_pages["original"] == [1]
    assert any("no embedded text" in warning for warning in answer.warnings)


def test_pdf_pages_with_no_text_do_not_generate_invented_quotes():
    data = make_pdf([[]])
    first = extract_document(
        data, role="original", sha256=digest(data), filename="first.pdf", expected_pages=1
    )
    second = extract_document(
        data, role="revised", sha256=digest(data), filename="second.pdf", expected_pages=1
    )
    answer = search_documents(build_index(first, second), "registration deadline")
    assert answer.status == "no_evidence"
    assert answer.hits == ()
    assert answer.uncovered_pages == {"original": [1], "revised": [1]}


def test_long_source_text_is_sliced_into_bounded_nonempty_passages():
    parts = _chunks("longword " * 150)
    assert len(parts) >= 2
    assert all(0 < len(part) <= 480 for part in parts)
    assert parts[0] != parts[1] or len(parts) >= 2


def test_short_source_text_has_exactly_one_chunk():
    assert _chunks("Application form") == ("Application form",)
    assert _chunks("") == ()


def test_normalization_and_token_aliases_are_deterministic():
    assert _normalize("ＡＰＰＬＩＣＡＴＩＯＮ") == "application"
    assert _tokenize("Applications registration payments") == ("apply", "register", "fee")
    assert _tokenize("unknown unknown unknown") == ("unknown",)


@pytest.mark.parametrize(
    ("question", "roles"),
    [
        ("original deadline", ("original",)),
        ("earlier document fee", ("original",)),
        ("updated deadline", ("revised",)),
        ("latest fee", ("revised",)),
        ("compare registration", ("original", "revised")),
        ("both sources", ("original", "revised")),
        ("deadline", ("original", "revised")),
    ],
)
def test_role_detection_is_explicit(question, roles):
    assert _requested_roles(question) == roles


def test_pair_search_reuses_exact_bytes_for_all_questions(sources):
    old, new = sources
    answers = search_pdf_pair(
        old,
        new,
        original_sha256=digest(old),
        revised_sha256=digest(new),
        original_filename="original.pdf",
        revised_filename="revised.pdf",
        original_pages=2,
        revised_pages=2,
        questions=["Registration deadline", "Application fee", "residence proof"],
    )
    assert len(answers) == 3
    assert all(answer.status == "matches" for answer in answers)
    assert all(answer.searched_pages == 4 for answer in answers)


@pytest.mark.parametrize("questions", [[], [""], [" "], ["x"] * 21, [42], "deadline"])
def test_pair_search_rejects_invalid_question_set_before_pdf_parse(sources, questions):
    old, new = sources
    with pytest.raises(DocumentSearchError):
        search_pdf_pair(
            old,
            new,
            original_sha256=digest(old),
            revised_sha256=digest(new),
            original_filename="original.pdf",
            revised_filename="revised.pdf",
            original_pages=2,
            revised_pages=2,
            questions=questions,
        )


def test_search_does_not_mutate_the_index_or_source_documents(sources):
    index = corpus(sources)
    before = asdict(index.documents[0])
    for query in ("registration deadline", "examination fee", "astronomy"):
        _ = search_documents(index, query)
    assert asdict(index.documents[0]) == before


def test_returned_quotes_remain_page_linked_without_assuming_official_authority(sources):
    answer = ask(sources, "examination applicants fee")
    assert answer.hits
    assert all(hit.document_id in ("original", "revised") for hit in answer.hits)
    assert all(hit.filename in ("original.pdf", "revised.pdf") for hit in answer.hits)
    assert all(1 <= hit.page <= 2 for hit in answer.hits)
    assert all(hit.score >= 0 for hit in answer.hits)
    assert answer.authority_verified is False
