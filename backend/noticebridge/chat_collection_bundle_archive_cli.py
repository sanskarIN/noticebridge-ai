"""Pack, inspect and unpack private portable collection bundles entirely offline."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import (
    ARTIFACTS,
    MAX_MANIFEST,
    BundleError,
    canonical_json,
    digest,
    read_regular,
)
from .chat_collection_bundle_archive import (
    audit_archive,
    inspect_archive,
    pack_archive,
    publish_file,
    read_archive_file,
    unpack_archive,
)
from .chat_collection_bundle_receipt import MAX_RECEIPT


def expectations(parser: argparse.ArgumentParser, *, archive: bool = True) -> None:
    if archive:
        parser.add_argument("--expect-archive-sha256")
    parser.add_argument("--expect-manifest-sha256")
    parser.add_argument("--expect-receipt-sha256")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("pack", help="Create a canonical private archive.")
    pack.add_argument("directory", type=Path)
    pack.add_argument("manifest", type=Path)
    pack.add_argument("--receipt", type=Path)
    pack.add_argument("--output", type=Path, required=True)
    expectations(pack, archive=False)
    inspect = commands.add_parser("inspect", help="Check pinned bytes without running audits.")
    inspect.add_argument("archive", type=Path)
    inspect.add_argument("--output", type=Path, required=True)
    expectations(inspect)
    unpack = commands.add_parser("unpack", help="Restore into a new private directory.")
    unpack.add_argument("archive", type=Path)
    unpack.add_argument("directory", type=Path)
    expectations(unpack)
    for name in ("verify", "replay"):
        audit = commands.add_parser(name, help="Run fresh independent audits on archive bytes.")
        audit.add_argument("archive", type=Path)
        audit.add_argument("--output", type=Path, required=True)
        audit.add_argument("--pdf", type=Path, action="append")
        expectations(audit)
    args = parser.parse_args(argv)
    try:
        kwargs = {
            "expected_manifest_sha256": args.expect_manifest_sha256,
            "expected_receipt_sha256": args.expect_receipt_sha256,
        }
        if args.command == "pack":
            reserved = {spec.filename.casefold() for spec in ARTIFACTS.values()}
            if (args.output.parent.resolve() == args.directory.resolve()
                    and args.output.name.casefold() in reserved):
                raise BundleError("Output cannot occupy an artifact filename.")
            raw = pack_archive(
                args.directory, read_regular(args.manifest, MAX_MANIFEST),
                receipt=read_regular(args.receipt, MAX_RECEIPT) if args.receipt else None,
                **kwargs,
            )
            publish_file(args.output, raw)
            print("Private archive written. SHA-256:", digest(raw))
        elif args.command == "inspect":
            raw = read_archive_file(args.archive)
            result = inspect_archive(raw, expected_archive_sha256=args.expect_archive_sha256,
                                     **kwargs)
            publish_file(args.output, canonical_json(result))
            print("Archive bytes checked; underlying audits have not been replayed.")
        elif args.command in ("verify", "replay"):
            # Lazy imports keep structural inspection available without backend dependencies.
            from .chat_collection_audit import AuditError
            from .chat_collection_bundle_inspect import inspect_collection

            try:
                result = audit_archive(
                    read_archive_file(args.archive), inspect_collection, pdfs=args.pdf,
                    expected_archive_sha256=args.expect_archive_sha256,
                    replay=args.command == "replay", **kwargs,
                )
            except AuditError as error:
                raise BundleError("Collection audit rejected.") from error
            publish_file(args.output, canonical_json(result))
            audit = result["audit"]
            if args.command == "replay" and not audit["observations_match"]:
                print("Fresh audit differs from saved observations.")
                return 6
            status = audit.get("replayed_status", audit.get("status"))
            print("Fresh audit written. No authority or accuracy claim.")
            return {"structurally_consistent": 0, "pdf_set_mismatch": 3,
                    "incomplete": 4, "consistent_with_review_flags": 5}[status]
        else:
            raw = read_archive_file(args.archive)
            unpack_archive(raw, args.directory, expected_archive_sha256=args.expect_archive_sha256,
                           **kwargs)
            print("Private archive restored. Run bundle verification before relying on it.")
    except (BundleError, OSError):
        print("Collection archive rejected. Check local artifacts and output path.",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
