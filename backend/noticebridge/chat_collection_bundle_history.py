"""Bounded local history of portable collection bundles.

A history is an ordered inventory of exact archives. It is not a signed log,
proof of chronology, proof of publisher authority, or reuse of prior audits.
The directory is caller-selected; only fixed numbered archive names are read.
"""

from dataclasses import dataclass
from pathlib import Path

from .chat_collection_bundle import (
    MAX_MANIFEST,
    MIB,
    canonical_json,
    digest,
    fail,
    read_regular,
    root_directory,
    strict_json,
    summarize,
    validate_digest,
)
from .chat_collection_bundle_archive import MAX_ARCHIVE, Archive, check_expected, read_archive
from .chat_collection_bundle_diff import compare_manifests
from .chat_collection_bundle_receipt import parse_receipt

MAX_VERSIONS = 16
MAX_HISTORY_BYTES = 256 * MIB
MAX_INDEX = MAX_MANIFEST
FORMAT = "noticebridge-collection-bundle-history"
POLICY = "Ordered exact archive inventory only; no chronology, authenticity or audit reuse claim."


@dataclass(frozen=True)
class VersionPin:
    version: int
    size: int
    archive_sha256: str
    manifest_sha256: str
    receipt_sha256: str | None
    previous_archive_sha256: str | None

    def wire(self) -> dict:
        return {
            "version": self.version,
            "bytes": self.size,
            "archive_sha256": self.archive_sha256,
            "manifest_sha256": self.manifest_sha256,
            "receipt_sha256": self.receipt_sha256,
            "previous_archive_sha256": self.previous_archive_sha256,
        }


def filename(version: int) -> str:
    if type(version) is not int or not 1 <= version <= MAX_VERSIONS:
        fail()
    return f"version-{version:03d}.zip"


def selected_versions(directory: Path) -> tuple[int, ...]:
    versions = []
    for version in range(1, MAX_VERSIONS + 1):
        try:
            (directory / filename(version)).lstat()
        except FileNotFoundError:
            continue
        versions.append(version)
    if not versions or versions != list(range(1, len(versions) + 1)):
        fail()
    return tuple(versions)


def optional_digest(value: object) -> str | None:
    if value is None:
        return None
    return validate_digest(value)


def parse_history(raw: bytes) -> tuple[VersionPin, ...]:
    row = strict_json(raw)
    if set(row) != {"format", "version", "policy", "authority_verified", "versions"}:
        fail()
    if (row["format"] != FORMAT or type(row["version"]) is not int
            or row["version"] != 1 or row["policy"] != POLICY
            or row["authority_verified"] is not False):
        fail()
    entries = row["versions"]
    if type(entries) is not list or not 1 <= len(entries) <= MAX_VERSIONS:
        fail()
    pins = []
    total = 0
    previous = None
    seen = set()
    for number, entry in enumerate(entries, 1):
        if type(entry) is not dict or set(entry) != {
            "version", "bytes", "archive_sha256", "manifest_sha256", "receipt_sha256",
            "previous_archive_sha256",
        }:
            fail()
        if type(entry["version"]) is not int or entry["version"] != number:
            fail()
        size = entry["bytes"]
        if type(size) is not int or not 1 <= size <= MAX_ARCHIVE:
            fail()
        total += size
        if total > MAX_HISTORY_BYTES:
            fail()
        fingerprint = validate_digest(entry["archive_sha256"])
        if fingerprint in seen or optional_digest(entry["previous_archive_sha256"]) != previous:
            fail()
        pins.append(VersionPin(number, size, fingerprint,
                               validate_digest(entry["manifest_sha256"]),
                               optional_digest(entry["receipt_sha256"]), previous))
        seen.add(fingerprint)
        previous = fingerprint
    return tuple(pins)


def history_for(pins: tuple[VersionPin, ...]) -> bytes:
    raw = canonical_json({
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "versions": [pin.wire() for pin in pins],
    })
    parse_history(raw)
    return raw


def pin_archive(number: int, size: int, loaded: Archive, previous: str | None) -> VersionPin:
    return VersionPin(
        number, size, loaded.sha256, digest(loaded.manifest),
        digest(loaded.receipt) if loaded.receipt is not None else None, previous,
    )


def create_history(directory: Path) -> bytes:
    root = root_directory(directory)
    versions = selected_versions(root)
    pins = []
    total = 0
    previous = None
    for number in versions:
        raw = read_regular(root / filename(number), min(MAX_ARCHIVE, MAX_HISTORY_BYTES - total))
        total += len(raw)
        loaded = read_archive(raw)
        pins.append(pin_archive(number, len(raw), loaded, previous))
        previous = loaded.sha256
        # Retain only metadata, not a multi-version collection of private bytes.
        del loaded, raw
    if selected_versions(root) != versions:
        fail()
    return history_for(tuple(pins))


