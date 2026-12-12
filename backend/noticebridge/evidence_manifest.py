"""Byte-identity inventory for an offline collection of private evidence artifacts.

This checks that a collection of downloaded PDFs, reviewer files, evaluation
metrics and local reports has not silently changed since it was recorded. SHA-256
is an integrity fingerprint, NOT an issuer signature, reviewer authentication,
protection against an attacker who can rewrite both source and manifest, or
permission to release the data. The inventory never contains original paths,
private source quotations, reviewer names, or free-text comments.

All paths must be explicitly supplied by the local operator. No network
retrieval or implicit globbing occurs and no document is ever modified.
"""

from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .review_wire import HEX64, ReviewWireError, canonical_digest, sha256_field, strict_json

MANIFEST_KIND = "noticebridge-private-source-artifact-manifest"
MAX_MANIFEST_ITEMS = 2048
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_JSON_BYTES = 32 * 1024 * 1024
HASH_BLOCK = 1024 * 1024
ARTIFACT_ROLES = frozenset(
    {
        "original_pdf",
        "revised_pdf",
        "comparison_report",
        "source_registry",
        "revision_chain_index",
        "revision_chain_audit",
        "review_packet",
        "review_submission",
        "review_reconciliation",
        "source_quote_audit",
        "release_gate_plan",
        "release_gate_assessment",
        "question_evaluation",
        "source_search_evaluation",
        "change_timeline",
        "manual_evidence_notes",
        "page_atlas",
        "independent_assurance",
        "review_journal",
        "review_round_plan",
        "review_round_assessment",
        "source_correction_ledger",
        "source_quality_assessment",
    }
)
ROLE_KIND = {
    "revision_chain_index": "noticebridge-private-revision-chain-index",
    "revision_chain_audit": "noticebridge-non-authoritative-revision-chain-audit",
    "release_gate_plan": "noticebridge-release-gate-plan",
    "release_gate_assessment": "noticebridge-release-gate-assessment",
    "review_reconciliation": "noticebridge-human-review-reconciliation",
    "page_atlas": "noticebridge-private-page-extraction-atlas",
    "independent_assurance": "noticebridge-independent-evidence-assurance",
    "review_journal": "noticebridge-private-review-journal",
    "review_round_plan": "noticebridge-private-blinded-review-rounds",
    "review_round_assessment": "noticebridge-private-review-round-assessment",
    "source_correction_ledger": "noticebridge-private-source-correction-ledger",
    "source_quality_assessment": "noticebridge-private-source-quality-assessment",
}
SOURCE_ROLES = {"original_pdf", "revised_pdf"}
MAX_REFERENCES = 64
MAX_FINGERPRINTS = 4000


class EvidenceManifestError(ValueError):
    """Source integrity issue with no source content in the exception message."""


@dataclass(frozen=True)
class Artifact:
    order: int
    role: str
    content_sha256: str
    content_bytes: int
    source_kind: str
    related_digests: dict[str, str]
    quote_bytes_exported: bool = False
    identity_authenticated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise EvidenceManifestError(message)


def _exact(raw: object, keys: set[str], label: str) -> dict[str, Any]:
    _require(type(raw) is dict and raw.keys() == keys, f"Malformed {label} fields")
    return raw


def _safe_source(path: Path) -> None:
    """Do not follow source symlinks or silently accept non-regular files."""
    try:
        info = path.lstat()
    except (OSError, ValueError) as exc:
        raise EvidenceManifestError("One requested private source cannot be opened") from exc
    _require(stat.S_ISREG(info.st_mode), "Only explicit regular local files are permitted")
    _require(
        0 < info.st_size <= MAX_ARTIFACT_BYTES,
        "Private evidence artifact is empty or exceeds the size budget",
    )


def _read_source(path: Path, limit: int) -> bytes:
    _safe_source(path)
    try:
        # Do not follow a symlink introduced between lstat() and open().
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as handle:
            details = os.fstat(handle.fileno())
            _require(stat.S_ISREG(details.st_mode), "Source changed into a non-regular file")
            data = handle.read(limit + 1)
            _require(bool(data) and len(data) <= limit, "Source artifact exceeds its read budget")
            return data
    except (OSError, ValueError) as exc:
        raise EvidenceManifestError("A private source could not be read safely") from exc


