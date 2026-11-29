"""Validate saved bundle audit receipts and repeat their checks from local bytes.

A receipt is not a signature. A self-consistent saved report can be fabricated;
only a new audit over the pinned inputs establishes the recorded observations.
Even replay does not establish accuracy, issuer authority or release readiness.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from .chat_collection_bundle import (
    MAX_MANIFEST,
    POLICY,
    RESULT_FORMAT,
    BundleError,
    Check,
    Inspection,
    Inspector,
    digest,
    fail,
    load_pinned,
    parse_manifest,
    strict_json,
    summarize,
    validate_digest,
    verify_artifacts,
)

MAX_RECEIPT = MAX_MANIFEST
FORMAT = "noticebridge-collection-bundle-replay"
RECEIPT_POLICY = "Saved structural audit consistency and fresh local recomputation only."
UNVERIFIED_FIELDS = (
    "authority_verified",
    "answer_accuracy_verified",
    "native_extraction_replayed",
    "retrieval_replayed",
    "human_label_independence_verified",
    "evaluation_adequacy_verified",
    "collection_answer_coverage_verified",
    "release_readiness_verified",
    "manifest_authenticated",
)
SUMMARY_FIELDS = (
    "status",
    "incomplete_reasons",
    "missing_required_roles",
    "limited_scope_roles",
    "review_required_roles",
    "documents",
    "question_turns",
    "native_coverage_limited",
    "pdf_byte_set_matches",
    "checks",
)
HEADER_FIELDS = (
    "format", "version", "policy", "manifest_sha256", "artifacts",
    "expected_manifest_digest_matched",
)


def exact_equal(left: object, right: object) -> bool:
    """JSON comparison that distinguishes booleans, integers, floats and array order."""
    # Both sides have already been validated as finite, bounded JSON data.
    try:
        return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
            right, sort_keys=True, allow_nan=False,
        )
    except (ValueError, RecursionError) as error:
        raise BundleError("Invalid collection bundle.") from error


@dataclass(frozen=True)
class Receipt:
    sha256: str
    manifest_sha256: str
    inspection: Inspection
    expected_manifest_digest_matched: bool


def parse_receipt(raw: bytes, manifest: bytes) -> Receipt:
    """Check exact manifest binding and every derived status in a saved receipt.

    No artifact bytes or PDFs are read. The saved inspection remains a claim.
    """
    pins = parse_manifest(manifest)
    value = strict_json(raw)
    fields = set(HEADER_FIELDS + UNVERIFIED_FIELDS + SUMMARY_FIELDS)
    if set(value) != fields:
        fail()
    if (value["format"] != RESULT_FORMAT or type(value["version"]) is not int
            or value["version"] != 1 or value["policy"] != POLICY):
        fail()
    if any(value[key] is not False for key in UNVERIFIED_FIELDS):
        fail()
    if type(value["expected_manifest_digest_matched"]) is not bool:
        fail()
    fingerprint = digest(manifest)
    if validate_digest(value["manifest_sha256"]) != fingerprint:
        fail()
    expected_pins = [pin.wire() for pin in pins]
    # Compare JSON types, not Python's permissive numeric equality.
    if not exact_equal(value["artifacts"], expected_pins):
        fail()
    roles = {pin.role for pin in pins}
    rows = value["checks"]
    if type(rows) is not list or len(rows) != len(roles):
        fail()
    checks = []
    for row in rows:
        if type(row) is not dict or set(row) != {"role", "full_scope", "review_required"}:
            fail()
        if type(row["role"]) is not str or row["role"] not in roles:
            fail()
        if type(row["full_scope"]) is not bool or type(row["review_required"]) is not bool:
            fail()
        checks.append(Check(row["role"], row["full_scope"], row["review_required"]))
    inspection = Inspection(
        documents=value["documents"],
        native_coverage_limited=value["native_coverage_limited"],
        pdf_set_matches=value["pdf_byte_set_matches"],
        checks=tuple(checks),
        question_turns=value["question_turns"],
    )
    expected = summarize(inspection, roles)
    actual = {key: value[key] for key in SUMMARY_FIELDS}
    if not exact_equal(expected, actual):
        fail()
    return Receipt(digest(raw), fingerprint, inspection, value["expected_manifest_digest_matched"])


def check_receipt(
    raw: bytes, manifest: bytes, *, expected_receipt_sha256: str | None = None,
) -> dict:
    receipt = parse_receipt(raw, manifest)
    if expected_receipt_sha256 is not None:
        if validate_digest(expected_receipt_sha256) != receipt.sha256:
            fail()
    return {
        "format": "noticebridge-collection-bundle-receipt-check",
        "version": 1,
        "policy": RECEIPT_POLICY,
        "receipt_sha256": receipt.sha256,
        "manifest_sha256": receipt.manifest_sha256,
        "receipt_structure_consistent": True,
        "expected_receipt_digest_matched": expected_receipt_sha256 is not None,
        "saved_manifest_digest_match_claim": receipt.expected_manifest_digest_matched,
        "artifact_bytes_verified": False,
        "saved_observations_recomputed": False,
        "pdf_bytes_checked": False,
        "receipt_authenticated": False,
        **dict.fromkeys(UNVERIFIED_FIELDS, False),
    }


def replay_artifacts(
    artifacts: dict[str, bytes], raw: bytes, manifest: bytes, inspect: Inspector, *,
    expected_receipt_sha256: str | None = None,
    expected_manifest_sha256: str | None = None,
    pdfs: list[Path] | None = None,
) -> dict:
    """Run all auditors again and compare their typed observations.

    If the old report checked PDF bytes, require independently selected PDFs
    again. A mismatch is an observation, not an identity of the wrong PDFs.
    Never upgrade a historical digest-match claim into a fresh trust assertion.
    """
    checked = check_receipt(raw, manifest, expected_receipt_sha256=expected_receipt_sha256)
    saved = parse_receipt(raw, manifest)
    if (pdfs is None) != (saved.inspection.pdf_set_matches is None):
        fail()
    current = verify_artifacts(
        artifacts, manifest, inspect, expected_manifest_sha256=expected_manifest_sha256, pdfs=pdfs,
    )
    roles = {pin.role for pin in parse_manifest(manifest)}
    before = summarize(saved.inspection, roles)
    after = {key: current[key] for key in SUMMARY_FIELDS}
    changed = [key for key in SUMMARY_FIELDS if not exact_equal(before[key], after[key])]
    return {
        **checked,
        "format": FORMAT,
        "artifact_bytes_verified": True,
        "saved_observations_recomputed": True,
        "pdf_bytes_checked": pdfs is not None,
        "pdf_byte_set_matches": current["pdf_byte_set_matches"],
        "historical_pdf_selection_identity_verified": False,
        "expected_manifest_digest_matched": current["expected_manifest_digest_matched"],
        "observations_match": not changed,
        "changed_summary_fields": changed,
        "saved_status": before["status"],
        "replayed_status": after["status"],
        "replayed_summary": after,
    }


def replay_receipt(
    root: Path, raw: bytes, manifest: bytes, inspect: Inspector, *,
    expected_receipt_sha256: str | None = None,
    expected_manifest_sha256: str | None = None,
    pdfs: list[Path] | None = None,
) -> dict:
    """Directory adapter for the same in-memory receipt replay protocol."""
    saved = parse_receipt(raw, manifest)
    if expected_receipt_sha256 is not None:
        if validate_digest(expected_receipt_sha256) != saved.sha256:
            fail()
    if expected_manifest_sha256 is not None:
        if validate_digest(expected_manifest_sha256) != saved.manifest_sha256:
            fail()
    if (pdfs is None) != (saved.inspection.pdf_set_matches is None):
        fail()
    return replay_artifacts(
        load_pinned(root, parse_manifest(manifest)), raw, manifest, inspect,
        expected_receipt_sha256=expected_receipt_sha256,
        expected_manifest_sha256=expected_manifest_sha256, pdfs=pdfs,
    )
