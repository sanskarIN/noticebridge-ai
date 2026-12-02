"""Selection and review queue invariants, including independent decision disagreement."""

import json
from dataclasses import replace

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_relocation as move
from noticebridge import chat_collection_relocation_selection as select

A, B = "a" * 64, "b" * 64
SECRET = "Private exact quotation"


def coord(key, ordinal):
    return move.Coordinate(key, 1, ordinal)


def corpus(key, marker, values):
    return move.Corpus(marker * 64, (move.Document(key, tuple(
        move.Fragment(coord(key, index), text) for index, text in enumerate(values, 1)
    ), True),))


@pytest.fixture
def scenario():
    old = corpus(A, "e", [SECRET, "Repeat", "Missing", "Repeat", "Other"])
    new = corpus(B, "f", [SECRET, "Repeat", "Repeat", "Other"])
    references = tuple(move.Reference(coord(A, n), "annotation") for n in range(1, 6))
    plan = move.plan_relocation(old, new, (move.Pair(A, B),), references)
    return plan, new


def choices(plan, *pairs):
    return select.selection_bytes(bundle.digest(bundle.canonical_json(plan)), tuple(
        select.Decision(coord(A, old), None if target is None else coord(B, target))
        for old, target in pairs
    ))


def test_queue_explicit_choices_without_transferring_old_status_or_note(scenario):
    plan, new = scenario
    raw = choices(plan, (2, 3), (1, 1), (3, None))
    rows, report = select.queue_reviews(plan, raw, new)
    assert [row.coordinate for row in rows] == [coord(B, 1), coord(B, 3)]
    assert all(row.status == "needs_followup" and row.note == "" for row in rows)
    assert rows[0].text_sha256 == bundle.digest(SECRET.encode())
    assert report["queued"] == 2
    assert report["skipped"] == 1
    assert report["undecided"] == 2
    assert report["decided"] == 3
    assert report["output_entries"] == 2
    for key in ("authority_verified", "semantic_equivalence_verified", "human_review_completed",
                "previous_approval_transferred", "previous_evaluation_reused"):
        assert report[key] is False
    assert SECRET.encode() not in bundle.canonical_json(report)


def test_preserve_existing_target_review_order_and_status(scenario):
    plan, new = scenario
    existing = (
        select.Review(coord(B, 4), bundle.digest(b"Other"), "unreviewed", "Existing note"),
        select.Review(coord(B, 1), bundle.digest(SECRET.encode()), "reviewed_manually", "Keep me"),
    )
    rows, report = select.queue_reviews(plan, choices(plan, (1, 1), (2, 2)), new, existing)
    assert rows[:2] == existing
    assert rows[2].coordinate == coord(B, 2)
    assert report["already_present"] == 1
    assert report["queued"] == 1
    assert report["preserved_coordinates"] == [coord(B, 1).wire()]
    assert b"Keep me" not in bundle.canonical_json(report)


def test_no_implicit_queueing(scenario):
    plan, new = scenario
    rows, report = select.queue_reviews(plan, choices(plan), new)
    assert not rows
    assert report["queued"] == 0
    assert report["undecided"] == 5


@pytest.mark.parametrize("rows", [[(1, 2)], [(3, 1)], [(2, 1)], [(9, None)], [(1, 99)]])
def test_cannot_queue_non_candidate_or_skip_nonexistent_source(scenario, rows):
    plan, new = scenario
    with pytest.raises(bundle.BundleError):
        select.queue_reviews(plan, choices(plan, *rows), new)


@pytest.mark.parametrize("rows", [[(1, 1), (1, None)], [(2, 2), (4, 2)]])
def test_reject_duplicate_source_or_target(scenario, rows):
    plan, _ = scenario
    with pytest.raises(bundle.BundleError):
        choices(plan, *rows)