def _strict_document(content: bytes, *, role: str) -> dict[str, Any]:
    try:
        data = strict_json(content, limit=MAX_JSON_BYTES)
    except (ReviewWireError, RecursionError) as exc:
        raise EvidenceManifestError("Private JSON evidence is invalid or too large") from exc
    _require(type(data) is dict, "Private JSON evidence must contain an object")
    expected = ROLE_KIND.get(role)
    if expected is not None:
        _require(data.get("kind") == expected, "Artifact role conflicts with its JSON schema")
    if role == "page_atlas":
        _require(
            type(data.get("summary")) is dict
            and type(data.get("queue")) is list
            and data.get("all_source_pages_fully_captured") is False
            and data.get("issuer_identity_verified") is False
            and data.get("release_approved") is False,
            "Page atlas is missing essential review-limitation fields",
        )
    if role == "independent_assurance":
        _require(
            type(data.get("independent_quote_audit")) is dict
            and type(data.get("page_queue")) is list
            and data.get("no_source_quotes_exported") is True
            and data.get("issuer_identity_verified") is False
            and data.get("official_changes_verified") is False
            and data.get("release_approved") is False,
            "Assurance artifact is missing source-validation limitations",
        )
    if role == "review_journal":
        _require(
            data.get("human_review_only") is True
            and data.get("reviewer_identity_authenticated") is False
            and data.get("journal_chain_is_a_signature") is False
            and type(data.get("events")) is list
            and len(data["events"]) <= 16000,
            "Private review journal cannot assert identity or signed provenance",
        )
        # The independent packet is needed to verify genesis and decisions.
        # Here we check the local event chain without pretending that this
        # self-contained chain authenticates a reviewer or a publisher.
        previous = data.get("genesis_sha256")
        _require(
            type(previous) is str and HEX64.fullmatch(previous) is not None,
            "Private review journal genesis hash is malformed",
        )
        for index, event in enumerate(data["events"], start=1):
            _require(
                type(event) is dict
                and event.keys()
                == {
                    "sequence",
                    "previous_sha256",
                    "action",
                    "case_id",
                    "payload",
                    "event_sha256",
                }
                and type(event["sequence"]) is int
                and event["sequence"] == index
                and event["previous_sha256"] == previous,
                "Private review journal event sequence is inconsistent",
            )
            body = {key: value for key, value in event.items() if key != "event_sha256"}
            _require(
                type(event["event_sha256"]) is str
                and event["event_sha256"] == canonical_digest(body),
                "Private review journal event digest differs",
            )
            previous = event["event_sha256"]
        _require(
            data.get("head_sha256") == previous,
            "Private review journal head differs from its history",
        )
    if role == "source_correction_ledger":
        _require(
            data.get("schema_version") == 1
            and data.get("source_authority_verified") is False
            and data.get("source_pdf_modified") is False
            and data.get("machine_findings_modified") is False
            and data.get("reviewer_identity_authenticated") is False
            and data.get("release_approved") is False,
            "Source correction ledger cannot self-certify issuer or identity",
        )
        fingerprints = data.get("source_fingerprints")
        _require(
            type(fingerprints) is dict and set(fingerprints) == {"original", "revised"},
            "Source correction ledger must bind both source roles",
        )
        for digest in fingerprints.values():
            try:
                sha256_field(digest, label="correction source fingerprint")
            except ReviewWireError as exc:
                raise EvidenceManifestError("Invalid correction source hash") from exc
        previous = data.get("genesis_sha256")
        try:
            sha256_field(previous, label="correction genesis digest")
        except ReviewWireError as exc:
            raise EvidenceManifestError("Invalid correction genesis hash") from exc
        events = data.get("events")
        _require(
            type(events) is list and len(events) <= 12000,
            "Source correction history exceeds the event budget",
        )
        for index, event in enumerate(events, start=1):
            _require(
                type(event) is dict
                and event.keys()
                == {
                    "sequence",
                    "previous_sha256",
                    "action",
                    "correction_id",
                    "anchor",
                    "data",
                    "event_sha256",
                }
                and type(event["sequence"]) is int
                and event["sequence"] == index
                and event["previous_sha256"] == previous,
                "Source correction event sequence is inconsistent",
            )
            _require(
                type(event["anchor"]) is dict
                and set(event["anchor"])
                == {"case_id", "reference_index", "role", "page", "quote_sha256", "extraction"},
                "Source correction event anchor is invalid",
            )
            _require(type(event["data"]) is dict, "Source correction event data must be an object")
            body = {key: value for key, value in event.items() if key != "event_sha256"}
            _require(
                type(event["event_sha256"]) is str
                and event["event_sha256"] == canonical_digest(body),
                "Source correction history has a mismatched event digest",
            )
            previous = event["event_sha256"]
        _require(
            data.get("head_sha256") == previous,
            "Source correction ledger head differs from its history",
        )
    if role == "source_quality_assessment":
        _require(
            data.get("schema_version") == 1
            and data.get("all_source_issues_cleared") is False
            and data.get("source_authority_verified") is False
            and data.get("human_identity_authenticated") is False
            and data.get("real_world_accuracy_proven") is False
            and data.get("release_approved") is False,
            "Source quality assessment claims unsupported authority",
        )
        rows = data.get("cases")
        number = data.get("case_count")
        counts = data.get("priority_counts")
        signals = data.get("risk_flag_counts")
        _require(
            type(number) is int
            and 1 <= number <= 4000
            and type(rows) is list
            and len(rows) == number
            and type(counts) is dict
            and type(signals) is dict,
            "Source quality assessment does not cover source cases",
        )
        _require(
            all(type(value) is int and value >= 0 for value in counts.values())
            and sum(counts.values()) == number
            and all(
                key
                in {"blocked", "reinspection_required", "verify_source", "source_review_pending"}
                for key in counts
            ),
            "Source quality priority counters are contradictory",
        )
        _require(
            all(type(value) is int and 0 <= value <= number for value in signals.values()),
            "Source quality risk counters are invalid",
        )
        _require(
            type(data.get("anomaly_count")) is int
            and type(data.get("open_anomaly_count")) is int
            and 0 <= data["open_anomaly_count"] <= data["anomaly_count"] <= 4000,
            "Source quality anomaly summary is invalid",
        )
        for row in rows:
            _require(
                type(row) is dict
                and row.get("source_authority_verified") is False
                and row.get("reviewer_identity_authenticated") is False
                and row.get("source_audit_status") in counts
                and type(row.get("source_quote_fingerprints")) is list
                and 1 <= len(row["source_quote_fingerprints"]) <= 16,
                "Private quality row cannot verify an authority or have invalid references",
            )
            for sha in row["source_quote_fingerprints"]:
                try:
                    sha256_field(sha, label="quality source quote hash")
                except ReviewWireError as exc:
                    raise EvidenceManifestError(
                        "Private quality source quote hash is invalid"
                    ) from exc
    if role == "review_round_plan":
        _require(
            data.get("machine_predictions_used_for_assignment") is False
            and data.get("reviewer_identity_authenticated") is False
            and data.get("source_authority_verified") is False
            and data.get("release_approved") is False,
            "Review-round plan asserts unsupported authority",
        )
    if role == "review_round_assessment":
        _require(
            data.get("reviewer_identity_authenticated") is False
            and data.get("source_authority_verified") is False
            and data.get("real_world_accuracy_proven") is False
            and data.get("release_approved") is False,
            "Review-round assessment asserts unsupported conclusions",
        )
    if "authority_verified" in data:
        _require(
            data["authority_verified"] is False, "Artifact attempts to assert source authority"
        )
    if "release_approved" in data:
        _require(data["release_approved"] is False, "Artifact attempts to assert release approval")
    if "latest_pdf_is_current" in data:
        _require(
            data["latest_pdf_is_current"] is False,
            "Artifact attempts to assert current official validity",
        )
    return data


