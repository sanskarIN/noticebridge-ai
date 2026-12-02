"""Literal matching cannot infer semantic equivalence or transfer old approvals."""

from dataclasses import replace

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_relocation as move

A, B, C, D = (ch * 64 for ch in "abcd")
SECRET = "Private application fee: INR 500"


def doc(key, rows, *, unlimited=True):
    return move.Document(key, tuple(move.Fragment(move.Coordinate(key, page, ordinal), text)
                                    for page, ordinal, text in rows), unlimited)


def corpus(key, *documents):
    return move.Corpus(key * 64, documents)


def ref(key, page, ordinal, kind="annotation"):
    return move.Reference(move.Coordinate(key, page, ordinal), kind)


@pytest.fixture
def case():
    left = corpus("e", doc(A, [(1, 1, SECRET), (1, 2, "Repeated"), (1, 3, "Moved"),
                               (1, 4, "Changed"), (1, 5, "Repeated")]),
                  doc(B, [(1, 1, "Unmapped")]))
    right = corpus("f", doc(C, [(1, 1, SECRET), (1, 2, "Repeated"), (1, 3, "Changed value"),
                                (2, 1, "Moved"), (2, 2, "Repeated")], unlimited=False),
                   doc(D, [(1, 1, "Unmapped"), (1, 2, "Changed")]))
    refs = (ref(A, 1, 1), ref(A, 1, 1, "citation"), ref(A, 1, 1, "citation"),
            ref(A, 1, 2, "label"), ref(A, 1, 3), ref(A, 1, 4), ref(A, 1, 5), ref(B, 1, 1))
    return left, right, (move.Pair(A, C),), refs


def test_explicit_mapping_counts_and_private_output(case):
    result = move.plan_relocation(*case)
    assert result["counts"] == {"same_coordinate": 1, "unique_literal": 1, "ambiguous": 2,
                                "not_found": 1, "unmapped": 1}
    assert result["reference_count"] == 8
    assert result["distinct_references"] == 6
    assert result["collision_rows"] == 0
    assert result["truncated_rows"] == 0
    first, second, third, fourth, _, last = result["rows"]
    assert first["reference_counts"] == {"annotation": 1, "citation": 2, "label": 0}
    assert first["text_sha256"] == bundle.digest(SECRET.encode())
    assert first["target_coverage_unlimited"] is False
    assert first["same_coordinate_present"] is True
    assert second["same_coordinate_present"] is True
    assert second["candidate_count"] == 2
    assert third["candidates"] == [move.Coordinate(C, 2, 1).wire()]
    assert fourth["candidates"] == []
    assert last["target_document_id"] is None
    assert last["target_coverage_unlimited"] is None
    assert all(row["fresh_review_required"] for row in result["rows"])
    raw = bundle.canonical_json(result)
    assert SECRET.encode() not in raw
    assert b"Repeated" not in raw
    assert b"Unmapped" not in raw
    for key in ("authority_verified", "answer_accuracy_verified", "native_extraction_replayed",
                "pdf_bytes_verified", "semantic_equivalence_verified", \
                    "previous_approval_transferred"):
        assert result[key] is False


def test_order_independent_reference_and_pair_inputs(case):
    left, right, _, refs = case
    pairs = (move.Pair(A, C), move.Pair(B, D))
    assert move.plan_relocation(left, right, pairs, refs) == move.plan_relocation(
        left, right, pairs[::-1], refs[::-1])


def test_same_text_different_source_is_not_implicitly_mapped(case):
    left, right, _, refs = case
    result = move.plan_relocation(left, right, (), refs)
    assert result["counts"]["unmapped"] == 6
    assert all(not row["candidates"] for row in result["rows"])


def test_collision_marked_for_distinct_old_references():
    left = corpus("e", doc(A, [(1, 1, SECRET), (1, 2, SECRET)]))
    right = corpus("f", doc(B, [(1, 1, SECRET)]))
    result = move.plan_relocation(left, right, (move.Pair(A, B),),
                                  (ref(A, 1, 1), ref(A, 1, 2), ref(A, 1, 1, "label")))
    assert result["collision_rows"] == 2
    assert [row["state"] for row in result["rows"]] == ["same_coordinate", "unique_literal"]
    assert all(row["unique_target_collision"] for row in result["rows"])


def test_multiple_uses_of_one_old_coordinate_are_not_collision():
    left = corpus("e", doc(A, [(1, 1, SECRET)]))
    right = corpus("f", doc(A, [(1, 1, SECRET)]))
    result = move.plan_relocation(left, right, (move.Pair(A, A),),
                                  (ref(A, 1, 1), ref(A, 1, 1, "label")))
    assert result["collision_rows"] == 0
    assert result["rows"][0]["fresh_review_required"] is True


