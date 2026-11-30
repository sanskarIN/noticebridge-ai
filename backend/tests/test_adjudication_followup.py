"""Source-correction handoff after replaying independent third-review decisions."""

import copy
import json
from pathlib import Path

import pytest

from noticebridge.adjudication_followup import (
    FOLLOWUP_KIND,
    FollowupError,
    build_followup,
    safe_followup_summary,
)
from noticebridge.review_wire import canonical_digest
from noticebridge.stability_inspection_adjudication import resolve_adjudication

ROOT = Path(__file__).resolve().parents[2] / "devtools" / "stability-inspection"
NAMES = ("index", "first-round", "blank", "done", "result")


def inputs():
    return [json.loads((ROOT / f"adjudicator-{name}.json").read_text()) for name in NAMES]


def make(quote="present", meaning="same_requirement", *, change_index=0):
    values = inputs()
    values[3]["answers"][change_index]["quotation_check"] = quote
    values[3]["answers"][change_index]["meaning_check"] = meaning
    values[4] = resolve_adjudication(*values[:4])
    return values


def output(quote="present", meaning="same_requirement"):
    return build_followup(*make(quote, meaning))


def test_python_fixture_uses_two_source_review_cases():
    queue = build_followup(*inputs())
    assert queue["kind"] == FOLLOWUP_KIND
    assert queue["schema_version"] == 1
    assert queue["case_count"] == 2
    assert queue["source_locator_count"] >= 2
    assert queue["counts"]["publisher_verification_only"] == 2
    assert queue["human_followup_required"] is True
    assert queue["official_authority_verified"] is False
    assert queue["release_approved"] is False


def test_followup_has_stable_chain_to_exact_third_round():
    values = inputs()
    queue = build_followup(*values)
    assert queue["third_round_sha256"] == canonical_digest(values[4])
    assert queue["first_round_sha256"] == values[0]["first_round_sha256"]
    assert queue["source_fingerprints"] == values[0]["source_fingerprints"]
    assert queue["analysis_series_sha256"] == values[0]["analysis_series_sha256"]


def test_quote_free_queue_contains_only_source_hashes_and_page_locators():
    values = inputs()
    queue = build_followup(*values)
    raw = json.dumps(queue, ensure_ascii=False)
    for case in values[2]["cases"]:
        assert case["case_id"] in raw
        for ref in case["source_references"]:
            assert ref["quote_sha256"] in raw
            assert ref["quote"] not in raw
    for answer in values[3]["answers"]:
        if answer["note"]:
            assert answer["note"] not in raw
    assert "source_references" not in raw
    assert "source_quote" not in raw


def test_no_automatic_release_after_both_cases_have_source_matches():
    queue = build_followup(*inputs())
    assert queue["counts"]["source_correction"] == 0
    assert queue["counts"]["additional_source_inspection"] == 0
    assert queue["cases"][0]["group"] == "publisher_verification_only"
    assert all(row["requires_manual_action"] for row in queue["cases"])
    assert all(not row["issuer_authenticity_verified"] for row in queue["cases"])
    assert all(not row["ready_for_release"] for row in queue["cases"])


def test_absent_printed_quote_requests_source_correction():
    queue = output(quote="absent")
    assert queue["counts"]["source_correction"] == 1
    row = queue["cases"][0]
    assert row["recorded_human_outcome"] == "adjudicated_source_issue"
    assert row["group"] == "source_correction"
    assert "quote_not_present_on_page" in row["reason_flags"]
    assert "publisher_authenticity_not_checked" in row["reason_flags"]


def test_different_requirement_requests_source_correction():
    queue = output(meaning="different_requirement")
    assert queue["counts"]["source_correction"] == 1
    row = queue["cases"][0]
    assert "different_requirement_scope" in row["reason_flags"]
    assert "quote_not_present_on_page" not in row["reason_flags"]


def test_both_printed_defects_are_recorded_in_the_same_source_case():
    queue = output("absent", "different_requirement")
    row = queue["cases"][0]
    assert row["reason_flags"] == [
        "quote_not_present_on_page",
        "different_requirement_scope",
        "publisher_authenticity_not_checked",
    ]


def test_uncertain_quote_requires_additional_human_source_inspection():
    queue = output(quote="uncertain")
    assert queue["counts"]["additional_source_inspection"] == 1
    assert queue["cases"][0]["group"] == "additional_source_inspection"
    assert queue["cases"][0]["reason_flags"][0] == "quote_uncertain"


def test_uncertain_requirement_scope_requires_additional_inspection():
    queue = output(meaning="uncertain")
    assert queue["counts"]["additional_source_inspection"] == 1
    assert "requirement_scope_uncertain" in queue["cases"][0]["reason_flags"]


def test_combined_uncertainty_is_not_treated_as_confirmed_source_change():
    queue = output("uncertain", "uncertain")
    assert queue["cases"][0]["group"] == "additional_source_inspection"
    assert "quote_uncertain" in queue["cases"][0]["reason_flags"]
    assert "requirement_scope_uncertain" in queue["cases"][0]["reason_flags"]
    assert queue["release_approved"] is False


def test_corrections_sort_before_source_matches_without_changing_case_IDs():
    values = make(quote="absent", change_index=1)
    queue = build_followup(*values)
    assert queue["cases"][0]["group"] == "source_correction"
    assert queue["cases"][0]["case_id"] == values[3]["answers"][1]["case_id"]
    assert queue["cases"][1]["group"] == "publisher_verification_only"
    assert queue["case_count"] == len(queue["cases"])