def _cross_references(data: dict[str, Any]) -> dict[str, str]:
    """Keep only known public-shape SHA digest fields, never original metadata."""
    candidates = (
        "chain_sha256",
        "corpus_sha256",
        "plan_sha256",
        "packet_sha256",
        "assessment_sha256",
        "comparison_sha256",
        "source_sha256",
        "root_packet_sha256",
    )
    result = {}
    for key in candidates:
        if key not in data:
            continue
        try:
            result[key] = sha256_field(data[key], label="source digest")
        except ReviewWireError as exc:
            raise EvidenceManifestError("Artifact references an invalid source digest") from exc
    # The per-page atlas keeps source digests inside document rows, while
    # independent assurance and comparison artifacts use top-level digests.
    # Promote only the two bounded, role-labeled SHA values to relationships;
    # do not export page quotations, filenames or arbitrary metadata.
    if data.get("kind") == "noticebridge-private-page-extraction-atlas":
        documents = data.get("documents")
        _require(
            type(documents) is list and len(documents) == 2,
            "Page atlas source summary must include two documents",
        )
        for expected, record in zip(("original", "revised"), documents, strict=True):
            _require(
                type(record) is dict
                and record.get("role") == expected
                and type(record.get("page_count")) is int
                and 1 <= record["page_count"] <= 80,
                "Invalid role or page count in atlas source summary",
            )
            try:
                result[f"source_{expected}_sha256"] = sha256_field(
                    record.get("sha256"),
                    label="atlas source fingerprint",
                )
            except ReviewWireError as exc:
                raise EvidenceManifestError("Invalid page atlas source hash") from exc
    if "source_fingerprints" in data:
        sources = data["source_fingerprints"]
        _require(
            type(sources) is dict
            and set(sources).issubset({"original", "revised"})
            and len(sources) == 2,
            "Invalid source-role fingerprints",
        )
        for role, value in sources.items():
            try:
                result[f"source_{role}_sha256"] = sha256_field(value, label="source PDF hash")
            except ReviewWireError as exc:
                raise EvidenceManifestError("Artifact source role has an invalid digest") from exc
    _require(len(result) <= MAX_REFERENCES, "Too many exported source reference hashes")
    return result


