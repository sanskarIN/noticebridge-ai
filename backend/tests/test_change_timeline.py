"""Review-only timeline: ambiguous PDF values never become official deadlines."""

from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from noticebridge.change_timeline import (
    TimelineError,
    _valid_canonical,
    review_in_date_window,
    sort_review_events,
    timeline_from_report,
)


def item(
    kind="date",
    old="2026-12-20",
    new="2026-12-25",
    *,
    original_raw="20 December 2026",
    revised_raw="25 December 2026",
    outcome="changed",
    confidence="parsed",
):
    return SimpleNamespace(
        kind=kind,
        outcome=outcome,
        original=SimpleNamespace(raw=original_raw, canonical=old, confidence=confidence),
        revised=SimpleNamespace(raw=revised_raw, canonical=new, confidence=confidence),
    )


def evidence(role, quote, *, page=1, extraction="native"):
    return SimpleNamespace(
        document_id=role,
        filename=f"{role}.pdf",
        page=page,
        text=quote,
        extraction_method=extraction,
    )


def finding(
    fid="f1",
    *,
    category="deadline",
    status="confirmed_change",
    method="deterministic",
    delta=None,
    old=None,
    new=None,
):
    return SimpleNamespace(
        id=fid,
        category=category,
        status=status,
        match_method=method,
        original=old if old is not None else evidence("original", "Old deadline 20 December 2026"),
        revised=new if new is not None else evidence("revised", "New deadline 25 December 2026"),
        field_changes=[delta if delta is not None else item()],
        authority_verified=False,
    )


def report(*findings):
    docs = [
        SimpleNamespace(
            id=role,
            filename=f"{role}.pdf",
            page_count=2,
            sha256=hashlib.sha256(role.encode()).hexdigest(),
        )
        for role in ("original", "revised")
    ]
    return SimpleNamespace(documents=docs, findings=list(findings or [finding()]))


def first_event(source=None):
    return timeline_from_report(source or report())["events"][0]


def test_confirmed_date_delta_is_still_manual_review_only():
    event = first_event()
    assert event["value"]["original_canonical"] == "2026-12-20"
    assert event["value"]["revised_canonical"] == "2026-12-25"
    assert event["calendar_day_delta"] == 5
    assert event["event_type"] == "date_delta_review"
    assert event["human_review_required"] and not event["authority_verified"]
    assert event["review_priority"] == "high_review"
    assert any("authority" in reason for reason in event["review_reasons"])


def test_fee_delta_does_not_claim_exact_payment_liability():
    changed = item(
        "amount", "INR 100.00", "INR 150.00", original_raw="Rs 100", revised_raw="Rs 150"
    )
    event = first_event(report(finding(category="fee", delta=changed)))
    assert event["event_type"] == "fee_delta_review"
    assert event["calendar_day_delta"] is None
    assert event["review_priority"] == "standard_review"
    assert any("fee class" in reason for reason in event["review_reasons"])


def test_time_delta_does_not_infer_timezone_or_day():
    changed = item("time", "10:30", "12:45", original_raw="10:30", revised_raw="12:45")
    event = first_event(report(finding(category="time", delta=changed)))
    assert event["event_type"] == "time_delta_review"
    assert event["calendar_day_delta"] is None
    assert any("time zone" in reason for reason in event["review_reasons"])


def test_uncertain_numeric_dates_do_not_produce_a_day_delta():
    changed = item(
        "date",
        None,
        None,
        original_raw="02/03/2026",
        revised_raw="03/04/2026",
        outcome="uncertain",
        confidence="ambiguous",
    )
    event = first_event(report(finding(status="possible_change", delta=changed)))
    assert event["calendar_day_delta"] is None
    assert event["review_priority"] == "critical_review"
    assert event["value"]["syntactically_parsed"] is False
    assert event["event_type"] == "uncertain_field_review"


def test_ocr_sources_always_require_critical_review():
    old = evidence("original", "Old deadline", extraction="ocr")
    event = first_event(report(finding(old=old)))
    assert event["review_priority"] == "critical_review"
    assert any("OCR" in reason for reason in event["review_reasons"])


def test_semantic_proposal_is_never_misrepresented_as_confirmed_pair():
    candidate = finding(status="possible_change", method="semantic_proposal")
    event = first_event(report(candidate))
    assert event["review_priority"] == "high_review"
    assert any("model pairing" in reason for reason in event["review_reasons"])


def test_explicit_amendment_still_requires_source_review():
    event = first_event(report(finding(status="possible_change", method="explicit_amendment")))
    assert any("explicit amendment" in reason for reason in event["review_reasons"])
    assert event["review_priority"] == "high_review"


def test_contradiction_is_reviewed_before_normal_change():
    events = timeline_from_report(report(finding("f1"), finding("f2", status="contradiction")))
    assert sort_review_events(events)[0]["finding_id"] == "f2"
    assert sort_review_events(events)[0]["review_priority"] == "critical_review"


