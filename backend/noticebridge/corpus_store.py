"""Private, no-clobber storage and source validation for corpus registry revisions.

A registry version is immutable after publication. Registering another source
produces a *new* .json snapshot, not an in-place mutation of an existing file.
The caller is responsible for retaining local PDF bytes and for verifying issuer
authenticity independently; neither the source URL nor a SHA-256 digest is proof
of who published a document.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .corpus_process import CorpusWorkerError, isolated_signature
from .corpus_registry import (
    MAX_PDF_BYTES,
    CorpusRegistry,
    SourceRecord,
    append_source,
    corpus_digest,
    freeze_registry,
    load_registry,
    make_source,
    new_registry,
    validate_registry,
)
from .review_wire import ReviewWireError, private_read, private_write, require


@dataclass(frozen=True)
class SourceFingerprint:
    """Byte-level identity, not publisher identity."""

    sha256: str
    size: int
    page_count: int
    text_signature: dict[str, Any] | None


class CorpusStoreError(ValueError):
    """A bounded source-free error suitable for CLI presentation."""


def read_source_bytes(path: Path) -> bytes:
    """Read an exact bounded PDF without following arbitrary remote URLs."""
    if path.suffix.casefold() != ".pdf":
        raise CorpusStoreError("Source must be a local .pdf file")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_PDF_BYTES + 1)
    except OSError as exc:
        raise CorpusStoreError("Cannot read local source PDF") from exc
    if not data or len(data) > MAX_PDF_BYTES:
        raise CorpusStoreError("Local PDF must be nonempty and at most 10 MiB")
    if not data.lstrip().startswith(b"%PDF-"):
        raise CorpusStoreError("Local source is not recognized as PDF bytes")
    return data


def fingerprint_source(
    path: Path, *, page_count: int, index_text: bool = True
) -> SourceFingerprint:
    """Verify the registered page count using the isolated native PDF worker.

    Even for no-text indexing, validate the source using the process. Avoid
    silently registering a guessed page count. A single worker does not provide
    a production-grade security sandbox.
    """
    data = read_source_bytes(path)
    sha256 = hashlib.sha256(data).hexdigest()
    try:
        signature = isolated_signature(data, page_count=page_count)
    except CorpusWorkerError as exc:
        raise CorpusStoreError("Local PDF could not be indexed or its page count differs") from exc
    return SourceFingerprint(
        sha256=sha256,
        size=len(data),
        page_count=page_count,
        text_signature=signature if index_text else None,
    )


def read_registry(path: Path) -> CorpusRegistry:
    """Load a strict private JSON snapshot without rewriting it."""
    try:
        return load_registry(private_read(path))
    except (ReviewWireError, OSError) as exc:
        raise CorpusStoreError("Invalid source-corpus snapshot") from exc


def write_registry(path: Path, registry: CorpusRegistry) -> str:
    """Publish an immutable source corpus snapshot, refusing existing names."""
    validate_registry(registry)
    private_write(path, registry.to_dict())
    return corpus_digest(registry)


def initialize_registry(path: Path) -> str:
    return write_registry(path, new_registry())


def add_local_source(
    registry: CorpusRegistry,
    *,
    path: Path,
    page_count: int,
    issuer_id: str,
    event_family: str,
    notice_role: str,
    cohort: str,
    source_url: str | None,
    retrieved_on: str,
    published_on: str | None = None,
    rights: str = "unknown",
    permission_note: str = "",
    index_text: bool = True,
) -> tuple[CorpusRegistry, SourceRecord]:
    """Register exactly one file with source-bound optional text similarity.

    All user-supplied metadata is checked before opening the PDF worker. This
    also prevents frozen registries from running an unnecessary native parser.
    """
    require(registry.state == "collecting", "Frozen source corpus cannot be modified")
    # Validate metadata with a placeholder fingerprint before expensive parsing.
    # The returned object is discarded; the real file hash is computed below.
    make_source(
        issuer_id=issuer_id,
        event_family=event_family,
        notice_role=notice_role,
        cohort=cohort,
        sha256="0" * 64,
        pdf_bytes=1,
        page_count=page_count,
        source_filename=path.name,
        source_url=source_url,
        retrieved_on=retrieved_on,
        published_on=published_on,
        rights=rights,
        permission_note=permission_note,
    )
    source = fingerprint_source(path, page_count=page_count, index_text=index_text)
    record = make_source(
        issuer_id=issuer_id,
        event_family=event_family,
        notice_role=notice_role,
        cohort=cohort,
        sha256=source.sha256,
        pdf_bytes=source.size,
        page_count=source.page_count,
        source_filename=path.name,
        source_url=source_url,
        retrieved_on=retrieved_on,
        published_on=published_on,
        rights=rights,
        permission_note=permission_note,
        text_signature=source.text_signature,
    )
    updated = append_source(registry, record)
    return updated, record


def append_batch(
    registry: CorpusRegistry, specs: Iterable[dict[str, Any]], *, base_directory: Path
) -> tuple[CorpusRegistry, tuple[SourceRecord, ...]]:
    """Build an all-or-nothing batch. No output is published on error.

    Caller chooses local source files through the manifest; no URL is fetched.
    Relative paths cannot escape the manifest's parent directory, which avoids
    a shared manifest pulling in unrelated local private files by accident.
    """
    require(registry.state == "collecting", "Frozen source corpus cannot be modified")
    result = registry
    records: list[SourceRecord] = []
    specs = list(specs)
    require(0 < len(specs) <= 200, "Batch contains no sources or exceeds the limit")
    for entry in specs:
        require(type(entry) is dict, "Invalid source batch entry")
        required = {
            "path",
            "page_count",
            "issuer_id",
            "event_family",
            "notice_role",
            "cohort",
            "source_url",
            "retrieved_on",
            "published_on",
            "rights",
            "permission_note",
            "index_text",
        }
        require(entry.keys() == required, "Invalid corpus batch source fields")
        relative = entry["path"]
        require(
            type(relative) is str
            and relative
            and len(relative) <= 300
            and "\\" not in relative
            and "\x00" not in relative,
            "Invalid source-relative path",
        )
        part = Path(relative)
        require(
            not part.is_absolute()
            and ".." not in part.parts
            and len(part.parts) <= 8
            and part.suffix.casefold() == ".pdf",
            "Source path escapes the local batch directory",
        )
        require(type(entry["index_text"]) is bool, "Invalid text-index flag")
        try:
            path = (base_directory / part).resolve(strict=True)
            parent = base_directory.resolve(strict=True)
            path.relative_to(parent)
        except (OSError, ValueError) as exc:
            raise CorpusStoreError("Source path resolves outside manifest directory") from exc
        result, record = add_local_source(
            result,
            path=path,
            page_count=entry["page_count"],
            issuer_id=entry["issuer_id"],
            event_family=entry["event_family"],
            notice_role=entry["notice_role"],
            cohort=entry["cohort"],
            source_url=entry["source_url"],
            retrieved_on=entry["retrieved_on"],
            published_on=entry["published_on"],
            rights=entry["rights"],
            permission_note=entry["permission_note"],
            index_text=entry["index_text"],
        )
        records.append(record)
    return result, tuple(records)


def verify_source(path: Path, record: SourceRecord, *, reindex: bool = False) -> dict:
    """Verify exact-byte identity without treating hashes as issuer signatures."""
    data = read_source_bytes(path)
    valid = hashlib.sha256(data).hexdigest() == record.sha256 and len(data) == record.pdf_bytes
    if valid and reindex:
        try:
            actual = isolated_signature(data, page_count=record.page_count)
        except CorpusWorkerError as exc:
            raise CorpusStoreError("Source PDF cannot be reindexed") from exc
        if record.text_signature is not None:
            valid = actual == record.text_signature
    return {
        "source_id": record.source_id,
        "byte_fingerprint_matches": valid,
        "native_text_reindexed": bool(reindex and valid),
        "source_authenticity_verified": False,
        "publisher_authority_verified": False,
    }


def freeze_and_write(registry: CorpusRegistry, path: Path) -> str:
    return write_registry(path, freeze_registry(registry))
