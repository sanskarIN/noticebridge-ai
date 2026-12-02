"""Fresh audit replay and non-destructive extension of a pinned local history.

History hashes bind exact bytes, not chronology or authenticity. Callers must
select a trusted directory and independently supply PDFs when replaying a
receipt that originally checked them. No model or network access is involved.
"""

from dataclasses import dataclass
from pathlib import Path

from .chat_collection_bundle import (
    Inspector,
    canonical_json,
    digest,
    fail,
    read_regular,
    root_directory,
    verify_artifacts,
)
from .chat_collection_bundle_archive import (
    MAX_ARCHIVE,
    Archive,
    check_expected,
    publish_file,
    read_archive,
)
from .chat_collection_bundle_history import (
    MAX_HISTORY_BYTES,
    MAX_VERSIONS,
    VersionPin,
    compare_history_prefix,
    filename,
    history_for,
    parse_history,
    pin_archive,
    selected_versions,
    verify_history,
)
from .chat_collection_bundle_receipt import parse_receipt, replay_artifacts

INDEX_NAME = "history.json"
REPLAY_FORMAT = "noticebridge-collection-history-fresh-audit"
EXTEND_FORMAT = "noticebridge-collection-history-extension"
STATUS_NAMES = (
    "structurally_consistent", "consistent_with_review_flags", "incomplete", "pdf_set_mismatch",
)


@dataclass(frozen=True)
class Selection:
    """Fresh verification or replay of one version; PDF paths remain private."""

    version: int
    replay: bool = True
    pdfs: tuple[Path, ...] | None = None


def normalize_selections(
    selections: tuple[Selection, ...], pins: tuple[VersionPin, ...],
) -> dict[int, Selection]:
    if type(selections) is not tuple or not 1 <= len(selections) <= len(pins):
        fail()
    by_version = {}
    for selection in selections:
        if not isinstance(selection, Selection):
            fail()
        version = selection.version
        if (type(version) is not int or not 1 <= version <= len(pins)
                or version in by_version or type(selection.replay) is not bool):
            fail()
        if selection.replay and pins[version - 1].receipt_sha256 is None:
            fail()
        if selection.pdfs is not None:
            if (type(selection.pdfs) is not tuple or not 1 <= len(selection.pdfs) <= 6
                    or any(not isinstance(path, Path) for path in selection.pdfs)):
                fail()
        by_version[version] = selection
    return by_version


def load_version(root: Path, pin: VersionPin) -> tuple[bytes, Archive]:
    raw = read_regular(root / filename(pin.version), pin.size)
    if len(raw) != pin.size:
        fail()
    loaded = read_archive(
        raw, expected_archive_sha256=pin.archive_sha256,
        expected_manifest_sha256=pin.manifest_sha256,
        expected_receipt_sha256=pin.receipt_sha256,
    )
    if pin_archive(pin.version, len(raw), loaded, pin.previous_archive_sha256) != pin:
        fail()
    return raw, loaded


def check_selection(loaded: Archive, selection: Selection) -> None:
    if selection.pdfs is not None and "packet" not in loaded.artifacts:
        fail()
    if selection.replay:
        if loaded.receipt is None:
            fail()
        saved = parse_receipt(loaded.receipt, loaded.manifest)
        if (selection.pdfs is None) != (saved.inspection.pdf_set_matches is None):
            fail()


def audit_selection(loaded: Archive, selection: Selection, inspect: Inspector) -> dict:
    check_selection(loaded, selection)
    pdfs = None if selection.pdfs is None else list(selection.pdfs)
    if selection.replay:
        result = replay_artifacts(
            loaded.artifacts, loaded.receipt, loaded.manifest, inspect, pdfs=pdfs,
        )
        status = result["replayed_status"]
        matches = result["observations_match"]
        changed = result["changed_summary_fields"]
    else:
        result = verify_artifacts(loaded.artifacts, loaded.manifest, inspect, pdfs=pdfs)
        status = result["status"]
        matches = None
        changed = []
    return {
        "version": selection.version,
        "archive_sha256": loaded.sha256,
        "manifest_sha256": digest(loaded.manifest),
        "receipt_sha256": digest(loaded.receipt) if loaded.receipt is not None else None,
        "mode": "replay" if selection.replay else "verify",
        "status": status,
        "pdf_bytes_checked": pdfs is not None,
        "pdf_byte_set_matches": result["pdf_byte_set_matches"],
        "saved_observations_recomputed": selection.replay,
        "observations_match": matches,
        "changed_summary_fields": changed,
        "audit": result,
    }


