"""Bounded, reproducible, offline handoff of a blinded review and source PDFs.

The archive intentionally excludes the private coordinator key, comparison
report, model labels, reviewer identity and any network retrieval coordinates.
It is a private source handoff, not an assertion of publication authenticity,
redistribution permission or participant independence. The operator must
establish permission before distributing the source PDFs.

Import and export fail closed on unknown members, duplicate ZIP entries,
symlinks, unsupported compression, changed source bytes and resource overruns.
Archives use stable member names; no upload-controlled path is ever extracted.
"""

from __future__ import annotations

import io
import os
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .review_packets import validate_packet
from .review_wire import (
    ReviewWireError,
    canonical_bytes,
    canonical_digest,
    digest,
    strict_json,
)

HANDOFF_KIND = "noticebridge-private-blinded-pdf-handoff"
HANDOFF_VERSION = 1
MANIFEST_NAME = "manifest.json"
PACKET_NAME = "packet.json"
PDF_NAMES = {"original": "original.pdf", "revised": "revised.pdf"}
MEMBERS = frozenset({MANIFEST_NAME, PACKET_NAME, *PDF_NAMES.values()})
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PACKET_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_BYTES = 40 * 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024
ZIP_FILE_MODE = 0o100600
ZIP_DATE = (2020, 1, 1, 0, 0, 0)


