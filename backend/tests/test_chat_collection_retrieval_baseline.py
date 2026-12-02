"""Actual independent lexical retrieval, including physical page scope and deterministic ranking."""

import math
import re
from dataclasses import replace

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_relabel as relabel
from noticebridge import chat_collection_relocation as move
from noticebridge import chat_collection_retrieval_baseline as baseline

A, B = "a" * 64, "b" * 64
SECRET = "Private fictional application fee"


def coord(page, ordinal, document=A):
    return move.Coordinate(document, page, ordinal)


def doc(rows, key=A):
    return move.Document(key, tuple(move.Fragment(coord(page, ordinal, key), text)
                                    for page, ordinal, text in rows), True)


def corpus(*docs):
    return move.Corpus("c" * 64, docs)


def page(question):
    match = re.search(r"(?:on|from|in)\s+(?:physical\s+)?(?:pdf\s+)?page\s+(\d+)", question, re.I)
    return int(match.group(1)) if match else None


@pytest.fixture
def index():
    return baseline.build_index(doc([
        (1, 1, "Application fee INR 500"), (1, 2, "Application application application form"),
        (1, 3, "Fee deadline 20 November"), (1, 4, "Other notice"),
        (2, 1, "Application fee INR 700"), (2, 2, "Fee fee fee"),
        (3, 1, "Private fictional notice"),
    ]))


def retrieve(index, question, *, config=None, context=False):
    return baseline.retrieve(index, question, physical_page=page(question),
                             include_context=context, config=config if config is not None \
                                 else baseline.Config())


def test_tokenizer_is_explicit_ascii_alphanumeric_and_preserves_numbers():
    assert baseline.tokenize("Fee: INR 1,200.50; FORM-A2; 𐀀") == (
        "fee", "inr", "1", "200", "50", "form", "a2",
    )
    assert baseline.query_terms("What is the Application FEE on page 2?",
        2) == ("application", "fee")
    assert baseline.query_terms("Application application FEE?", None) == ("application", "fee")
    assert baseline.query_terms("What is it?", None) == ()
    assert baseline.query_terms("Is a fee charged from physical PDF page 80?",
        80) == ("charged", "fee")


def test_document_index_postings_and_page_scope(index):
    assert len(index.fragments) == 7
    assert index.pages[1] == (0, 1, 2, 3)
    assert index.pages[2] == (4, 5)
    assert index.postings["application"] == ((0, 1), (1, 3), (4, 1))
    assert index.postings["fee"] == ((0, 1), (2, 1), (4, 1), (5, 3))
    assert index.total_length == sum(row.length for row in index.fragments)


def test_retrieval_applies_page_scope_before_idf_and_ranking(index):
    result = retrieve(index, "Application fee on page 2?")
    assert result.physical_page == 2
    assert result.scoped_fragments == 2
    assert result.lexical_candidates == 2
    assert result.matched_query_terms == 2
    assert all(row.coordinate.page == 2 for row in result.rows)
    assert result.rows[0].coordinate == coord(2, 1)
    assert result.rows[0].matched_terms == 2
    assert result.rows[0].score > result.rows[1].score


def test_page_number_never_becomes_query_term(index):
    result = retrieve(index, "What is on page 2?")
    assert result.query_terms == 0
    assert result.lexical_candidates == 0
    assert result.rows == ()


def test_unindexed_page_and_unmatched_queries_abstain(index):
    assert retrieve(index, "fee on page 80").rows == ()
    missing = retrieve(index, "unobtainium")
    assert missing.scoped_fragments == 7
    assert missing.lexical_candidates == missing.qualified_candidates == 0
    assert missing.rows == ()


def test_distinct_term_thresholds_do_not_count_repetitions(index):
    query = "application application fee impossible"
    any_match = retrieve(index, query)
    majority = retrieve(index, query, config=baseline.Config(match_mode="majority"))
    all_match = retrieve(index, query, config=baseline.Config(match_mode="all"))
    assert any_match.query_terms == 3
    assert any_match.minimum_matches == 1
    assert majority.minimum_matches == 2
    assert majority.qualified_candidates == 2
    assert all_match.minimum_matches == 3
    assert all_match.qualified_candidates == 0
    assert all_match.rows == ()


def test_strict_and_context_caps_are_not_context_expansion(index):
    strict = retrieve(index, "application fee")
    context = retrieve(index, "application fee", context=True)
    assert strict.limit == 4
    assert context.limit == 6
    assert strict.qualified_candidates == context.qualified_candidates == 5
    assert context.rows[:4] == strict.rows
    assert len(context.rows) == 5
    assert baseline.Config().wire()["context_expansion"] is False


def test_ties_use_physical_coordinates_not_insertion_of_query_terms():
    index = baseline.build_index(doc([(1, 1, "fee application"), (1, 2, "application fee"),
                                      (2, 1, "fee application")]))
    first = retrieve(index, "fee application")
    second = retrieve(index, "application application fee")
    assert first == second
    assert [row.coordinate for row in first.rows] == [coord(1, 1), coord(1, 2), coord(2, 1)]
    assert len({row.score for row in first.rows}) == 1