@pytest.mark.parametrize("mutation", [
    lambda v: v.update(authority_verified=True), lambda v: v.update(version=True),
    lambda v: v.update(policy="verified"), lambda v: v.update(plan_sha256="0" * 64),
    lambda v: v.update(extra=1), lambda v: v.update(decisions={}),
    lambda v: v["decisions"].reverse(),
    lambda v: v["decisions"][0].update(action="skip"),
    lambda v: v["decisions"][0].update(action="approve"),
    lambda v: v["decisions"][0].update(target=None),
    lambda v: v["decisions"][0]["source"].update(page=True),
    lambda v: v["decisions"][0]["target"].update(ordinal=1.0),
    lambda v: v["decisions"][0].update(note="hidden"),
    lambda v: v["decisions"].append(v["decisions"][0]),
])
def test_strict_selection_schema(scenario, mutation):
    plan, new = scenario
    value = json.loads(choices(plan, (1, 1), (3, None)))
    mutation(value)
    with pytest.raises(bundle.BundleError):
        select.queue_reviews(plan, bundle.canonical_json(value), new)


@pytest.mark.parametrize("raw", [b"{}", b"[]", b"\xff", b'{"version":1,"version":1}',
                                 b'{"x": NaN}', b'\x00'])
def test_invalid_selection_bytes(scenario, raw):
    plan, _ = scenario
    with pytest.raises(bundle.BundleError):
        select.parse_selection(raw, bundle.digest(bundle.canonical_json(plan)))


def test_changed_target_snapshot_hash_or_text_rejected(scenario):
    plan, new = scenario
    raw = choices(plan, (1, 1))
    with pytest.raises(bundle.BundleError):
        select.queue_reviews(plan, raw, replace(new, sha256="0" * 64))
    changed = corpus(B, "f", ["changed", "Repeat", "Repeat", "Other"])
    with pytest.raises(bundle.BundleError):
        select.queue_reviews(plan, raw, changed)


@pytest.mark.parametrize("change", [
    lambda r: replace(r, status="approved"), lambda r: replace(r, note="\x00"),
    lambda r: replace(r, note="𐀀" * 251), lambda r: replace(r, note="\ud800"),
    lambda r: replace(r, note=None), lambda r: replace(r, text_sha256="0" * 64),
    lambda r: replace(r, coordinate=coord(A, 1)), lambda r: replace(r, coordinate=coord(B, 99)),
])
def test_existing_notebook_is_bound_to_exact_target_text(scenario, change):
    plan, new = scenario
    existing = select.Review(coord(B, 1), bundle.digest(SECRET.encode()), "unreviewed", "")
    with pytest.raises(bundle.BundleError):
        select.queue_reviews(plan, choices(plan), new, (change(existing),))


def test_review_limit_preserves_old_entries_and_refuses_overflow(scenario, monkeypatch):
    plan, new = scenario
    existing = select.Review(coord(B, 1), bundle.digest(SECRET.encode()), "unreviewed", "")
    monkeypatch.setattr(select, "MAX_REVIEWS", 1)
    rows, _ = select.queue_reviews(plan, choices(plan, (1, 1)), new, (existing,))
    assert rows == (existing,)
    with pytest.raises(bundle.BundleError):
        select.queue_reviews(plan, choices(plan, (2, 2)), new, (existing,))


def test_reconciliation_keeps_only_explicit_agreements(scenario):
    plan, new = scenario
    first = choices(plan, (1, 1), (2, 2), (3, None), (4, None))
    second = choices(plan, (1, 1), (2, 3), (3, None), (5, 4))
    result, report = select.reconcile_selections(plan, first, second)
    assert result == choices(plan, (1, 1), (3, None))
    assert report["agreed"] == 2
    assert report["conflicting"] == 1
    assert report["left_only"] == report["right_only"] == 1
    assert report["undecided"] == 3
    assert report["reviewer_independence_verified"] is False
    rows, summary = select.queue_reviews(plan, result, new)
    assert len(rows) == summary["queued"] == 1
    assert rows[0].coordinate == coord(B, 1)


def test_reconciliation_rejects_even_identical_fabricated_decisions(scenario):
    plan, _ = scenario
    first = choices(plan, (1, 2))
    with pytest.raises(bundle.BundleError):
        select.reconcile_selections(plan, first, first)


def test_reconciliation_symmetric_output(scenario):
    plan, _ = scenario
    first = choices(plan, (1, 1), (2, 2))
    second = choices(plan, (1, 1), (2, 3))
    assert select.reconcile_selections(plan, first, second)[0] == select.reconcile_selections(
        plan, second, first)[0]
