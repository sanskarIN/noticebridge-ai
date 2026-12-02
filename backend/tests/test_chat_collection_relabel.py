"""Fresh label decisions preserve provenance without recycling old evaluation results."""

import json
import re
from dataclasses import replace

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_relabel as relabel
from noticebridge import chat_collection_relocation as move

A, B, C, D = (key * 64 for key in "abcd")
LABEL_POLICY = "Test labels policy"
OLD_LABELS_HASH = "0" * 64


def coordinate(key, page, ordinal):
    return move.Coordinate(key, page, ordinal)


def document(key, rows, unlimited=True):
    return move.Document(key, tuple(move.Fragment(coordinate(key, page, ordinal), text)
                                    for page, ordinal, text in rows), unlimited)


def page(question):
    """Test callback; repository adapter uses the production question parser."""
    match = re.search(r"on page (\d+)", question)
    return int(match.group(1)) if match else None


@pytest.fixture
def scenario():
    left = move.Corpus("e" * 64, (document(A, [(1, 1, "Old fee 500"), (2, 1, "Old date")]),
                                  document(B, [(1, 1, "Other notice")]),))
    right = move.Corpus("f" * 64, (document(C, [(1, 1, "New fee 700"), (2, 1, "Old date")], False),
                                   document(D, [(1, 1, "Other notice")]),))
    seeds = (
        relabel.Seed(A, "What is the fee on page 1?", False, "evidence", (coordinate(A, 1, 1),)),
        relabel.Seed(A, "When is the deadline?", True, "evidence", (coordinate(A, 2, 1),)),
        relabel.Seed(A, "Is there a waiver?", False, "no_expected_match", ()),
        relabel.Seed(B, "What is the other notice?", False, "evidence", (coordinate(B, 1, 1),)),
    )
    pairs = (move.Pair(A, C),)
    plan = relabel.build_plan(left, right, OLD_LABELS_HASH, seeds, pairs, page)
    return left, right, seeds, pairs, plan


def decision(seed, *, question=None, context=None, label="evidence", expected=None, note=""):
    return relabel.NewLabel(seed.case_id, seed.question if question is None else question,
                            seed.include_context if context is None else context, label,
                            (coordinate(C, 1, 1),) if expected is None else expected, note)


def apply(scenario, *decisions):
    _, right, seeds, _, plan = scenario
    raw = relabel.encode_decisions(bundle.digest(bundle.canonical_json(plan)), tuple(decisions))
    return relabel.emit_labels(plan, raw, right, seeds, page, LABEL_POLICY)


def test_plan_preserves_case_identity_but_never_copies_question_or_text(scenario):
    _, _, seeds, _, plan = scenario
    assert plan["case_count"] == 4
    assert plan["mapped_cases"] == 3
    assert plan["old_negative_cases"] == 1
    assert plan["old_labels_sha256"] == OLD_LABELS_HASH
    assert [row["case_id"] for row in plan["cases"]] == [seed.case_id for seed in seeds]
    first, second, third, fourth = plan["cases"]
    assert first["candidate_state_counts"]["not_found"] == 1
    assert second["candidate_state_counts"]["same_coordinate"] == 1
    assert third["old_expected"] == []
    assert third["fresh_label_required"] is True
    assert fourth["target_document_id"] is None
    raw = bundle.canonical_json(plan)
    assert b"Old fee" not in raw
    assert b"What is the fee" not in raw
    assert b"Is there a waiver" not in raw
    assert not plan["previous_labels_reused"]


def test_relabel_can_select_fresh_changed_text_not_literal_candidate(scenario):
    _, _, seeds, _, _ = scenario
    raw, report = apply(scenario, decision(seeds[0], note="Fresh manual review"))
    assert report["relabeled"] == 1
    assert report["undecided"] == 3
    assert report["new_labels_with_limited_native_coverage"] == 1
    assert report["new_positive_labels"] == 1
    wire = json.loads(raw)
    assert wire["source_ids"] == [C, D]
    assert wire["policy"] == LABEL_POLICY
    case = wire["cases"][0]
    assert case["document_id"] == C
    assert case["expected"] == [{"page": 1, "ordinal": 1,
                                 "text_sha256": bundle.digest(b"New fee 700")}]
    assert case["note"] == "Fresh manual review"
    audit = bundle.canonical_json(report)
    assert b"Fresh manual review" not in audit
    assert b"What is the fee" not in audit
    assert b"New fee 700" not in audit
    assert not report["previous_evaluation_reused"]
    assert not report["target_label_independence_verified"]


def test_negative_labels_require_explicit_decision_even_when_old_label_negative(scenario):
    _, _, seeds, _, _ = scenario
    raw, report = apply(scenario, decision(seeds[2], label="no_expected_match", expected=()))
    assert json.loads(raw)["cases"][0]["expected"] == []
    assert report["new_negative_labels"] == 1
    assert report["new_labels_with_limited_native_coverage"] == 1
    assert report["cases"][2]["review_confirmation_claim"] is True
    assert report["cases"][2]["label_changed"] is False
    assert report["cases"][2]["target_coverage_unlimited"] is False
    assert report["undecided"] == 3


def test_new_question_context_and_label_changes_are_explicit(scenario):
    _, _, seeds, _, _ = scenario
    raw, report = apply(scenario, decision(seeds[0], question="Is this fee listed?", context=True,
                                          label="no_expected_match", expected=()))
    assert report["cases"][0]["question_changed"] is True
    assert report["cases"][0]["context_changed"] is True
    assert report["cases"][0]["label_changed"] is True
    assert json.loads(raw)["cases"][0]["question"] == "Is this fee listed?"


