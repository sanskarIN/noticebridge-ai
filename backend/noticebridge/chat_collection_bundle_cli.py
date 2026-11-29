"""Pin and independently audit a private native collection artifact bundle."""

import argparse
import sys
from pathlib import Path

from .chat_collection_audit import AuditError
from .chat_collection_bundle import (
    ARTIFACTS,
    MAX_MANIFEST,
    BundleError,
    canonical_json,
    create_manifest,
    digest,
    read_regular,
    verify_bundle,
)
from .chat_collection_bundle_diff import compare_manifests
from .chat_collection_bundle_inspect import inspect_collection
from .chat_collection_bundle_receipt import MAX_RECEIPT, check_receipt, replay_receipt
from .compare_cli import CliError, _destination, _publish_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pin = commands.add_parser("pin", help="Inventory exact local artifact bytes.")
    pin.add_argument("directory", type=Path)
    pin.add_argument("--output", type=Path, required=True)
    check = commands.add_parser("verify", help="Recompute all pinned artifact audits.")
    check.add_argument("directory", type=Path)
    check.add_argument("manifest", type=Path)
    check.add_argument("--expect-manifest-sha256")
    check.add_argument("--pdf", type=Path, action="append")
    check.add_argument("--output", type=Path, required=True)
    difference = commands.add_parser("diff", help="Compare two manifest inventories.")
    difference.add_argument("baseline", type=Path)
    difference.add_argument("candidate", type=Path)
    difference.add_argument("--output", type=Path, required=True)
    receipt = commands.add_parser("check-receipt", help="Check a saved audit's structure only.")
    receipt.add_argument("receipt", type=Path)
    receipt.add_argument("manifest", type=Path)
    receipt.add_argument("--expect-receipt-sha256")
    receipt.add_argument("--output", type=Path, required=True)
    replay = commands.add_parser("replay", help="Repeat the saved audit against pinned bytes.")
    replay.add_argument("directory", type=Path)
    replay.add_argument("receipt", type=Path)
    replay.add_argument("manifest", type=Path)
    replay.add_argument("--expect-receipt-sha256")
    replay.add_argument("--expect-manifest-sha256")
    replay.add_argument("--pdf", type=Path, action="append")
    replay.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        _destination(args.output)
        if args.command == "diff":
            baseline = read_regular(args.baseline, MAX_MANIFEST)
            candidate = read_regular(args.candidate, MAX_MANIFEST)
            result = compare_manifests(baseline, candidate)
            _publish_report(args.output, canonical_json(result))
            print("Manifest difference written. Artifact bytes have not been checked.")
            return 0
        if args.command == "check-receipt":
            result = check_receipt(
                read_regular(args.receipt, MAX_RECEIPT),
                read_regular(args.manifest, MAX_MANIFEST),
                expected_receipt_sha256=args.expect_receipt_sha256,
            )
            _publish_report(args.output, canonical_json(result))
            print("Receipt structure consistent; artifact observations have not been checked.")
            return 0
        reserved = {spec.filename.casefold() for spec in ARTIFACTS.values()}
        if (args.output.parent.resolve() == args.directory.resolve()
                and args.output.name.casefold() in reserved):
            raise BundleError("Output cannot occupy an artifact filename.")
        if args.command == "pin":
            raw = create_manifest(args.directory)
            _publish_report(args.output, raw)
            print("Manifest pinned. SHA-256:", digest(raw))
            return 0
        raw = read_regular(args.manifest, MAX_MANIFEST)
        if args.command == "replay":
            result = replay_receipt(
                args.directory, read_regular(args.receipt, MAX_RECEIPT), raw, inspect_collection,
                expected_receipt_sha256=args.expect_receipt_sha256,
                expected_manifest_sha256=args.expect_manifest_sha256, pdfs=args.pdf,
            )
            _publish_report(args.output, canonical_json(result))
            if not result["observations_match"]:
                print("Fresh audit differs from saved observations. Review the replay report.")
                return 6
            print("Saved observations reproduced. No accuracy or authority claim.")
            return {"pdf_set_mismatch": 3, "incomplete": 4,
                    "consistent_with_review_flags": 5, "structurally_consistent": 0}[
                result["replayed_status"]
            ]
        result = verify_bundle(args.directory, raw, inspect_collection,
                               expected_manifest_sha256=args.expect_manifest_sha256, pdfs=args.pdf)
        _publish_report(args.output, canonical_json(result))
    except (AuditError, BundleError, CliError, OSError):
        print("Collection bundle rejected. Check local artifacts and output path.", file=sys.stderr)
        return 2
    if result["status"] == "pdf_set_mismatch":
        print("Collection audit written; selected PDF bytes do not match.")
        return 3
    if result["status"] == "incomplete":
        print("Collection audit written; some structural checks remain incomplete.")
        return 4
    if result["status"] == "consistent_with_review_flags":
        print("Collection audit written; review flags remain. No accuracy claim.")
        return 5
    print("Structural collection audit written. No accuracy or authority claim.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
