"""Audit evidence stability across a series of saved comparisons of the same PDFs.

This module detects *analytical drift*, not real-world notice amendments.  All
inputs must refer to identical source PDF SHA-256 values and page counts.  It
compares stable quotation/position identities rather than transient finding IDs.

Human review marks only carry from the first report to the latest report when
one exact evidence identity with one unchanged conclusion occurs in EVERY run.
There is no automatic human attestation, source authentication, or release gate.
Outputs contain only hashes, page numbers, finding IDs and machine statuses;
no raw source text, filenames or extraction warnings are copied into results.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from typing import Any

from .comparison_drift import (
    MAX_ROWS,
    DriftError,
    _reviewed_ids,
    _validate_report,
)
from .review_wire import canonical_digest

KIND = "noticebridge-private-comparison-stability"
VERSION = 1
MIN_RUNS = 2
MAX_RUNS = 16
MAX_SOURCE_KEYS = MAX_ROWS
FLAGS = (
    "intermittent_evidence",
    "duplicate_evidence",
    "changed_machine_conclusion",
    "status_changed",
    "matching_method_changed",
    "ocr_needs_review",
    "checklist_membership_changed",
)
SEVERITY = {
    "intermittent_evidence": 4,
    "duplicate_evidence": 5,
    "changed_machine_conclusion": 5,
    "status_changed": 4,
    "matching_method_changed": 3,
    "ocr_needs_review": 2,
    "checklist_membership_changed": 4,
}


class StabilityError(ValueError):
    """Private comparison series cannot be reconciled safely."""


def _require(condition: Any, message: str) -> None:
    if not condition:
        raise StabilityError(message)


def _data(reports: object) -> list[dict]:
    _require(
        type(reports) is list and MIN_RUNS <= len(reports) <= MAX_RUNS,
        "Provide between two and sixteen saved engine reports",
    )
    records = []
    for report in reports:
        try:
            records.append(_validate_report(report))
        except (DriftError, TypeError, OverflowError, RecursionError) as exc:
            raise StabilityError("The series contains an invalid evidence report") from exc
    documents = records[0]["documents"]
    _require(
        all(record["documents"] == documents for record in records),
        "The saved reports do not use identical PDF bytes and page counts",
    )
    return records


def _signals(occurrences: list[dict], run_count: int) -> list[str]:
    by_run: Counter[int] = Counter(x["run"] for x in occurrences)
    signatures = {row["conclusion_sha256"] for row in occurrences}
    statuses = {row["status"] for row in occurrences}
    methods = {row["match_method"] for row in occurrences}
    checklist = {row["checklist"] for row in occurrences}
    signals = []
    if len(by_run) != run_count:
        signals.append("intermittent_evidence")
    if any(count > 1 for count in by_run.values()):
        signals.append("duplicate_evidence")
    if len(signatures) > 1:
        signals.append("changed_machine_conclusion")
    if len(statuses) > 1:
        signals.append("status_changed")
    if len(methods) > 1:
        signals.append("matching_method_changed")
    if any(row["ocr_citation_count"] > 0 for row in occurrences):
        signals.append("ocr_needs_review")
    if len(checklist) > 1:
        signals.append("checklist_membership_changed")
    return [name for name in FLAGS if name in signals]


def _timeline_item(run: int, finding: dict, checklist: set[str]) -> dict:
    return {
        "run": run,
        "finding_id": finding["id"],
        "status": finding["status"],
        "match_method": finding["method"],
        "conclusion_sha256": finding["conclusion_sha256"],
        "checklist": finding["id"] in checklist,
        "ocr_citation_count": finding["ocr_citation_count"],
    }


def _page_queue(items: list[dict], source_documents: list[dict]) -> list[dict]:
    """Aggregate affected page counts, not snippets or unverifiable repairs."""
    values: dict[tuple[str, int], dict] = {}
    for row in items:
        for reference in row["source_pages"]:
            key = (reference["role"], reference["page"])
            if key not in values:
                values[key] = {
                    "role": reference["role"],
                    "page": reference["page"],
                    "distinct_evidence": set(),
                    "risk_flags": set(),
                    "max_severity": 0,
                    "ocr_evidence": set(),
                }
            page = values[key]
            page["distinct_evidence"].add(row["evidence_sha256"])
            page["risk_flags"].update(row["flags"])
            page["max_severity"] = max(page["max_severity"], row["review_priority"])
            if reference["extraction"] == "ocr":
                page["ocr_evidence"].add(row["evidence_sha256"])
    documents = {item["role"]: item for item in source_documents}
    pages = []
    for (role, number), item in values.items():
        _require(
            1 <= number <= documents[role]["page_count"],
            "A reported evidence page exceeds the source PDF",
        )
        pages.append(
            {
                "role": role,
                "page": number,
                "affected_distinct_evidence": len(item["distinct_evidence"]),
                "ocr_evidence": len(item["ocr_evidence"]),
                "max_severity": item["max_severity"],
                "flags": [name for name in FLAGS if name in item["risk_flags"]],
                "source_authority_verified": False,
            }
        )
    pages.sort(
        key=lambda row: (
            -row["max_severity"],
            -row["affected_distinct_evidence"],
            row["role"],
            row["page"],
        )
    )
    return pages


def compare_series(reports: object, *, first_reviewed: object = None) -> dict:
    """Build a deterministic, quote-free analysis of an ordered report history."""
    data = _data(reports)
    run_count = len(data)
    first_findings = {row["id"] for row in data[0]["findings"]}
    try:
        reviewed = _reviewed_ids(first_reviewed, first_findings)
    except DriftError as exc:
        raise StabilityError("Earlier human review selection is invalid") from exc
    by_signature: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    totals = []
    report_digests = []
    for index, report in enumerate(data):
        checklist = set(report["checklist_ids"])
        current_counts = Counter(finding["status"] for finding in report["findings"])
        totals.append(
            {
                "run": index + 1,
                "findings": len(report["findings"]),
                "review_tasks": len(checklist),
                "coverage": report["coverage"],
                "semantic_assistance": report["semantic_assistance"],
                "warning_count": len(report["warning_digests"]),
                "status_counts": {
                    status: current_counts[status]
                    for status in (
                        "confirmed_change",
                        "possible_change",
                        "contradiction",
                        "missing_information",
                    )
                },
            }
        )
        report_digests.append(canonical_digest(report))
        for finding in report["findings"]:
            timeline = _timeline_item(index + 1, finding, checklist)
            by_signature[finding["evidence_sha256"]].append((finding, timeline))
    _require(len(by_signature) <= MAX_SOURCE_KEYS, "Too many distinct source identities")

    rows = []
    carried = []
    stability_counts = Counter()
    risks = Counter()
    first_checklist = set(data[0]["checklist_ids"])
    last_checklist = set(data[-1]["checklist_ids"])
    for key, entries in sorted(by_signature.items()):
        occurrences = [timeline for _, timeline in entries]
        flags = _signals(occurrences, run_count)
        for flag in flags:
            risks[flag] += 1
        stable = not flags
        # Human checklist selections from earlier runs never self-certify a
        # candidate. Uncertain OCR source quotes require a fresh visual review.
        first_matches = [entry for entry in occurrences if entry["run"] == 1]
        final_matches = [entry for entry in occurrences if entry["run"] == run_count]
        if (
            stable
            and len(first_matches) == len(final_matches) == 1
            and first_matches[0]["finding_id"] in reviewed
            and first_matches[0]["finding_id"] in first_checklist
            and final_matches[0]["finding_id"] in last_checklist
        ):
            carried.append(final_matches[0]["finding_id"])
        priority = max((SEVERITY[flag] for flag in flags), default=0)
        newest = max(entries, key=lambda pair: pair[1]["run"])[0]
        row = {
            "evidence_sha256": key,
            "category": newest["category"],
            "presence_count": len(set(x["run"] for x in occurrences)),
            "occurrence_count": len(occurrences),
            "stable_in_all_runs": stable,
            "flags": flags,
            "review_priority": priority,
            "human_review_required": bool(flags),
            "status_history": deepcopy(occurrences),
            "source_pages": deepcopy(newest["source_pages"]),
            "source_authority_verified": False,
        }
        stability_counts["stable" if stable else "unstable"] += 1
        rows.append(row)

    rows.sort(key=lambda row: (-row["review_priority"], row["evidence_sha256"]))
    carried = sorted(set(carried))
    pending_tasks = len(last_checklist - set(carried))
    _require(
        len(carried) <= len(reviewed) and pending_tasks >= 0,
        "The automatic carry-forward budget is inconsistent",
    )
    coverage_changes = any(row["coverage"] != totals[0]["coverage"] for row in totals[1:])
    warnings_changes = any(row["warning_digests"] != data[0]["warning_digests"] for row in data[1:])
    semantic_changes = any(
        row["semantic_assistance"] != totals[0]["semantic_assistance"] for row in totals[1:]
    )
    result = {
        "kind": KIND,
        "schema_version": VERSION,
        "source_documents": deepcopy(data[0]["documents"]),
        "run_count": run_count,
        "run_fingerprints": report_digests,
        "series_sha256": canonical_digest(
            {
                "source_documents": data[0]["documents"],
                "run_fingerprints": report_digests,
            }
        ),
        "run_metrics": totals,
        "evidence_count": len(rows),
        "stable_evidence_count": stability_counts["stable"],
        "unstable_evidence_count": stability_counts["unstable"],
        "risk_counts": {flag: risks[flag] for flag in FLAGS},
        "coverage_changed": coverage_changes,
        "warnings_changed": warnings_changes,
        "semantic_assistance_changed": semantic_changes,
        "rows": rows,
        "review_page_queue": _page_queue(rows, data[0]["documents"]),
        "baseline_reviewed_count": len(reviewed),
        "carry_forward_review_ids": carried,
        "review_marks_not_carried": len(reviewed) - len(carried),
        "latest_review_tasks_pending": pending_tasks,
        "human_review_required": bool(
            stability_counts["unstable"]
            or pending_tasks
            or coverage_changes
            or warnings_changes
            or semantic_changes
        ),
        "official_authority_verified": False,
        "release_approved": False,
        "limitations": [
            "The snapshots are machine analysis of the same "
            "PDF byte fingerprints, not new notices.",
            "A stored fingerprint is not independent authentication of the publisher.",
            "Source evidence is not re-extracted or revalidated against PDF bytes here.",
            "Stable citations do not prove that all changes were "
            "found or that an interpretation is correct.",
            "Human decisions carry forward only when evidence, conclusion "
            "and review task are unchanged in all runs.",
        ],
    }
    return result


def stability_summary(value: object) -> dict:
    """Build a quote-free summary from a validated analysis shape."""
    _require(
        type(value) is dict
        and value.get("kind") == KIND
        and value.get("schema_version") == VERSION,
        "Unsupported stability assessment artifact",
    )
    for field in (
        "run_count",
        "evidence_count",
        "unstable_evidence_count",
        "latest_review_tasks_pending",
        "review_marks_not_carried",
    ):
        _require(
            type(value.get(field)) is int and value[field] >= 0, "Malformed stability summary count"
        )
    _require(
        type(value.get("series_sha256")) is str and len(value["series_sha256"]) == 64,
        "Missing stability series fingerprint",
    )
    return {
        "kind": KIND,
        "run_count": value["run_count"],
        "series_sha256": value["series_sha256"],
        "evidence_count": value["evidence_count"],
        "unstable_evidence_count": value["unstable_evidence_count"],
        "latest_review_tasks_pending": value["latest_review_tasks_pending"],
        "review_marks_not_carried": value["review_marks_not_carried"],
        "human_review_required": bool(value["human_review_required"]),
        "official_authority_verified": False,
        "release_approved": False,
    }
