"""Offline command-line tools for explicit private blinded-PDF handoffs.

Create with --confirm-permission only after checking source redistribution
rights. None of these commands uploads PDFs, invokes AI, or verifies an issuer.
A reviewer receives the packet and source PDFs, never the coordinator key.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .review_handoff import (
    MAX_ARCHIVE_BYTES,
    MAX_PACKET_BYTES,
    MAX_PDF_BYTES,
    HandoffError,
    create_handoff,
    handoff_summary,
    open_handoff,
    read_regular_private,
    write_private_archive,
)
from .review_wire import ReviewWireError, strict_json


class HandoffCliError(ValueError):
    """Quote-free safe operator error."""


def _load_packet(path: Path) -> dict:
    try:
        value = strict_json(
            read_regular_private(path, cap=MAX_PACKET_BYTES), limit=MAX_PACKET_BYTES
        )
    except ReviewWireError as exc:
        raise HandoffCliError("Blinded packet must contain bounded strict JSON") from exc
    if type(value) is not dict:
        raise HandoffCliError("Blinded review packet must be a JSON object")
    return value


def pack(
    packet_path: Path,
    original_path: Path,
    revised_path: Path,
    destination: Path,
    *,
    confirm_permission: bool,
) -> dict:
    """Package the supplied PDF bytes only after explicit export confirmation."""
    if confirm_permission is not True:
        raise HandoffCliError("Confirm permission to distribute both private PDF sources")
    packet = _load_packet(packet_path)
    original = read_regular_private(original_path, cap=MAX_PDF_BYTES)
    revised = read_regular_private(revised_path, cap=MAX_PDF_BYTES)
    data = create_handoff(packet, original, revised)
    write_private_archive(destination, data)
    return handoff_summary(data)


def inspect(path: Path) -> dict:
    """Output only source hashes and counts. Never echo source quotations."""
    return handoff_summary(read_regular_private(path, cap=MAX_ARCHIVE_BYTES))


def unpack(path: Path, destination: Path) -> dict:
    """Extract only four fixed safe filenames into a newly created private dir.

    The archive is fully inspected before creating any directory. The output
    directory must not already exist (including dangling symlinks); no
    archive-supplied path is trusted, and partial extraction is cleaned up.
    """
    data = read_regular_private(path, cap=MAX_ARCHIVE_BYTES)
    _, packet, pdfs = open_handoff(data)
    if not destination.parent.is_dir() or destination.exists() or destination.is_symlink():
        raise HandoffCliError("Extract destination must be a new local directory")
    from .review_wire import canonical_bytes

    entries = {
        "packet.json": canonical_bytes(packet) + b"\n",
        "original.pdf": pdfs["original"],
        "revised.pdf": pdfs["revised"],
    }
    created: list[Path] = []
    try:
        destination.mkdir(mode=0o700, parents=False, exist_ok=False)
        if os.name == "posix":
            os.chmod(destination, 0o700)
        for name, body in entries.items():
            target = destination / name
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(target, flags, 0o600)
            created.append(target)
            with os.fdopen(fd, "wb") as output:
                if os.name == "posix":
                    os.fchmod(output.fileno(), 0o600)
                count = output.write(body)
                if count != len(body):
                    raise HandoffCliError("Private handoff extraction was incomplete")
                output.flush()
                os.fsync(output.fileno())
    except (OSError, HandoffCliError) as exc:
        for target in created:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            destination.rmdir()
        except OSError:
            pass
        raise HandoffCliError("Could not safely unpack private review handoff") from exc
    return handoff_summary(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    packing = sub.add_parser("pack", help="Create a blinded, private source handoff")
    packing.add_argument("packet", type=Path)
    packing.add_argument("original", type=Path)
    packing.add_argument("revised", type=Path)
    packing.add_argument("--output", type=Path, required=True)
    packing.add_argument(
        "--confirm-permission",
        action="store_true",
        help="I checked permission to send these exact source PDFs",
    )
    inspection = sub.add_parser("inspect", help="Verify a ZIP and show quote-free summary")
    inspection.add_argument("archive", type=Path)
    extraction = sub.add_parser("unpack", help="Extract a verified ZIP into a new local directory")
    extraction.add_argument("archive", type=Path)
    extraction.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "pack":
            summary = pack(
                args.packet,
                args.original,
                args.revised,
                args.output,
                confirm_permission=args.confirm_permission,
            )
        elif args.command == "inspect":
            summary = inspect(args.archive)
        else:
            summary = unpack(args.archive, args.destination)
    except (HandoffCliError, HandoffError) as exc:
        print(f"Private handoff failed: {str(exc)[:200]}", file=sys.stderr)
        return 1
    print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
