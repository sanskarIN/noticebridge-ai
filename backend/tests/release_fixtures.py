"""Synthetic holdout source and reviewer fixtures for release-gate regression.

All sample notices and reviewers are fictional. The fixtures deliberately do
not assert genuine issuer provenance, third-party review, or acceptance status.
"""

from __future__ import annotations

from test_review_packets import filled_submission, report

from noticebridge.corpus_registry import (
    append_source,
    freeze_registry,
    make_source,
    new_registry,
)
from noticebridge.release_gate import (
    Thresholds,
    blank_candidate,
    default_thresholds,
    make_plan,
)
from noticebridge.review_packets import build_packet
from noticebridge.review_reconcile import reconcile


def source_packet():
    source_report = report()
    # Both source roles on two originally single-sided cases for a controlled
    # multi-class classification fixture (not claimed genuine notice text).
    from test_review_packets import source

    source_report.findings[2].revised = source("revised", "Submit via the updated portal", page=3)
    source_report.findings[3].original = source("original", "Present the admission ticket", page=3)
    return build_packet(source_report)


def human_reviews(*, second_same: bool = True, key: bool = True, adjudicate: bool = False):
    packet, coordinator, _ = source_packet()
    first = filled_submission(packet, "Reviewer_A")
    second = filled_submission(packet, "Reviewer_B")
    if not second_same:
        second["decisions"][0].update(
            relation="same_requirement", change_kind="none", inspection="both_pages_checked"
        )
    adjudication = None
    if adjudicate and not second_same:
        from noticebridge.review_reconcile import adjudication_form

        adjudication = adjudication_form(packet, first, second, "Adjudicator_C")
        adjudication["independence_attested"] = True
        for row in adjudication["decisions"]:
            row.update(
                relation="material_change",
                change_kind="deadline",
                inspection="both_pages_checked",
                note="Manually checked PDFs",
            )
    return reconcile(
        packet,
        first,
        second,
        coordinator_key=coordinator if key else None,
        adjudication=adjudication,
    )


def corpus_with_pair(*, rights="permission_safe", extra_issuer=True):
    reconciliation = human_reviews()
    result = new_registry()
    for role in ("original", "revised"):
        entry = make_source(
            issuer_id="university",
            event_family="exam-2026",
            notice_role=role,
            cohort="holdout",
            sha256=reconciliation["source_fingerprints"][role],
            pdf_bytes=800,
            page_count=5,
            source_filename=f"{role}.pdf",
            source_url="https://university.edu.in/fake-exam.pdf",
            retrieved_on="2026-11-30",
            rights=rights,
            permission_note="Fictional reviewer permission to reuse the example",
        )
        result = append_source(result, entry)
    if extra_issuer:
        second = make_source(
            issuer_id="college",
            event_family="exam-2025",
            notice_role="standalone",
            cohort="holdout",
            sha256="f" * 64,
            pdf_bytes=700,
            page_count=1,
            source_filename="second.pdf",
            source_url="https://college.edu.in/fake-event.pdf",
            retrieved_on="2026-11-30",
            rights=rights,
            permission_note="Fictional reviewer permission to reuse the example",
        )
        result = append_source(result, second)
    return freeze_registry(result)


def relaxed_thresholds() -> Thresholds:
    from dataclasses import replace

    return replace(
        default_thresholds(),
        min_heldout_event_families=1,
        min_heldout_issuers=1,
        min_independently_reviewed_cases=1,
        max_unresolved_human_cases=2,
        min_confirmed_pair_precision=0,
        min_material_change_recall=0,
        max_unsupported_confirmed_changes=5,
        min_question_precision=0,
        min_question_recall=0,
        min_question_citation_precision=0,
        min_source_search_precision=0,
        min_source_search_recall=0,
        max_wrong_source_pages=10,
        require_manual_windows_smoke=False,
        require_threat_model_review=False,
        require_demo_permissions=False,
        require_four_ci_jobs=False,
    )


def inputs(*, thresholds: Thresholds | None = None):
    registry = corpus_with_pair()
    plan = make_plan(
        registry,
        candidate_reference="fictional-release-0.1",
        thresholds=thresholds or relaxed_thresholds(),
    )
    candidate = blank_candidate(plan=plan, registry=registry)
    candidate["question_evaluation"] = {
        "measured": True,
        "exact_id_precision": 1.0,
        "exact_id_recall": 1.0,
        "citation_precision": 1.0,
        "authority_violation_count": 0,
    }
    candidate["source_search_evaluation"] = {
        "measured": True,
        "exact_page_precision": 1.0,
        "exact_page_recall": 1.0,
        "wrong_page_citations": 0,
    }
    return registry, plan, candidate, [human_reviews()]