def test_no_field_changes_remain_counted_as_text_only_not_deadline():
    source = finding()
    source.field_changes = []
    result = timeline_from_report(report(source))
    assert result["summary"]["matched_text_only"] == 1
    assert result["summary"]["total_events"] == 0
    assert not result["authority_verified"] and not result["is_official_calendar"]


def test_same_syntactic_value_is_optional_and_not_called_a_change():
    unchanged = item("date", "2026-12-20", "2026-12-20", outcome="same_value")
    source = report(finding(delta=unchanged))
    assert timeline_from_report(source)["events"] == []
    full = timeline_from_report(source, include_same_value=True)
    assert full["events"][0]["event_type"] == "same_syntactic_value_review"
    assert full["summary"]["changed_dates"] == 0


def test_ids_are_deterministic_for_repeated_projection_and_unique_across_fields():
    first = finding()
    second = copy.deepcopy(first)
    second.id = "f2"
    output1 = timeline_from_report(report(first, second))
    output2 = timeline_from_report(report(first, second))
    assert output1 == output2
    assert output1["events"][0]["event_id"] != output1["events"][1]["event_id"]


def test_source_quotation_is_hashed_and_not_copied_into_calendar_event():
    text = "Private name XYZ and deadline 20 December 2026"
    result = timeline_from_report(report(finding(old=evidence("original", text))))
    assert result["events"][0]["original_source"]["quote_sha256"] == (
        hashlib.sha256(text.encode()).hexdigest()
    )
    assert text not in json.dumps(result)


def test_date_window_includes_endpoints_and_excludes_other_types():
    outside = finding("f2", delta=item("date", "2026-10-20", "2027-01-25"))
    fee = finding("f3", category="fee", delta=item("amount", "INR 20.00", "INR 25.00"))
    timeline = timeline_from_report(report(finding(), outside, fee))
    values = review_in_date_window(timeline, first="2026-12-25", last="2026-12-25")
    assert [event["finding_id"] for event in values] == ["f1"]
    assert not any(event["finding_id"] == "f3" for event in values)


def test_event_budget_reports_exact_count_excluded_without_padding():
    source = report(*(finding(f"f{i}") for i in range(20)))
    timeline = timeline_from_report(source, max_events=3)
    assert len(timeline["events"]) == 3
    assert timeline["excluded_due_to_budget"] == 17
    assert timeline["summary"]["total_events"] == 3


def test_multiple_value_changes_from_same_finding_keep_separate_identity():
    entry = finding()
    entry.field_changes.append(
        item("time", "11:00", "13:30", original_raw="11:00", revised_raw="13:30")
    )
    timeline = timeline_from_report(report(entry))
    assert [e["value"]["value_kind"] for e in timeline["events"]] == ["date", "time"]
    assert len({e["event_id"] for e in timeline["events"]}) == 2


def test_policy_value_kinds_remain_review_only_timeline_events():
    percentage = item(
        "percentage",
        "60",
        "65",
        original_raw="60%",
        revised_raw="65%",
    )
    age = item("age", "18", "21", original_raw="18 years", revised_raw="21 years")
    qualification = item(
        "qualification", "btech", "mtech", original_raw="B.Tech", revised_raw="M.Tech"
    )
    experience = item(
        "experience", "24", "36", original_raw="2 years", revised_raw="3 years"
    )
    count = item("count", "120", "150", original_raw="120", revised_raw="150")
    modality = item(
        "modality",
        "required",
        "permitted",
        original_raw="must",
        revised_raw="may",
    )
    source = report(
        finding("f1", category="eligibility", delta=percentage),
        finding("f2", category="eligibility", delta=age),
        finding("f3", category="eligibility", delta=qualification),
        finding("f4", category="eligibility", delta=experience),
        finding("f5", category="vacancy", delta=count),
        finding("f6", category="instruction", delta=modality),
    )
    events = timeline_from_report(source)["events"]
    assert [event["event_type"] for event in events] == [
        "eligibility_percentage_review",
        "eligibility_age_review",
        "eligibility_qualification_review",
        "eligibility_experience_review",
        "vacancy_count_review",
        "instruction_modality_review",
    ]
    assert all(event["review_priority"] == "high_review" for event in events)
    assert all(event["human_review_required"] for event in events)
    assert any("stricter" in reason for reason in events[0]["review_reasons"])
    assert any("equivalent" in reason for reason in events[2]["review_reasons"])
    assert any("reservation scope" in reason for reason in events[4]["review_reasons"])
    assert any("legal force" in reason for reason in events[5]["review_reasons"])


def test_exam_date_is_supported_without_becoming_official_calendar():
    source = report(
        finding(
            category="exam_date",
            delta=item(
                "date",
                "2027-05-01",
                "2027-05-03",
                original_raw="1 May 2027",
                revised_raw="3 May 2027",
            ),
        )
    )
    timeline = timeline_from_report(source)
    assert timeline["events"][0]["calendar_day_delta"] == 2
    assert timeline["events"][0]["category"] == "exam_date"
    assert timeline["is_official_calendar"] is False