def test_bm25_scores_match_formula():
    config = baseline.Config()
    idf = baseline.inverse_document_frequency(4, 2)
    assert idf == pytest.approx(math.log(2))
    expected = idf * 3 * 2.2 / (3 + 1.2 * (.25 + .75 * 5 / 4))
    assert baseline.term_score(3, 5, 4, idf, config) == pytest.approx(expected)
    assert baseline.inverse_document_frequency(10, 1) > baseline.inverse_document_frequency(10, 9)


def test_length_normalization_is_configurable():
    index = baseline.build_index(doc([(1, 1, "fee short"), (1, 2, "fee " + "unrelated " * 30)]))
    default = retrieve(index, "fee")
    flat = retrieve(index, "fee", config=baseline.Config(b=0))
    assert default.rows[0].score > default.rows[1].score
    assert flat.rows[0].score == flat.rows[1].score


def test_unmatched_and_empty_lexical_documents_do_not_crash():
    empty = baseline.build_index(doc([]))
    assert retrieve(empty, "fee").rows == ()
    nonascii = baseline.build_index(doc([(1, 1, "𐀀"), (1, 2, "—")]))
    result = retrieve(nonascii, "fee")
    assert result.scoped_fragments == 2
    assert result.rows == ()


@pytest.mark.parametrize("config", [
    baseline.Config(match_mode="other"), baseline.Config(strict_top_k=0),
    baseline.Config(strict_top_k=True), baseline.Config(strict_top_k=5),
    baseline.Config(context_top_k=7), baseline.Config(context_top_k=1.0),
    baseline.Config(k1=0), baseline.Config(k1=5.1), baseline.Config(k1=True),
    baseline.Config(k1=float("nan")), baseline.Config(k1=float("inf")),
    baseline.Config(b=-.1), baseline.Config(b=1.1), baseline.Config(b=True),
])
def test_invalid_configuration_rejected(index, config):
    with pytest.raises(bundle.BundleError):
        retrieve(index, "fee", config=config)


@pytest.mark.parametrize("question,physical_page", [
    ("fee on page 2", None), ("fee on page 2", 1), ("fee", 1), ("fee on page 1 and on page 2", 1),
    ("fee on page 81", 81), ("fee on page 1", True), ("", None), (" x ", None),
    ("𐀀" * 201, None), ("\ud800", None),
])
def test_invalid_question_or_scope_rejected(index, question, physical_page):
    with pytest.raises(bundle.BundleError):
        baseline.retrieve(index, question, physical_page=physical_page, include_context=False)


def test_query_budget_fails_instead_of_truncating_terms(index, monkeypatch):
    monkeypatch.setattr(baseline, "MAX_QUERY_TERMS", 1)
    with pytest.raises(bundle.BundleError):
        retrieve(index, "application fee")


def test_real_baseline_run_is_private_and_scoped_by_label_document():
    source = corpus(doc([(1, 1, SECRET), (1, 2, "Other")]), doc([(1, 1, "Fee fee fee")], B))
    seeds = (relabel.Seed(A, "Application fee?", False, "evidence", (coord(1, 1),)),
             relabel.Seed(B, "unobtainium", False, "no_expected_match", ()),
             relabel.Seed(A, "What is on page 1?", False, "no_expected_match", ()))
    results, report = baseline.run_baseline(source, seeds, page)
    assert results[0].coordinates() == [{"page": 1, "ordinal": 1}]
    assert results[0].rows[0].coordinate.document_id == A
    assert report["case_count"] == 3
    assert report["empty_query_cases"] == 1
    assert report["no_qualified_candidate_cases"] == 2
    assert report["retrieved_fragments"] == 1
    assert report["independent_lexical_retrieval_executed"] is True
    assert report["browser_ranker_replayed"] is False
    assert report["answer_accuracy_verified"] is False
    assert SECRET.encode() not in bundle.canonical_json(report)
    assert b"unobtainium" not in bundle.canonical_json(report)
    assert baseline.run_baseline(source, seeds, page) == (results, report)


def test_expected_labels_do_not_influence_ranking():
    source = corpus(doc([(1, 1, "Application fee"), (1, 2, "Other fee")]))
    positive = relabel.Seed(A, "fee?", False, "evidence", (coord(1, 1),))
    alternative = replace(positive, expected=(coord(1, 2),))
    negative = replace(positive, label="no_expected_match", expected=())
    expected = baseline.run_baseline(source, (positive,), page)[0]
    assert baseline.run_baseline(source, (alternative,), page)[0] == expected
    assert baseline.run_baseline(source, (negative,), page)[0] == expected


def test_diagnostic_budget_is_enforced(monkeypatch):
    source = corpus(doc([(1, 1, "Fee")]))
    seed = relabel.Seed(A, "Fee?", False, "evidence", (coord(1, 1),))
    monkeypatch.setattr(baseline, "MAX_DIAGNOSTIC_BYTES", 1)
    with pytest.raises(bundle.BundleError):
        baseline.run_baseline(source, (seed,), page)


def test_config_digest_changes_only_when_profile_changes():
    original = baseline.config_sha256(baseline.Config())
    assert baseline.config_sha256(baseline.Config()) == original
    assert baseline.config_sha256(baseline.Config(match_mode="all")) != original