def receipt_summary(loaded: Archive) -> dict | None:
    if loaded.receipt is None:
        return None
    saved = parse_receipt(loaded.receipt, loaded.manifest)
    summary = summarize(saved.inspection, {pin.role for pin in loaded.pins})
    # Saved observations remain claims, even if the entire archive was pinned.
    return {
        "status_claim": summary["status"],
        "pdf_byte_set_matches_claim": summary["pdf_byte_set_matches"],
        "documents_claim": summary["documents"],
        "question_turns_claim": summary["question_turns"],
        "missing_required_roles_claim": summary["missing_required_roles"],
        "limited_scope_roles_claim": summary["limited_scope_roles"],
        "review_required_roles_claim": summary["review_required_roles"],
        "incomplete_reasons_claim": summary["incomplete_reasons"],
        "saved_observations_recomputed": False,
    }


def transition(before: bytes, after: bytes, number: int) -> dict:
    diff = compare_manifests(before, after)
    return {
        "from_version": number - 1,
        "to_version": number,
        "manifest_bytes_match": diff["exact_manifest_bytes_match"],
        "inventory_matches": diff["inventory_matches"],
        "counts": diff["counts"],
        "recheck_roles": diff["recheck_roles"],
        "unchanged_roles_with_changed_dependencies": (
            diff["unchanged_roles_with_changed_dependencies"]
        ),
        "changed_roles": [
            {"role": item["role"], "state": item["state"]}
            for item in diff["artifacts"] if item["state"] != "unchanged"
        ],
        "previous_audit_reused": False,
    }


def verify_history(
    directory: Path, index: bytes, *, expected_history_sha256: str | None = None,
) -> dict:
    pins = parse_history(index)
    fingerprint = digest(index)
    expected_matched = check_expected(fingerprint, expected_history_sha256)
    root = root_directory(directory)
    versions = selected_versions(root)
    if versions != tuple(pin.version for pin in pins):
        fail()
    previous_manifest = None
    rows = []
    transitions = []
    for pin in pins:
        raw = read_regular(root / filename(pin.version), pin.size)
        if len(raw) != pin.size:
            fail()
        loaded = read_archive(raw, expected_archive_sha256=pin.archive_sha256,
                              expected_manifest_sha256=pin.manifest_sha256,
                              expected_receipt_sha256=pin.receipt_sha256)
        actual = pin_archive(pin.version, len(raw), loaded, pin.previous_archive_sha256)
        if actual != pin:
            fail()
        if previous_manifest is not None:
            transitions.append(transition(previous_manifest, loaded.manifest, pin.version))
        rows.append({
            **pin.wire(),
            "artifacts": [artifact.wire() for artifact in loaded.pins],
            "receipt_structure_consistent": True if loaded.receipt is not None else None,
            "saved_receipt": receipt_summary(loaded),
        })
        previous_manifest = loaded.manifest
        del loaded, raw
    if selected_versions(root) != versions:
        fail()
    return {
        "format": "noticebridge-collection-bundle-history-audit",
        "version": 1,
        "policy": POLICY,
        "history_sha256": fingerprint,
        "expected_history_digest_matched": expected_matched,
        "history_authenticated": False,
        "chronology_verified": False,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "pdf_bytes_verified": False,
        "artifact_bytes_verified": True,
        "native_extraction_replayed": False,
        "retrieval_replayed": False,
        "previous_audits_reused": False,
        "saved_observations_recomputed": False,
        "version_count": len(pins),
        "archive_bytes": sum(pin.size for pin in pins),
        "versions_with_receipt": sum(pin.receipt_sha256 is not None for pin in pins),
        "versions": rows,
        "transitions": transitions,
    }


def compare_history_prefix(baseline: bytes, candidate: bytes) -> dict:
    """Check append-only inventory claims; never attest to an external log."""
    first = parse_history(baseline)
    second = parse_history(candidate)
    shared = 0
    for left, right in zip(first, second, strict=False):
        if left != right:
            break
        shared += 1
    prefix = shared == len(first)
    if prefix:
        state = "unchanged" if len(first) == len(second) else "appended"
    elif shared == len(second):
        state = "truncated"
    else:
        state = "rewritten"
    return {
        "format": "noticebridge-collection-bundle-history-prefix",
        "version": 1,
        "policy": "Ordered inventory claims only; no artifact verification or authenticated log.",
        "authority_verified": False,
        "history_authenticated": False,
        "artifact_bytes_verified": False,
        "chronology_verified": False,
        "baseline_history_sha256": digest(baseline),
        "candidate_history_sha256": digest(candidate),
        "baseline_versions": len(first),
        "candidate_versions": len(second),
        "shared_prefix_versions": shared,
        "append_only_inventory": prefix,
        "state": state,
        "first_changed_version": shared + 1 if state in ("truncated", "rewritten") else None,
        "appended_versions": [pin.version for pin in second[shared:]] if prefix else [],
    }