def test_uncertainty_sorts_after_defect_but_before_publisher_verification():
    values = inputs()
    values[3]["answers"][0]["quotation_check"] = "uncertain"
    values[3]["answers"][1]["quotation_check"] = "absent"
    values[4] = resolve_adjudication(*values[:4])
    queue = build_followup(*values)
    assert [row["group"] for row in queue["cases"]] == [
        "source_correction",
        "additional_source_inspection",
    ]


def test_repeated_import_gives_identical_followup_digests():
    first = build_followup(*inputs())
    second = build_followup(*inputs())
    assert first == second
    assert canonical_digest(first) == canonical_digest(second)


def test_safe_summary_has_no_case_ID_or_pdf_quote():
    queue = output("uncertain")
    summary = safe_followup_summary(queue)
    assert summary["case_count"] == 2
    assert summary["counts"] == queue["counts"]
    assert summary["official_authority_verified"] is False
    assert summary["release_approved"] is False
    payload = json.dumps(summary)
    for case in queue["cases"]:
        assert case["case_id"] not in payload
        assert case["evidence_sha256"] not in payload
    assert "source_locators" not in payload


def test_safe_summary_copies_counters():
    queue = output("absent")
    summary = safe_followup_summary(queue)
    summary["counts"]["source_correction"] = 0
    assert queue["counts"]["source_correction"] == 1


def test_no_saved_adjudication_result_is_accepted_if_body_changed():
    values = inputs()
    values[4]["counts"]["adjudicated_source_match"] = 0
    with pytest.raises(FollowupError, match="Saved adjudication differs"):
        build_followup(*values)


def test_missing_adjudication_result_is_not_recomputed_as_self_approved():
    values = inputs()
    with pytest.raises(FollowupError):
        build_followup(*values[:4], None)


@pytest.mark.parametrize(
    "location,edit",
    [
        (0, lambda v: v.update(release_approved=True)),
        (0, lambda v: v.update(source_fingerprints={"original": "f" * 64})),
        (0, lambda v: v["cases"][0].update(evidence_sha256="f" * 64)),
        (1, lambda v: v.update(release_approved=True)),
        (1, lambda v: v["outcomes"][0].update(outcome="agreement")),
        (2, lambda v: v.update(reviewer_slot="reviewer-a")),
        (2, lambda v: v["cases"][0]["source_references"][0].update(quote="untrusted")),
        (3, lambda v: v.update(completed=False)),
        (3, lambda v: v["answers"][0].update(source_visually_inspected=False)),
        (3, lambda v: v["answers"][0].update(quotation_check="unanswered")),
        (3, lambda v: v["answers"][0].update(meaning_check="unanswered")),
        (4, lambda v: v.update(official_authority_verified=True)),
        (4, lambda v: v.update(release_approved=True)),
        (4, lambda v: v["outcomes"][0].update(needs_source_correction=True)),
        (4, lambda v: v["outcomes"][0].update(case_id="inspection-" + "0" * 24)),
    ],
)
def test_tampering_any_adjudication_boundary_fails_closed(location, edit):
    values = inputs()
    edit(values[location])
    with pytest.raises(FollowupError):
        build_followup(*values)


def test_rejects_nonfinite_extra_field_in_saved_third_result():
    values = inputs()
    values[4]["confidence"] = float("nan")
    with pytest.raises(FollowupError):
        build_followup(*values)


def test_rejects_reported_first_review_with_duplicate_case_ID():
    values = inputs()
    values[1]["outcomes"][0]["case_id"] = values[1]["outcomes"][1]["case_id"]
    with pytest.raises(FollowupError):
        build_followup(*values)


def test_rejects_unbounded_source_reference_expansion():
    values = inputs()
    values[2]["cases"][0]["source_references"] *= 100
    with pytest.raises(FollowupError):
        build_followup(*values)


def test_rejects_completed_answer_reordered_across_source_cases():
    values = inputs()
    values[3]["answers"].reverse()
    with pytest.raises(FollowupError):
        build_followup(*values)


def test_followup_does_not_modify_any_of_the_five_private_inputs():
    values = inputs()
    copies = copy.deepcopy(values)
    build_followup(*values)
    assert values == copies


def test_safe_summary_rejects_invalid_release_flag():
    queue = output()
    queue["release_approved"] = True
    with pytest.raises(FollowupError):
        safe_followup_summary(queue)


def test_safe_summary_rejects_invalid_issuer_authority():
    queue = output()
    queue["official_authority_verified"] = True
    with pytest.raises(FollowupError):
        safe_followup_summary(queue)


def test_safe_summary_rejects_mismatched_counts():
    queue = output()
    queue["counts"]["source_correction"] = 100
    with pytest.raises(FollowupError):
        safe_followup_summary(queue)


def test_safe_summary_rejects_bool_as_count():
    queue = output()
    queue["counts"]["publisher_verification_only"] = True
    with pytest.raises(FollowupError):
        safe_followup_summary(queue)


def test_safe_summary_rejects_fabricated_count_type():
    queue = output()
    queue["case_count"] = "two"
    with pytest.raises(FollowupError):
        safe_followup_summary(queue)


def test_safe_summary_rejects_unknown_category():
    queue = output()
    queue["counts"]["invented_release_ready"] = 2
    with pytest.raises(FollowupError):
        safe_followup_summary(queue)