class HandoffError(ValueError):
    """A private PDF handoff is invalid. No source content appears in errors."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise HandoffError(message)


def _packet(value: object) -> dict[str, Any]:
    try:
        return validate_packet(value)
    except ReviewWireError as exc:
        raise HandoffError("Blinded review packet is invalid") from exc


def _source(payload: object, role: str, packet: dict) -> bytes:
    _check(
        type(payload) is bytes and 0 < len(payload) <= MAX_PDF_BYTES,
        f"{role} source PDF exceeds the safe size limit or is empty",
    )
    _check(
        payload[:1024].lstrip().startswith(b"%PDF-"),
        f"{role} source does not have a recognized PDF signature",
    )
    _check(
        digest(payload) == packet["source_fingerprints"][role],
        f"{role} source bytes do not match the blinded packet",
    )
    return payload


def _member(name: str, body: bytes) -> dict[str, Any]:
    return {"name": name, "sha256": digest(body), "size_bytes": len(body)}


def _manifest(packet: dict, files: dict[str, bytes]) -> dict[str, Any]:
    return {
        "kind": HANDOFF_KIND,
        "schema_version": HANDOFF_VERSION,
        "packet_sha256": canonical_digest(packet),
        "source_fingerprints": packet["source_fingerprints"].copy(),
        "members": [
            _member(name, files[name])
            for name in (PACKET_NAME, PDF_NAMES["original"], PDF_NAMES["revised"])
        ],
        "private_coordinator_key_included": False,
        "machine_labels_included": False,
        "issuer_authority_verified": False,
        "reviewer_identity_verified": False,
        "distribution_permission_verified": False,
        "requires_independent_manual_review": True,
    }


def create_handoff(packet: dict, original: bytes, revised: bytes) -> bytes:
    """Assemble deterministic bytes; never consult environment or a URL."""
    checked = _packet(packet)
    first = _source(original, "original", checked)
    second = _source(revised, "revised", checked)
    encoded = canonical_bytes(checked) + b"\n"
    _check(len(encoded) <= MAX_PACKET_BYTES, "Blinded review packet is too large")
    files = {PACKET_NAME: encoded, PDF_NAMES["original"]: first, PDF_NAMES["revised"]: second}
    manifest_bytes = canonical_bytes(_manifest(checked, files)) + b"\n"
    _check(len(manifest_bytes) <= MAX_MANIFEST_BYTES, "Handoff manifest is too large")
    files[MANIFEST_NAME] = manifest_bytes
    output = io.BytesIO()
    with zipfile.ZipFile(
        output, "w", compression=zipfile.ZIP_STORED, allowZip64=False, strict_timestamps=True
    ) as archive:
        for name in (MANIFEST_NAME, PACKET_NAME, PDF_NAMES["original"], PDF_NAMES["revised"]):
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.external_attr = ZIP_FILE_MODE << 16
            archive.writestr(info, files[name])
    payload = output.getvalue()
    _check(len(payload) <= MAX_ARCHIVE_BYTES, "PDF handoff ZIP exceeds the size limit")
    return payload


def _validate_member(info: zipfile.ZipInfo) -> None:
    name = info.filename
    _check(name in MEMBERS, "PDF handoff contains an unexpected ZIP member")
    _check(
        not info.is_dir() and not name.startswith("/") and ".." not in name,
        "PDF handoff contains an unsafe path",
    )
    _check(
        info.compress_type == zipfile.ZIP_STORED,
        "PDF handoff contains an unsupported compressed member",
    )
    _check(info.flag_bits & 0x1 == 0, "Encrypted PDF handoffs are not supported")
    _check(info.file_size > 0, "PDF handoff contains an empty ZIP member")
    expected_cap = (
        MAX_MANIFEST_BYTES
        if name == MANIFEST_NAME
        else MAX_PACKET_BYTES
        if name == PACKET_NAME
        else MAX_PDF_BYTES
    )
    _check(
        info.file_size <= expected_cap and info.compress_size <= expected_cap,
        "PDF handoff member exceeds its size budget",
    )
    mode = (info.external_attr >> 16) & 0xFFFF
    _check(
        not mode or stat.S_IFMT(mode) in (0, stat.S_IFREG),
        "PDF handoff contains a non-regular ZIP member",
    )


def _decode_manifest(content: bytes) -> dict:
    try:
        result = strict_json(content, limit=MAX_MANIFEST_BYTES)
    except ReviewWireError as exc:
        raise HandoffError("PDF handoff manifest is not valid strict JSON") from exc
    _check(
        type(result) is dict
        and result.keys()
        == {
            "kind",
            "schema_version",
            "packet_sha256",
            "source_fingerprints",
            "members",
            "private_coordinator_key_included",
            "machine_labels_included",
            "issuer_authority_verified",
            "reviewer_identity_verified",
            "distribution_permission_verified",
            "requires_independent_manual_review",
        },
        "PDF handoff has an unsupported manifest schema",
    )
    _check(
        result["kind"] == HANDOFF_KIND
        and type(result["schema_version"]) is int
        and result["schema_version"] == HANDOFF_VERSION,
        "PDF handoff manifest version is unsupported",
    )
    _check(
        all(
            result[key] is False
            for key in (
                "private_coordinator_key_included",
                "machine_labels_included",
                "issuer_authority_verified",
                "reviewer_identity_verified",
                "distribution_permission_verified",
            )
        )
        and result["requires_independent_manual_review"] is True,
        "PDF handoff asserts unsupported authority or includes coordinator secrets",
    )
    return result


def open_handoff(data: bytes) -> tuple[dict, dict, dict[str, bytes]]:
    """Return (strict manifest, validated blinded packet, exact source PDF bytes).

    Validation binds every archive byte to an independently verified packet
    and protects against ZIP resource exhaustion. Do not echo content in logs.
    """
    _check(
        type(data) is bytes and 0 < len(data) <= MAX_ARCHIVE_BYTES,
        "PDF handoff archive is empty or too large",
    )
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r", allowZip64=False) as archive:
            listing = archive.infolist()
            _check(
                len(listing) == len(MEMBERS) and {entry.filename for entry in listing} == MEMBERS,
                "PDF handoff must contain exactly four unique members",
            )
            _check(
                len({entry.filename for entry in listing}) == len(listing),
                "PDF handoff has duplicate ZIP members",
            )
            for entry in listing:
                _validate_member(entry)
            parts = {}
            for name in MEMBERS:
                info = archive.getinfo(name)
                with archive.open(info, "r") as reader:
                    body = reader.read(info.file_size + 1)
                _check(len(body) == info.file_size, "PDF handoff ZIP member has inconsistent size")
                parts[name] = body
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile) as exc:
        if isinstance(exc, HandoffError):
            raise
        raise HandoffError("PDF handoff ZIP cannot be read safely") from exc
    manifest = _decode_manifest(parts[MANIFEST_NAME])
    try:
        packet = _packet(strict_json(parts[PACKET_NAME], limit=MAX_PACKET_BYTES))
    except ReviewWireError as exc:
        raise HandoffError("PDF handoff blinded packet is invalid strict JSON") from exc
    _check(
        manifest["packet_sha256"] == canonical_digest(packet)
        and manifest["source_fingerprints"] == packet["source_fingerprints"],
        "PDF handoff manifest does not bind the blinded packet",
    )
    expected = _manifest(packet, parts)
    _check(manifest == expected, "PDF handoff manifest member inventory is not reproducible")
    original = _source(parts[PDF_NAMES["original"]], "original", packet)
    revised = _source(parts[PDF_NAMES["revised"]], "revised", packet)
    return manifest, packet, {"original": original, "revised": revised}


def handoff_summary(data: bytes) -> dict[str, Any]:
    manifest, packet, _ = open_handoff(data)
    return {
        "kind": HANDOFF_KIND,
        "handoff_sha256": digest(data),
        "packet_sha256": manifest["packet_sha256"],
        "source_fingerprints": manifest["source_fingerprints"],
        "review_case_count": len(packet["cases"]),
        "private_coordinator_key_included": False,
        "issuer_authority_verified": False,
        "distribution_permission_verified": False,
    }


def read_regular_private(path: Path, *, cap: int) -> bytes:
    """Use descriptor checks and avoid path-symlink races for private material."""
    try:
        meta = path.lstat()
        _check(
            stat.S_ISREG(meta.st_mode) and 0 < meta.st_size <= cap,
            "Private source file must be a nonempty bounded regular file",
        )
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as reader:
            opened = os.fstat(reader.fileno())
            _check(
                stat.S_ISREG(opened.st_mode)
                and (opened.st_dev, opened.st_ino) == (meta.st_dev, meta.st_ino),
                "Private source file was replaced during opening",
            )
            data = reader.read(cap + 1)
    except OSError as exc:
        raise HandoffError("Unable to read private source file") from exc
    _check(0 < len(data) <= cap, "Private source file exceeds its size budget")
    return data


def write_private_archive(path: Path, content: bytes) -> str:
    """No-clobber atomic ZIP creation; fail when hard links are unsupported."""
    _check(
        path.suffix.casefold() == ".zip" and path.parent.is_dir(),
        "Private handoff output must be a ZIP inside an existing directory",
    )
    _check(
        not path.exists() and not path.is_symlink(), "Private handoff destination already exists"
    )
    _check(
        type(content) is bytes and 0 < len(content) <= MAX_ARCHIVE_BYTES,
        "Private handoff archive exceeds size budget",
    )
    # Verify every byte immediately before persisting it, not merely its header.
    open_handoff(content)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b",
            prefix=".noticebridge-handoff-",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), 0o600)
            _check(stream.write(content) == len(content), "Incomplete private handoff write")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    except FileExistsError as exc:
        raise HandoffError("Private handoff destination already exists") from exc
    except OSError as exc:
        raise HandoffError("Unable to create a private handoff archive") from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return digest(content)
