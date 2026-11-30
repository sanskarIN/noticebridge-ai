"""Blinded human inspection of unstable source quotations across reanalysis runs.

The coordinator chooses source-linked evidence for *two independent reviewers*,
not the machine's desired conclusion. Reviewer packets have no earlier/newer
machine predictions, instability flags, original finding IDs, risk scores,
model-proposal labels, or coordinator mapping. Reviewers see only the quoted
passages and PDF pages to verify directly. Packets are PRIVATE and contain
verbatim source passages: they must never be published without permission.

An inspection is not issuer authentication, official policy advice, human-label
truth, or release approval. An uncertain or disagreeing review remains open.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections import Counter
from copy import deepcopy
from typing import Any

from .comparison_drift import _validate_report
from .review_wire import canonical_digest
from .run_stability import StabilityError, compare_series

KIND = "noticebridge-private-blinded-stability-inspection"
RESULT_KIND = "noticebridge-private-stability-inspection-result"
VERSION = 1
MAX_CASES = 200
MAX_QUOTATIONS = 14
MAX_QUOTE_LENGTH = 8000
MAX_NOTE_LENGTH = 1200
CHECKS = ("present", "absent", "uncertain")
MEANINGS = ("same_requirement", "different_requirement", "uncertain")
RESPONSES = ("unanswered", "complete")
HEX = set("0123456789abcdef")


class StabilityInspectionError(ValueError):
    """An inspection cannot be created or accepted without safe source binding."""


def need(condition: Any, message: str) -> None:
    if not condition:
        raise StabilityInspectionError(message)


def _literal_object(value: object, keys: set[str], label: str) -> dict:
    need(type(value) is dict and value.keys() == keys, f"{label} has invalid fields")
    return value


def _pdf_quotes(finding: dict) -> list[dict]:
    refs = []
    for role in ("original", "revised"):
        if finding.get(role) is not None:
            refs.append(finding[role])
    refs.extend(finding.get("supporting_evidence", []))
    need(0 < len(refs) <= MAX_QUOTATIONS, "Source inspection exceeded quote budget")
    result = []
    for ref in refs:
        quote = ref["text"]
        need(
            type(quote) is str and 0 < len(quote) <= MAX_QUOTE_LENGTH,
            "Inspected source quote is invalid or too large",
        )
        result.append(
            {
                "role": ref["document_id"],
                "page": ref["page"],
                "quote": quote,
                "quote_sha256": hashlib.sha256(quote.encode("utf-8")).hexdigest(),
                "bbox": deepcopy(ref["bbox"]),
                "extraction": ref["extraction_method"],
                "page_width": ref["page_width"],
                "page_height": ref["page_height"],
                "page_rotation": ref["page_rotation"],
            }
        )
    return result


def _source_index(reports: list[dict], wanted: set[str]) -> dict[str, list[dict]]:
    """Index each run once; avoid a quadratic replay of input normalization."""
    sources = {}
    for report in reports:
        normalized = _validate_report(report)
        for raw, row in zip(report["findings"], normalized["findings"], strict=True):
            key = row["evidence_sha256"]
            if key in wanted:
                # Later runs replace earlier occurrences of the same immutable
                # evidence identity. This selection is review-only metadata.
                sources[key] = _pdf_quotes(raw)
    need(set(sources) == wanted, "Some selected source identities are missing")
    return sources


def _secret(value: bytes | None) -> bytes:
    if value is None:
        return secrets.token_bytes(32)
    need(
        type(value) is bytes and len(value) == 32,
        "Inspection coordinator key must be 32 random bytes",
    )
    return value


def _id_for_source(secret: bytes, digest: str) -> str:
    return "inspection-" + hmac.new(secret, digest.encode("ascii"), "sha256").hexdigest()[:24]


def _visible_source_fingerprints(stability: dict) -> dict:
    return {record["role"]: record["sha256"] for record in stability["source_documents"]}


def _source_counts(stability: dict) -> dict:
    return {record["role"]: record["page_count"] for record in stability["source_documents"]}


def make_inspection_packets(
    reports: list[dict],
    *,
    private_key: bytes | None = None,
    max_cases: int = 80,
    stable_controls: int = 0,
) -> dict:
    """Create two blinded source-only packets and a PRIVATE coordinator key map."""
    need(
        type(max_cases) is int and 1 <= max_cases <= MAX_CASES,
        "Inspection sample size must be between one and two hundred",
    )
    need(
        type(stable_controls) is int and 0 <= stable_controls <= max_cases // 2,
        "Control sample must not dominate independent review",
    )
    secret = _secret(private_key)
    try:
        stability = compare_series(reports)
    except (StabilityError, TypeError, ValueError) as exc:
        raise StabilityInspectionError("Comparison series failed source verification") from exc
    unstable = [row for row in stability["rows"] if not row["stable_in_all_runs"]]
    stable = [row for row in stability["rows"] if row["stable_in_all_runs"]]
    unstable.sort(key=lambda x: (-x["review_priority"], x["evidence_sha256"]))
    stable.sort(key=lambda x: x["evidence_sha256"])
    selected = unstable[: max_cases - stable_controls] + stable[:stable_controls]
    need(bool(selected), "No source-linked evidence was eligible for inspection")
    selected_sources = _source_index(reports, {row["evidence_sha256"] for row in selected})
    private_cases = []
    blinded_cases = []
    seen_ids = set()
    for row in selected:
        identity = row["evidence_sha256"]
        case_id = _id_for_source(secret, identity)
        need(case_id not in seen_ids, "Insufficient inspection ID uniqueness")
        seen_ids.add(case_id)
        references = selected_sources[identity]
        blinded_cases.append(
            {
                "case_id": case_id,
                "source_references": references,
                "question": (
                    "Check the printed source passages and whether "
                    "they address the same requirement."
                ),
            }
        )
        private_cases.append(
            {
                "case_id": case_id,
                "evidence_sha256": identity,
                "risk_flags": deepcopy(row["flags"]),
                "review_priority": row["review_priority"],
                "latest_known_status": row["status_history"][-1]["status"],
                "source_roles_and_pages": deepcopy(row["source_pages"]),
            }
        )
    # The reviewer case order must not disclose the rank/order of the
    # coordinator's risk selection. Shuffle deterministically with an HMAC key.
    blinded_cases.sort(
        key=lambda item: hmac.new(
            secret, ("order:" + item["case_id"]).encode("ascii"), "sha256"
        ).digest()
    )
    packet_core = {
        "kind": KIND,
        "schema_version": VERSION,
        "source_fingerprints": _visible_source_fingerprints(stability),
        "page_counts": _source_counts(stability),
        "case_count": len(blinded_cases),
        "cases": blinded_cases,
        "authority_verified": False,
        "reanalysis_claims_disclosed": False,
    }
    coordinator = {
        "kind": KIND + "-coordinator-index",
        "schema_version": VERSION,
        "source_fingerprints": deepcopy(packet_core["source_fingerprints"]),
        "case_count": len(private_cases),
        "analysis_series_sha256": stability["series_sha256"],
        "source_cases": private_cases,
        "source_case_map_sha256": canonical_digest(private_cases),
        "reviewers": ["reviewer-a", "reviewer-b"],
        "authority_verified": False,
        "release_approved": False,
    }
    assignments = {}
    for label in ("reviewer-a", "reviewer-b"):
        packet = deepcopy(packet_core)
        packet["reviewer_slot"] = label
        packet["answers"] = [
            {
                "case_id": row["case_id"],
                "quotation_check": "unanswered",
                "meaning_check": "unanswered",
                "note": "",
                "source_visually_inspected": False,
            }
            for row in blinded_cases
        ]
        packet["completed"] = False
        assignments[label] = packet
    coordinator["packet_fingerprints"] = {
        label: canonical_digest(packet) for label, packet in assignments.items()
    }
    return {
        "coordinator": coordinator,
        "reviewer_a": assignments["reviewer-a"],
        "reviewer_b": assignments["reviewer-b"],
    }


def validate_inspection_submission(packet: object, submission: object) -> dict:
    """Validate human answers against a blinded packet without trusting IDs alone."""
    packet = _literal_object(
        packet,
        {
            "kind",
            "schema_version",
            "source_fingerprints",
            "page_counts",
            "case_count",
            "cases",
            "authority_verified",
            "reanalysis_claims_disclosed",
            "reviewer_slot",
            "answers",
            "completed",
        },
        "Blinded reviewer packet",
    )
    row = _literal_object(submission, set(packet), "Submitted review")
    for key in packet:
        if key not in ("answers", "completed"):
            need(row[key] == packet[key], "Reviewer altered source packet or role")
    need(
        row["kind"] == KIND
        and row["schema_version"] == VERSION
        and row["authority_verified"] is False
        and row["reanalysis_claims_disclosed"] is False,
        "Reviewer packet does not use supported blinded protocol",
    )
    need(
        row["reviewer_slot"] in ("reviewer-a", "reviewer-b", "adjudicator"),
        "Invalid anonymous reviewer slot",
    )
    need(type(row["completed"]) is bool, "Review completion must be explicitly boolean")
    cases = packet["cases"]
    answers = row["answers"]
    need(
        type(cases) is list
        and type(answers) is list
        and len(cases) == len(answers) == packet["case_count"],
        "All selected source cases require one answer",
    )
    decisions = {}
    for source, answer in zip(cases, answers, strict=True):
        response = _literal_object(
            answer,
            {
                "case_id",
                "quotation_check",
                "meaning_check",
                "note",
                "source_visually_inspected",
            },
            "Reviewer answer",
        )
        need(
            type(response["case_id"]) is str
            and response["case_id"] == source["case_id"]
            and response["case_id"] not in decisions,
            "Inspection answer does not match a source case",
        )
        quote = response["quotation_check"]
        meaning = response["meaning_check"]
        note = response["note"]
        inspected = response["source_visually_inspected"]
        need(
            type(quote) is str
            and quote in (*CHECKS, "unanswered")
            and type(meaning) is str
            and meaning in (*MEANINGS, "unanswered")
            and type(note) is str
            and len(note) <= MAX_NOTE_LENGTH
            and type(inspected) is bool,
            "Reviewer answer violates the inspection schema",
        )
        if row["completed"]:
            need(
                inspected and quote in CHECKS and meaning in MEANINGS,
                "A completed review cannot contain unanswered or uninspected cases",
            )
        decisions[response["case_id"]] = {
            "quotation_check": quote,
            "meaning_check": meaning,
            "inspected": inspected,
        }
    return {
        "reviewer_slot": row["reviewer_slot"],
        "packet_sha256": canonical_digest(packet),
        "case_count": len(decisions),
        "completed": row["completed"],
        "decisions": decisions,
        "source_authority_verified": False,
    }


def reconcile_inspections(
    coordinator: object,
    original_a: object,
    submitted_a: object,
    original_b: object,
    submitted_b: object,
) -> dict:
    """Summarize independent human review without inventing consensus."""
    coord = _literal_object(
        coordinator,
        {
            "kind",
            "schema_version",
            "source_fingerprints",
            "case_count",
            "analysis_series_sha256",
            "source_cases",
            "source_case_map_sha256",
            "reviewers",
            "authority_verified",
            "release_approved",
            "packet_fingerprints",
        },
        "Coordinator key",
    )
    need(
        coord["kind"] == KIND + "-coordinator-index" and coord["schema_version"] == VERSION,
        "Unsupported coordinator key",
    )
    need(
        coord["authority_verified"] is False and coord["release_approved"] is False,
        "Coordinator key incorrectly asserts authority",
    )
    need(
        coord["reviewers"] == ["reviewer-a", "reviewer-b"],
        "Both distinct reviewer slots are required",
    )
    need(
        type(coord["case_count"]) is int and 1 <= coord["case_count"] <= MAX_CASES,
        "Coordinator case count is outside the limit",
    )
    packets = [original_a, original_b]
    submissions = [submitted_a, submitted_b]
    results = []
    for slot, packet, submission in zip(coord["reviewers"], packets, submissions, strict=True):
        need(
            canonical_digest(packet) == coord["packet_fingerprints"][slot],
            "An original blinded packet differs from its coordinator binding",
        )
        result = validate_inspection_submission(packet, submission)
        need(
            result["reviewer_slot"] == slot and result["completed"],
            "Both reviews must be complete and independently attributed",
        )
        results.append(result)
    need(
        type(coord["source_cases"]) is list and len(coord["source_cases"]) == coord["case_count"],
        "Coordinator case map is invalid",
    )
    need(
        canonical_digest(coord["source_cases"]) == coord["source_case_map_sha256"],
        "Coordinator source mapping differs from its saved fingerprint",
    )
    keys = [row["case_id"] for row in coord["source_cases"]]
    need(
        len(keys) == coord["case_count"] and len(set(keys)) == len(keys),
        "Coordinator case map is invalid",
    )
    for result in results:
        need(
            set(result["decisions"]) == set(keys), "Reviewer answers have different case identities"
        )
    outcomes = []
    counts = Counter()
    for case in coord["source_cases"]:
        case_id = case["case_id"]
        first, second = [result["decisions"][case_id] for result in results]
        same = (
            first["quotation_check"] == second["quotation_check"]
            and first["meaning_check"] == second["meaning_check"]
        )
        certain = all(first[key] != "uncertain" for key in ("quotation_check", "meaning_check"))
        kind = (
            "agreement"
            if same and certain
            else ("agreed_uncertainty" if same else "reviewer_disagreement")
        )
        counts[kind] += 1
        outcomes.append(
            {
                "case_id": case_id,
                "evidence_sha256": case["evidence_sha256"],
                "outcome": kind,
                "human_verification_required": kind != "agreement",
                "issuer_authority_verified": False,
            }
        )
    return {
        "kind": RESULT_KIND,
        "schema_version": VERSION,
        "source_fingerprints": deepcopy(coord["source_fingerprints"]),
        "analysis_series_sha256": coord["analysis_series_sha256"],
        "case_count": coord["case_count"],
        "counts": {
            key: counts[key] for key in ("agreement", "agreed_uncertainty", "reviewer_disagreement")
        },
        "outcomes": outcomes,
        "human_review_required": counts["agreed_uncertainty"] + counts["reviewer_disagreement"] > 0,
        "official_authority_verified": False,
        "release_approved": False,
        "limitations": [
            "Recorded reviewer agreement does not authenticate source PDF issuers.",
            "A quotation can match a printed page without establishing legal meaning.",
            "Reviewer identities and independence remain organizational responsibilities.",
        ],
    }