def _role(raw: object) -> str:
    _require(type(raw) is str and raw in ARTIFACT_ROLES, "An evidence role is not supported")
    return raw


def inspect_artifact(path: Path, role: str, order: int) -> Artifact:
    """Hash local bytes and audit safe schema metadata without exposing content."""
    role = _role(role)
    _require(
        type(order) is int and 0 <= order < MAX_MANIFEST_ITEMS, "Evidence record ordinal is invalid"
    )
    content = _read_source(path, MAX_ARTIFACT_BYTES)
    sha = hashlib.sha256(content).hexdigest()
    if role in SOURCE_ROLES:
        # This is a format marker check, not a complete PDF parser validation.
        _require(content.startswith(b"%PDF-"), "A PDF source lacks the expected file marker")
        kind = "local_pdf_bytes"
        references = {}
    else:
        _require(len(content) <= MAX_JSON_BYTES, "JSON evidence is above its import size limit")
        document = _strict_document(content, role=role)
        kind = document.get("kind")
        _require(
            type(kind) is str and len(kind) <= 100 and kind.strip() == kind,
            "Artifact is missing a bounded JSON kind",
        )
        references = _cross_references(document)
    return Artifact(
        order=order,
        role=role,
        content_sha256=sha,
        content_bytes=len(content),
        source_kind=kind,
        related_digests=references,
    )


def _validate_entries(entries: list[tuple[str, Path]]) -> None:
    _require(
        type(entries) is list and 1 <= len(entries) <= MAX_MANIFEST_ITEMS,
        "An evidence inventory requires 1–2048 explicit files",
    )
    normalized_paths = set()
    for role, path in entries:
        _role(role)
        _require(isinstance(path, Path), "Expected an explicitly selected local path")
        canonical = str(path.absolute())
        _require(canonical not in normalized_paths, "The same private source file was listed twice")
        normalized_paths.add(canonical)