def test_policy_canonical_values_are_strictly_validated():
    assert _valid_canonical("percentage", "0")
    assert _valid_canonical("percentage", "72.50")
    assert _valid_canonical("percentage", "100")
    assert not _valid_canonical("percentage", "100.01")
    assert not _valid_canonical("percentage", "-1")
    assert _valid_canonical("age", "0")
    assert _valid_canonical("age", "150")
    assert not _valid_canonical("age", "151")
    assert not _valid_canonical("age", "018")
    assert _valid_canonical("count", "125000")
    assert not _valid_canonical("count", "01")
    assert _valid_canonical("experience", "36")
    assert not _valid_canonical("experience", "1201")
    assert _valid_canonical("qualification", "btech")
    assert _valid_canonical("qualification", "senior_secondary")
    assert not _valid_canonical("qualification", "any degree")
    for value in ("required", "permitted", "optional", "prohibited"):
        assert _valid_canonical("modality", value)
    assert not _valid_canonical("modality", "mandatory")


def test_canonical_date_is_validated_as_calendar_date_not_just_regex():
    assert _valid_canonical("date", "2026-02-28")
    assert not _valid_canonical("date", "2026-02-29")
    assert not _valid_canonical("date", "20/03/2026")
    assert not _valid_canonical("date", True)
    assert _valid_canonical("time", "23:59")
    assert not _valid_canonical("time", "24:00")
    assert _valid_canonical("amount", "INR 123456.78")
    assert not _valid_canonical("amount", "INR -100.00")
    assert not _valid_canonical("amount", "USD 100.00")


@pytest.mark.parametrize(
    "update",
    [
        {"kind": "fake"},
        {"outcome": "maybe"},
        {"kind": "date", "outcome": "changed", "original": None},
    ],
)
def test_malformed_delta_is_rejected(update):
    delta = item()
    for key, value in update.items():
        setattr(delta, key, value)
    with pytest.raises(TimelineError):
        timeline_from_report(report(finding(delta=delta)))


@pytest.mark.parametrize(
    ("old", "new", "outcome"),
    [
        ("2026-12-20", "2026-12-20", "changed"),
        ("2026-12-20", "2026-12-25", "same_value"),
        (None, "2026-12-25", "changed"),
        ("2026-02-29", "2026-12-25", "changed"),
        ("2026-12-20", "9999-99-99", "changed"),
    ],
)
def test_inconsistent_parsed_delta_is_not_scheduled(old, new, outcome):
    delta = item("date", old, new, outcome=outcome)
    with pytest.raises(TimelineError):
        timeline_from_report(report(finding(delta=delta)))


@pytest.mark.parametrize("field", ["status", "match_method", "category", "authority_verified"])
def test_unknown_or_unverified_finding_structure_fails_closed(field):
    source = finding()
    setattr(source, field, True)
    with pytest.raises(TimelineError):
        timeline_from_report(report(source))


def test_source_role_mismatch_is_rejected():
    misplaced = evidence("revised", "Source quote")
    with pytest.raises(TimelineError, match="role"):
        timeline_from_report(report(finding(old=misplaced)))


def test_source_page_out_of_range_is_rejected():
    too_far = evidence("revised", "Text", page=9)
    with pytest.raises(TimelineError, match="page"):
        timeline_from_report(report(finding(new=too_far)))


def test_filename_mismatch_is_rejected():
    bad = evidence("original", "Text")
    bad.filename = "swapped.pdf"
    with pytest.raises(TimelineError, match="filename"):
        timeline_from_report(report(finding(old=bad)))


def test_source_sha256_field_cannot_be_unknown_or_uppercase():
    data = report()
    data.documents[0].sha256 = "0" * 63 + "G"
    with pytest.raises(TimelineError, match="fingerprints"):
        timeline_from_report(data)


def test_duplicate_finding_id_fails_closed():
    with pytest.raises(TimelineError, match="Duplicate"):
        timeline_from_report(report(finding("same"), finding("same")))


@pytest.mark.parametrize(
    ("first", "last"),
    [
        ("2026-12-30", "2026-12-01"),
        ("2026-02-29", "2026-12-30"),
        ("invalid", "2026-12-30"),
        ("2026-12-01", "tomorrow"),
    ],
)
def test_bad_date_window_fails_closed(first, last):
    with pytest.raises(TimelineError):
        review_in_date_window(timeline_from_report(report()), first=first, last=last)


def test_report_source_order_is_not_inferred_from_filename():
    input_report = report()
    input_report.documents.reverse()
    with pytest.raises(TimelineError, match="ordered"):
        timeline_from_report(input_report)


def test_report_cannot_relabel_proposals_as_official_calendar():
    output = timeline_from_report(report())
    assert not output["can_determine_user_eligibility"]
    assert output["summary"]["events_requiring_review"] == 1
    assert output["summary"]["authority_verified"] is False
    assert output["events"][0]["human_review_required"] is True