def test_cap_candidates_but_preserve_old_coordinate():
    left = corpus("e", doc(A, [(1, 40, SECRET)]))
    right = corpus("f", doc(B, [(1, number, SECRET) for number in range(1, 51)]))
    result = move.plan_relocation(left, right, (move.Pair(A, B),), (ref(A, 1, 40),))
    row = result["rows"][0]
    assert row["state"] == "ambiguous"
    assert row["candidate_count"] == 50
    assert row["candidates_truncated"] is True
    assert len(row["candidates"]) == move.MAX_CANDIDATES
    assert row["candidates"][-1]["ordinal"] == 40
    assert row["same_coordinate_present"] is True


@pytest.mark.parametrize("old,new", [("Fee 500", "fee 500"), ("A B", "A  B"),
                                     ("é", "e\u0301"), ("500", "500.00"),
                                     ("1 January", "01 January"), ("—", "-")])
def test_no_normalization_or_semantic_equivalence(old, new):
    result = move.plan_relocation(corpus("e", doc(A, [(1, 1, old)])),
                                  corpus("f", doc(B, [(1, 1, new)])),
                                  (move.Pair(A, B),), (ref(A, 1, 1),))
    assert result["counts"]["not_found"] == 1


@pytest.mark.parametrize("pairs", [None, [], (None,), (move.Pair(A, C), move.Pair(A, D)),
                                   (move.Pair(A, C), move.Pair(B, C)), (move.Pair(C, D),),
                                   (move.Pair(A, A),), (move.Pair("invalid", C),)])
def test_rejects_invalid_explicit_document_mapping(case, pairs):
    left, right, _, refs = case
    with pytest.raises(bundle.BundleError):
        move.plan_relocation(left, right, pairs, refs)


@pytest.mark.parametrize("refs", [None, [], (None,), (ref(A, True, 1),), (ref(A, 81, 1),),
                                  (ref(A, 1, 0),), (ref(A, 1, 2.0),), (ref(A, 1, 100),),
                                  (ref(C, 1, 1),), (ref(A, 1, 1, "unknown"),)])
def test_rejects_invalid_reference(case, refs):
    left, right, pairs, _ = case
    with pytest.raises(bundle.BundleError):
        move.plan_relocation(left, right, pairs, refs)


@pytest.mark.parametrize("change", [
    lambda c: replace(c, sha256="invalid"), lambda c: replace(c, documents=()),
    lambda c: replace(c, documents=list(c.documents)),
    lambda c: replace(c, documents=(c.documents[0], c.documents[0])),
    lambda c: replace(c, documents=(replace(c.documents[0], unlimited=1),)),
    lambda c: replace(c, documents=(replace(c.documents[0], id="invalid"),)),
    lambda c: replace(c, documents=(replace(c.documents[0], fragments=()),)),
    lambda c: replace(c, documents=(replace(c.documents[0],
        fragments=c.documents[0].fragments[::-1]),)),
    lambda c: replace(c, documents=(replace(c.documents[0], fragments=(None,)),)),
    lambda c: replace(c, documents=(doc(A, [(1, 1, "\ud800")]),)),
    lambda c: replace(c, documents=(doc(A, [(1, 1, "")]),)),
    lambda c: replace(c, documents=(doc(A, [(1, 1, "𐀀" * 451)]),)),
])
def test_rejects_invalid_corpus_or_unavailable_source_reference(case, change):
    left, right, pairs, refs = case
    with pytest.raises(bundle.BundleError):
        move.plan_relocation(change(left), right, pairs, refs)


def test_unicode_exact_match_includes_supplementary_characters():
    text = "𐀀 café"
    result = move.plan_relocation(corpus("e", doc(A, [(1, 1, text)])),
                                  corpus("f", doc(B, [(1, 2, text)])),
                                  (move.Pair(A, B),), (ref(A, 1, 1),))
    assert result["counts"]["unique_literal"] == 1
    assert result["rows"][0]["text_sha256"] == bundle.digest(text.encode())


def test_no_references_produces_explicit_empty_report(case):
    left, right, pairs, _ = case
    result = move.plan_relocation(left, right, pairs, ())
    assert result["reference_count"] == result["distinct_references"] == 0
    assert result["rows"] == []
    assert sum(result["counts"].values()) == 0


@pytest.mark.parametrize("limit", ["references", "fragments", "plan"])
def test_bounds_are_enforced(case, monkeypatch, limit):
    if limit == "references":
        monkeypatch.setattr(move, "MAX_REFERENCES", 1)
    elif limit == "fragments":
        monkeypatch.setattr(move, "MAX_FRAGMENTS", 1)
    else:
        monkeypatch.setattr(move, "MAX_PLAN_BYTES", 10)
    with pytest.raises(bundle.BundleError):
        move.plan_relocation(*case)