def _relationships(items: list[Artifact]) -> dict[str, Any]:
    """Flag, never certify, common declared source relationships."""
    source = {item.role: item for item in items if item.role in SOURCE_ROLES}
    conflicts = []
    links = []
    for item in items:
        for related_role in ("original", "revised"):
            key = f"source_{related_role}_sha256"
            digest = item.related_digests.get(key)
            if digest is None:
                continue
            physical_role = f"{related_role}_pdf"
            physical = source.get(physical_role)
            if physical is None:
                continue
            record = {
                "item": item.order,
                "source_role": physical_role,
                "expected_sha256": digest,
                "source_sha256": physical.content_sha256,
            }
            if digest != physical.content_sha256:
                conflicts.append(record)
            else:
                links.append(record)
    indexes = [item for item in items if item.role == "revision_chain_index"]
    audits = [item for item in items if item.role == "revision_chain_audit"]
    for first in indexes:
        for second in audits:
            a = first.related_digests.get("chain_sha256")
            b = second.related_digests.get("chain_sha256")
            if a != b:
                conflicts.append(
                    {
                        "item": second.order,
                        "source_role": "revision_chain_index",
                        "expected_sha256": a,
                        "source_sha256": b,
                    }
                )
            else:
                links.append(
                    {
                        "item": second.order,
                        "source_role": "revision_chain_index",
                        "expected_sha256": a,
                        "source_sha256": b,
                    }
                )
    _require(not conflicts, "Declared source digests conflict with included local artifacts")
    return {
        "source_links_checked": len(links),
        "unresolved_relationships": len([item for item in items if item.related_digests])
        - len({r["item"] for r in links}),
        "cryptographic_signatures_verified": False,
        "issuer_identity_verified": False,
        "reviewer_identity_verified": False,
    }


def create_manifest(entries: list[tuple[str, Path]]) -> dict[str, Any]:
    """Produce a deterministic content-addressed, quote-free evidence inventory."""
    _validate_entries(entries)
    items = [
        inspect_artifact(path, role, position) for position, (role, path) in enumerate(entries)
    ]
    fingerprints = [item.content_sha256 for item in items]
    _require(
        len(fingerprints) == len(set(fingerprints)),
        "Repeated byte-identical artifacts were supplied under different roles",
    )
    connections = _relationships(items)
    wire = [item.to_dict() for item in items]
    digest = canonical_digest(wire)
    return {
        "kind": MANIFEST_KIND,
        "schema_version": 1,
        "manifest_sha256": digest,
        "entry_count": len(items),
        "entries": wire,
        "relationships": connections,
        "all_sources_reinspected": True,
        "hashes_checked_only": True,
        "issuer_identity_verified": False,
        "reviewer_identity_verified": False,
        "independent_human_review_verified": False,
        "source_series_complete": False,
        "release_approved": False,
        "limitations": [
            "SHA-256 bytes do not provide digital signature authentication.",
            "Both source files and manifest can be changed together without detection here.",
            "External issuer publications and human decisions need separate review.",
        ],
    }


