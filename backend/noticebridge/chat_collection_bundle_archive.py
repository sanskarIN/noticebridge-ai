"""Portable, deterministic containers for private collection audit artifacts.

Archives are uncompressed, contain only fixed filenames, and bind exact bytes
through the existing manifest. They are not encrypted, authenticated, or proof
of answer accuracy. No PDF bytes, unknown files or directory paths are copied.
"""

import io
import os
import stat
import struct
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .chat_collection_bundle import (
    ARTIFACTS,
    MAX_MANIFEST,
    MAX_TOTAL,
    BundleError,
    Inspector,
    Pin,
    digest,
    fail,
    load_pinned,
    parse_manifest,
    read_regular,
    validate_digest,
    verify_artifacts,
)
from .chat_collection_bundle_receipt import MAX_RECEIPT, parse_receipt, replay_artifacts

MANIFEST_NAME = "manifest.json"
RECEIPT_NAME = "receipt.json"
MAX_ARCHIVE = MAX_TOTAL + MAX_MANIFEST + MAX_RECEIPT + 16384
FORMAT = "noticebridge-collection-bundle-archive-inspection"
POLICY = "Exact portable artifact bytes and receipt structure only; no audit replay."
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class Archive:
    manifest: bytes
    pins: tuple[Pin, ...]
    artifacts: dict[str, bytes]
    receipt: bytes | None
    sha256: str

    def entries(self) -> dict[str, bytes]:
        files = {MANIFEST_NAME: self.manifest}
        files.update({ARTIFACTS[role].filename: raw for role, raw in self.artifacts.items()})
        if self.receipt is not None:
            files[RECEIPT_NAME] = self.receipt
        return files


def check_expected(actual: str, expected: str | None) -> bool:
    if expected is None:
        return False
    if validate_digest(expected) != actual:
        fail()
    return True