def replay_history(
    directory: Path, index: bytes, selections: tuple[Selection, ...], inspect: Inspector, *,
    expected_history_sha256: str | None = None,
) -> dict:
    """Validate every pinned archive before calling any auditor.

    Reopen each selected archive with its exact pin instead of retaining every
    private archive in memory. A final inventory check catches ordinary edits
    to unselected versions during execution. No partial report is returned.
    """
    pins = parse_history(index)
    fingerprint = digest(index)
    expected = check_expected(fingerprint, expected_history_sha256)
    chosen = normalize_selections(selections, pins)
    root = root_directory(directory)
    versions = tuple(pin.version for pin in pins)
    if selected_versions(root) != versions:
        fail()
    for pin in pins:
        raw, loaded = load_version(root, pin)
        if pin.version in chosen:
            check_selection(loaded, chosen[pin.version])
        del raw, loaded
    rows = []
    counts = dict.fromkeys(STATUS_NAMES, 0)
    for pin in pins:
        if pin.version not in chosen:
            continue
        raw, loaded = load_version(root, pin)
        row = audit_selection(loaded, chosen[pin.version], inspect)
        counts[row["status"]] += 1
        rows.append(row)
        del raw, loaded
    if selected_versions(root) != versions:
        fail()
    for pin in pins:
        raw, loaded = load_version(root, pin)
        del raw, loaded
    if selected_versions(root) != versions:
        fail()
    replayed = [row for row in rows if row["mode"] == "replay"]
    mismatches = [row["version"] for row in replayed if not row["observations_match"]]
    return {
        "format": REPLAY_FORMAT,
        "version": 1,
        "policy": "Fresh local structural audits on selected versions; no historical trust claim.",
        "history_sha256": fingerprint,
        "expected_history_digest_matched": expected,
        "history_authenticated": False,
        "chronology_verified": False,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "native_extraction_replayed": False,
        "retrieval_replayed": False,
        "historical_pdf_selection_identity_verified": False,
        "previous_audits_reused": False,
        "all_archive_bytes_verified": True,
        "version_count": len(pins),
        "selected_versions": [row["version"] for row in rows],
        "unselected_versions": [number for number in versions if number not in chosen],
        "replayed_versions": [row["version"] for row in replayed],
        "receipt_mismatch_versions": mismatches,
        "all_replayed_observations_match": not mismatches if replayed else None,
        "status_counts": counts,
        "versions": rows,
    }


def extend_history(
    directory: Path, index: bytes, candidate: bytes, destination: Path, *,
    expected_history_sha256: str | None = None,
    expected_candidate_sha256: str | None = None,
) -> dict:
    """Copy exact old versions and append one candidate into a new directory.

    The original history is never modified. The destination must not exist.
    Ordinary failures roll back our own files. A process crash may leave a
    partial destination, which cannot pass verification against the new index.
    The destination parent must be trusted and not concurrently mutated.
    """
    pins = parse_history(index)
    if len(pins) == MAX_VERSIONS:
        fail()
    if type(candidate) is not bytes or not 1 <= len(candidate) <= MAX_ARCHIVE:
        fail()
    if sum(pin.size for pin in pins) + len(candidate) > MAX_HISTORY_BYTES:
        fail()
    fingerprint = digest(index)
    expected = check_expected(fingerprint, expected_history_sha256)
    loaded = read_archive(candidate, expected_archive_sha256=expected_candidate_sha256)
    next_pin = pin_archive(len(pins) + 1, len(candidate), loaded, pins[-1].archive_sha256)
    new_index = history_for((*pins, next_pin))
    del loaded
    root = root_directory(directory)
    verify_history(root, index)
    parent = root_directory(destination.parent)
    destination = parent / destination.name
    # Avoid placing the new history inside the original inventory tree.
    if destination == root or root in destination.parents:
        fail()
    created = False
    written = []
    try:
        destination.mkdir(mode=0o700, exist_ok=False)
        created = True
        for pin in pins:
            raw, loaded = load_version(root, pin)
            target = destination / filename(pin.version)
            publish_file(target, raw)
            written.append(target)
            del raw, loaded
        target = destination / filename(next_pin.version)
        publish_file(target, candidate)
        written.append(target)
        verify_history(destination, new_index)
        # Ensure the source has not changed before making the new index available.
        verify_history(root, index)
        target = destination / INDEX_NAME
        publish_file(target, new_index)
        written.append(target)
        prefix = compare_history_prefix(index, new_index)
        return {
            "format": EXTEND_FORMAT,
            "version": 1,
            "policy": "Exact archive extension only; not an authenticated history or fresh audit.",
            "authority_verified": False,
            "history_authenticated": False,
            "chronology_verified": False,
            "saved_observations_recomputed": False,
            "artifact_bytes_verified": True,
            "baseline_history_sha256": fingerprint,
            "expected_history_digest_matched": expected,
            "candidate_archive_sha256": next_pin.archive_sha256,
            "expected_candidate_digest_matched": expected_candidate_sha256 is not None,
            "new_history_sha256": digest(new_index),
            "version_count": len(pins) + 1,
            "appended_version": next_pin.version,
            "append_only_inventory": prefix["append_only_inventory"],
        }
    except Exception:
        if created:
            for path in reversed(written):
                path.unlink(missing_ok=True)
            destination.rmdir()
        raise


def exit_status(report: dict) -> int:
    """Use deterministic severity precedence, independent of selected order."""
    if report["receipt_mismatch_versions"]:
        return 6
    counts = report["status_counts"]
    for status, code in (("pdf_set_mismatch", 3), ("incomplete", 4),
                         ("consistent_with_review_flags", 5)):
        if counts[status]:
            return code
    return 0


def encode_result(report: dict) -> bytes:
    """Reports use fixed vocabulary and omit all paths and source text."""
    return canonical_json(report)