def test_empty_decision_set_and_explicit_skips_never_emit_empty_label_file(scenario):
    _, _, seeds, _, _ = scenario
    empty, report = apply(scenario)
    assert empty is None
    assert report["undecided"] == 4
    assert report["new_labels_sha256"] is None
    skipped, report = apply(scenario, *(relabel.Skip(seed.case_id) for seed in seeds))
    assert skipped is None
    assert report["skipped"] == 4
    assert report["undecided"] == 0


def test_mapped_output_order_follows_old_case_order_not_decision_order(scenario):
    _, _, seeds, _, _ = scenario
    first = decision(seeds[0])
    second = decision(seeds[1], expected=(coordinate(C, 2, 1),))
    one, _ = apply(scenario, first, second)
    two, _ = apply(scenario, second, first)
    assert one == two
    assert [row["question"] for row in json.loads(one)["cases"]] == [seeds[0].question,
        seeds[1].question]


@pytest.mark.parametrize("change", [
    lambda row: replace(row, case_id="1" * 64), lambda row: replace(row, question=""),
    lambda row: replace(row, question=" x "), lambda row: replace(row, question="𐀀" * 201),
    lambda row: replace(row, question="\ud800"), lambda row: replace(row, question="on page 81"),
    lambda row: replace(row, question="on page 2"), lambda row: replace(row, include_context=1),
    lambda row: replace(row, label="verified"), lambda row: replace(row, expected=()),
    lambda row: replace(row, expected=(coordinate(D, 1, 1),)),
    lambda row: replace(row, expected=(coordinate(C, 1, 99),)),
    lambda row: replace(row, expected=(coordinate(C, 2, 1), coordinate(C, 1, 1))),
    lambda row: replace(row, expected=(coordinate(C, 1, 1), coordinate(C, 1, 1))),
    lambda row: replace(row, note="\x00"), lambda row: replace(row, note="𐀀" * 151),
])
def test_invalid_decision_rejected(scenario, change):
    _, _, seeds, _, _ = scenario
    with pytest.raises(bundle.BundleError):
        apply(scenario, change(decision(seeds[0])))


def test_unmapped_old_document_cannot_be_silently_reassigned(scenario):
    _, _, seeds, _, _ = scenario
    with pytest.raises(bundle.BundleError):
        apply(scenario, decision(seeds[3], expected=(coordinate(D, 1, 1),)))


def test_duplicate_target_question_key_rejected(scenario):
    _, _, seeds, _, _ = scenario
    with pytest.raises(bundle.BundleError):
        apply(scenario, decision(seeds[0]), decision(seeds[1], question=seeds[0].question,
            context=False))


def test_multiple_decisions_for_same_old_case_rejected(scenario):
    _, _, seeds, _, _ = scenario
    with pytest.raises(bundle.BundleError):
        apply(scenario, decision(seeds[0]), relabel.Skip(seeds[0].case_id))


@pytest.mark.parametrize("mutation", [
    lambda value: value.update(authority_verified=True), lambda value: value.update(version=True),
    lambda value: value.update(plan_sha256="1" * 64), lambda value: value.update(policy="verified"),
    lambda value: value.update(extra="private"), lambda value: value.update(decisions={}),
    lambda value: value["decisions"][0].update(target_review_confirmed=False),
    lambda value: value["decisions"][0].update(target_review_confirmed=1),
    lambda value: value["decisions"][0].update(action="approve"),
    lambda value: value["decisions"][0].update(previous_note="private"),
    lambda value: value["decisions"][0]["expected"][0].update(page=True),
    lambda value: value["decisions"][0]["expected"][0].update(text_sha256="1" * 64),
])
def test_strict_decision_schema(scenario, mutation):
    _, _, seeds, _, plan = scenario
    fingerprint = bundle.digest(bundle.canonical_json(plan))
    value = json.loads(relabel.encode_decisions(fingerprint, (decision(seeds[0]),)))
    mutation(value)
    with pytest.raises(bundle.BundleError):
        relabel.parse_decisions(bundle.canonical_json(value), fingerprint)


@pytest.mark.parametrize("raw", [b"{}", b"[]", b"\xff", b'{"x":NaN}', b'{"x":1,"x":2}'])
def test_bad_json_rejected(raw):
    with pytest.raises(bundle.BundleError):
        relabel.parse_decisions(raw, "1" * 64)


@pytest.mark.parametrize("change", [
    lambda seeds: (), lambda seeds: (seeds[0], seeds[0]),
    lambda seeds: (replace(seeds[0], document_id=C),),
    lambda seeds: (replace(seeds[0], include_context=1),),
    lambda seeds: (replace(seeds[0], label="no_expected_match"),),
    lambda seeds: (replace(seeds[0], expected=(coordinate(A, 2, 1),)),),
    lambda seeds: (replace(seeds[0], expected=(coordinate(A, 1, 99),)),),
])
def test_invalid_seed_labels_fail_before_plan_generation(scenario, change):
    left, right, seeds, pairs, _ = scenario
    with pytest.raises(bundle.BundleError):
        relabel.build_plan(left, right, OLD_LABELS_HASH, change(seeds), pairs, page)


def test_plan_size_budget(scenario, monkeypatch):
    left, right, seeds, pairs, _ = scenario
    monkeypatch.setattr(relabel, "MAX_PLAN_BYTES", 10)
    with pytest.raises(bundle.BundleError):
        relabel.build_plan(left, right, OLD_LABELS_HASH, seeds, pairs, page)


def test_label_output_size_budget(scenario, monkeypatch):
    _, _, seeds, _, _ = scenario
    monkeypatch.setattr(relabel, "MAX_LABEL_BYTES", 10)
    with pytest.raises(bundle.BundleError):
        apply(scenario, decision(seeds[0]))