def make_zip(entries: dict[str, bytes]) -> bytes:
    """One fixed wire representation; no timestamps, compression, or extra metadata."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED, allowZip64=False) as out:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=ZIP_EPOCH)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            info.compress_type = zipfile.ZIP_STORED
            out.writestr(info, entries[name])
    raw = buffer.getvalue()
    if len(raw) > MAX_ARCHIVE:
        fail()
    return raw


def pack_archive(
    root: Path, manifest: bytes, *, receipt: bytes | None = None,
    expected_manifest_sha256: str | None = None,
    expected_receipt_sha256: str | None = None,
) -> bytes:
    pins = parse_manifest(manifest)
    check_expected(digest(manifest), expected_manifest_sha256)
    if receipt is not None:
        parsed = parse_receipt(receipt, manifest)
        check_expected(parsed.sha256, expected_receipt_sha256)
    elif expected_receipt_sha256 is not None:
        fail()
    artifacts = load_pinned(root, pins)
    return make_zip(Archive(manifest, pins, artifacts, receipt, "").entries())


def validate_entry(info: zipfile.ZipInfo, maximum: int) -> None:
    if (
        info.orig_filename != info.filename
        or info.is_dir()
        or info.flag_bits != 0
        or info.compress_type != zipfile.ZIP_STORED
        or not 1 <= info.file_size <= maximum
        or info.compress_size != info.file_size
        or info.extra
        or info.comment
        or info.date_time != ZIP_EPOCH
        or info.create_system != 3
        or info.external_attr != (stat.S_IFREG | 0o600) << 16
    ):
        fail()


def read_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, maximum: int) -> bytes:
    validate_entry(info, maximum)
    with archive.open(info) as stream:
        data = stream.read(maximum + 1)
        if len(data) != info.file_size or stream.read(1):
            fail()
    return data



def preflight_directory(raw: bytes, maximum_entries: int) -> None:
    """Reject oversized or misleading ZIP directories before zipfile allocates entries."""
    # Canonical archives always have a 22-byte, comment-free end record and
    # a small central directory. No ZIP64 or multi-disk archives are permitted.
    if len(raw) < 22 or raw[-22:-18] != b"PK\x05\x06":
        fail()
    disk, directory_disk, local_count, count, size, offset, comment = struct.unpack(
        "<4H2IH", raw[-18:],
    )
    if (
        disk or directory_disk or comment or local_count != count
        or not 2 <= count <= maximum_entries
        or not 46 * count <= size <= 256 * count
        or not 0 < offset < len(raw) - 22
        or offset + size != len(raw) - 22
    ):
        fail()
    # zipfile derives its allocation count from the directory bytes, not just
    # the claimed count. Walk the fixed-length headers independently and bound
    # their actual count, lengths and offsets before handing them to zipfile.
    cursor = offset
    for _ in range(count):
        if cursor + 46 > len(raw) - 22 or raw[cursor:cursor + 4] != b"PK\x01\x02":
            fail()
        name_length, extra_length, comment_length, start_disk = struct.unpack_from(
            "<4H", raw, cursor + 28,
        )
        local_offset, = struct.unpack_from("<I", raw, cursor + 42)
        if (
            not 1 <= name_length <= 64 or extra_length or comment_length
            or start_disk or local_offset >= offset
            or raw[local_offset:local_offset + 4] != b"PK\x03\x04"
        ):
            fail()
        cursor += 46 + name_length
    if cursor != len(raw) - 22:
        fail()

def read_archive(
    raw: bytes, *, expected_archive_sha256: str | None = None,
    expected_manifest_sha256: str | None = None,
    expected_receipt_sha256: str | None = None,
) -> Archive:
    """Reject anything outside the canonical stored ZIP subset before publication.

    A bounded byte buffer is used throughout; never extract names from the ZIP
    onto a filesystem. Re-encoding rejects hidden prefixes, trailing data,
    duplicate local headers, and noncanonical central directory metadata.
    """
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_ARCHIVE:
        fail()
    fingerprint = digest(raw)
    check_expected(fingerprint, expected_archive_sha256)
    allowed = {MANIFEST_NAME, RECEIPT_NAME, *(spec.filename for spec in ARTIFACTS.values())}
    preflight_directory(raw, len(allowed))
    try:
        with zipfile.ZipFile(io.BytesIO(raw), "r", allowZip64=False) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if (
                archive.comment
                or not 2 <= len(names) <= len(allowed)
                or names != sorted(set(names))
                or not set(names) <= allowed
                or MANIFEST_NAME not in names
            ):
                fail()
            entries = dict(zip(names, infos, strict=True))
            manifest = read_entry(archive, entries[MANIFEST_NAME], MAX_MANIFEST)
            pins = parse_manifest(manifest)
            check_expected(digest(manifest), expected_manifest_sha256)
            expected_names = {MANIFEST_NAME, *(ARTIFACTS[p.role].filename for p in pins)}
            if RECEIPT_NAME in entries:
                expected_names.add(RECEIPT_NAME)
            if set(entries) != expected_names:
                fail()
            artifacts = {}
            for pin in pins:
                info = entries[ARTIFACTS[pin.role].filename]
                data = read_entry(archive, info, pin.size)
                if len(data) != pin.size or digest(data) != pin.sha256:
                    fail()
                artifacts[pin.role] = data
            receipt = None
            if RECEIPT_NAME in entries:
                receipt = read_entry(archive, entries[RECEIPT_NAME], MAX_RECEIPT)
                parsed = parse_receipt(receipt, manifest)
                check_expected(parsed.sha256, expected_receipt_sha256)
            elif expected_receipt_sha256 is not None:
                fail()
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile,
            zipfile.LargeZipFile, NotImplementedError, OverflowError, struct.error) as error:
        raise BundleError("Invalid collection bundle.") from error
    result = Archive(manifest, pins, artifacts, receipt, fingerprint)
    if make_zip(result.entries()) != raw:
        fail()
    return result


def inspect_archive(
    raw: bytes, *, expected_archive_sha256: str | None = None,
    expected_manifest_sha256: str | None = None,
    expected_receipt_sha256: str | None = None,
) -> dict:
    archive = read_archive(
        raw, expected_archive_sha256=expected_archive_sha256,
        expected_manifest_sha256=expected_manifest_sha256,
        expected_receipt_sha256=expected_receipt_sha256,
    )
    return {
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "archive_sha256": archive.sha256,
        "archive_bytes": len(raw),
        "manifest_sha256": digest(archive.manifest),
        "receipt_sha256": digest(archive.receipt) if archive.receipt is not None else None,
        "expected_archive_digest_matched": expected_archive_sha256 is not None,
        "expected_manifest_digest_matched": expected_manifest_sha256 is not None,
        "expected_receipt_digest_matched": expected_receipt_sha256 is not None,
        "canonical_archive_verified": True,
        "artifact_bytes_verified": True,
        "receipt_structure_consistent": True if archive.receipt is not None else None,
        "saved_observations_recomputed": False,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "pdf_bytes_verified": False,
        "archive_authenticated": False,
        "native_extraction_replayed": False,
        "retrieval_replayed": False,
        "artifacts": [pin.wire() for pin in archive.pins],
    }


def publish_file(path: Path, raw: bytes) -> None:
    """Publish once using an exclusive hard link; fail closed if unsupported."""
    if not path.parent.is_dir() or path.parent.is_symlink():
        fail()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=".noticebridge-", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            if stream.write(raw) != len(raw):
                fail()
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    except OSError as error:
        raise BundleError("Invalid collection bundle.") from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def unpack_archive(
    raw: bytes, destination: Path, *, expected_archive_sha256: str | None = None,
    expected_manifest_sha256: str | None = None,
    expected_receipt_sha256: str | None = None,
) -> None:
    """Validate before creating a fresh private directory; never overwrite files.

    On an ordinary write failure, remove only files this invocation created.
    This is not a filesystem sandbox or crash-atomic directory transaction.
    The parent must be a trusted directory not subject to concurrent mutation.
    """
    archive = read_archive(
        raw, expected_archive_sha256=expected_archive_sha256,
        expected_manifest_sha256=expected_manifest_sha256,
        expected_receipt_sha256=expected_receipt_sha256,
    )
    if not destination.parent.is_dir() or destination.parent.is_symlink():
        fail()
    created = False
    paths = []
    try:
        destination.mkdir(mode=0o700, exist_ok=False)
        created = True
        for name, data in sorted(archive.entries().items()):
            path = destination / name
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            fd = os.open(path, flags, 0o600)
            paths.append(path)
            with os.fdopen(fd, "wb") as stream:
                if stream.write(data) != len(data):
                    fail()
                stream.flush()
                os.fsync(stream.fileno())
    except (OSError, BundleError) as error:
        if created:
            for path in reversed(paths):
                path.unlink(missing_ok=True)
            destination.rmdir()
        raise BundleError("Invalid collection bundle.") from error


def read_archive_file(path: Path) -> bytes:
    return read_regular(path, MAX_ARCHIVE)


def audit_archive(
    raw: bytes, inspect: Inspector, *, pdfs: list[Path] | None = None,
    expected_archive_sha256: str | None = None,
    expected_manifest_sha256: str | None = None,
    expected_receipt_sha256: str | None = None,
    replay: bool = False,
) -> dict:
    """Recompute pinned artifact audits directly, with no temporary extraction."""
    if type(replay) is not bool:
        fail()
    loaded = read_archive(
        raw, expected_archive_sha256=expected_archive_sha256,
        expected_manifest_sha256=expected_manifest_sha256,
        expected_receipt_sha256=expected_receipt_sha256,
    )
    if replay:
        if loaded.receipt is None:
            fail()
        report = replay_artifacts(
            loaded.artifacts, loaded.receipt, loaded.manifest, inspect,
            expected_receipt_sha256=expected_receipt_sha256,
            expected_manifest_sha256=expected_manifest_sha256, pdfs=pdfs,
        )
    else:
        report = verify_artifacts(
            loaded.artifacts, loaded.manifest, inspect,
            expected_manifest_sha256=expected_manifest_sha256, pdfs=pdfs,
        )
    # Keep the original audit/receipt schema nested and unmodified, so consumers
    # can separately check it using the existing receipt protocol.
    return {
        "format": "noticebridge-collection-bundle-archive-audit",
        "version": 1,
        "policy": "Fresh local audit on pinned archived bytes; no authority or accuracy claim.",
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "archive_authenticated": False,
        "archive_sha256": loaded.sha256,
        "manifest_sha256": digest(loaded.manifest),
        "receipt_sha256": digest(loaded.receipt) if loaded.receipt is not None else None,
        "expected_archive_digest_matched": expected_archive_sha256 is not None,
        "expected_manifest_digest_matched": expected_manifest_sha256 is not None,
        "expected_receipt_digest_matched": expected_receipt_sha256 is not None,
        "artifact_bytes_verified": True,
        "archived_receipt_replayed": replay,
        "audit": report,
    }