def validate_manifest(raw: object) -> dict[str, Any]:
    """Validate imported inventory structure without trusting self-reported flags."""
    expected = {
        "kind",
        "schema_version",
        "manifest_sha256",
        "entry_count",
        "entries",
        "relationships",
        "all_sources_reinspected",
        "hashes_checked_only",
        "issuer_identity_verified",
        "reviewer_identity_verified",
        "independent_human_review_verified",
        "source_series_complete",
        "release_approved",
        "limitations",
    }
    data = _exact(raw, expected, "private inventory")
    _require(
        data["kind"] == MANIFEST_KIND
        and type(data["schema_version"]) is int
        and data["schema_version"] == 1,
        "Unsupported inventory schema",
    )
    entries = data["entries"]
    _require(
        type(entries) is list and 1 <= len(entries) <= MAX_MANIFEST_ITEMS,
        "Inventory record count is unsafe",
    )
    _require(
        type(data["entry_count"]) is int and data["entry_count"] == len(entries),
        "Inventoried source count is inconsistent",
    )
    reconstructed = []
    for index, raw_item in enumerate(entries):
        expected_item = {
            "order",
            "role",
            "content_sha256",
            "content_bytes",
            "source_kind",
            "related_digests",
            "quote_bytes_exported",
            "identity_authenticated",
        }
        item = _exact(raw_item, expected_item, "source record")
        _require(
            type(item["order"]) is int and item["order"] == index,
            "Inventory source order is ambiguous",
        )
        role = _role(item["role"])
        try:
            sha256_field(item["content_sha256"], label="source fingerprint")
        except ReviewWireError as exc:
            raise EvidenceManifestError("Inventory contains invalid digest") from exc
        _require(
            type(item["content_bytes"]) is int and 0 < item["content_bytes"] <= MAX_ARTIFACT_BYTES,
            "Inventory byte length is invalid",
        )
        _require(
            type(item["source_kind"]) is str and 1 <= len(item["source_kind"]) <= 100,
            "Invalid source kind",
        )
        refs = item["related_digests"]
        _require(type(refs) is dict and len(refs) <= MAX_REFERENCES, "Invalid source reference set")
        for ref_name, value in refs.items():
            _require(
                type(ref_name) is str
                and ref_name
                in {
                    "chain_sha256",
                    "corpus_sha256",
                    "plan_sha256",
                    "packet_sha256",
                    "root_packet_sha256",
                    "assessment_sha256",
                    "comparison_sha256",
                    "source_sha256",
                    "source_original_sha256",
                    "source_revised_sha256",
                },
                "Invalid exported source reference label",
            )
            try:
                sha256_field(value, label="source reference")
            except ReviewWireError as exc:
                raise EvidenceManifestError("Invalid inventory source reference hash") from exc
        _require(
            item["quote_bytes_exported"] is False and item["identity_authenticated"] is False,
            "Inventory cannot self-certify identity or source content",
        )
        reconstructed.append(
            Artifact(
                order=index,
                role=role,
                content_sha256=item["content_sha256"],
                content_bytes=item["content_bytes"],
                source_kind=item["source_kind"],
                related_digests=refs,
            )
        )
    digest = canonical_digest([item.to_dict() for item in reconstructed])
    _require(data["manifest_sha256"] == digest, "Manifest digest mismatch")
    _require(
        all(
            data[key] is False
            for key in (
                "issuer_identity_verified",
                "reviewer_identity_verified",
                "independent_human_review_verified",
                "source_series_complete",
                "release_approved",
            )
        ),
        "Manifest tries to certify identity or release status",
    )
    _require(
        data["all_sources_reinspected"] is True and data["hashes_checked_only"] is True,
        "Invalid inventory inspection semantics",
    )
    _require(
        type(data["limitations"]) is list
        and 1 <= len(data["limitations"]) <= 20
        and all(type(x) is str and len(x) <= 300 for x in data["limitations"]),
        "Inventory limitations are invalid",
    )
    _require(type(data["relationships"]) is dict, "Inventory relationship object is missing")
    expected_relationships = _relationships(reconstructed)
    _require(
        data["relationships"] == expected_relationships,
        "Manifest declared relationships contradict source records",
    )
    _require(
        len({item.content_sha256 for item in reconstructed}) == len(reconstructed),
        "Duplicate byte-identical inventory records",
    )
    return data


def verify_manifest(raw: object, entries: list[tuple[str, Path]]) -> dict[str, Any]:
    """Rehash actual bytes and compare the full record sequence and relationships."""
    imported = validate_manifest(raw)
    recreated = create_manifest(entries)
    _require(
        recreated == imported,
        "Actual source artifact bytes or order differ from the saved inventory",
    )
    return {
        "kind": "noticebridge-private-artifact-inventory-verification",
        "manifest_sha256": recreated["manifest_sha256"],
        "entry_count": recreated["entry_count"],
        "hashes_rechecked": True,
        "issuer_identity_verified": False,
        "reviewer_identity_verified": False,
        "release_approved": False,
    }
