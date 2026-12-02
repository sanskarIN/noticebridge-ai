"""Inventory and compare numbered private collection archive histories offline."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import BundleError, canonical_json, digest, read_regular
from .chat_collection_bundle_archive import publish_file
from .chat_collection_bundle_history import (
    MAX_INDEX,
    MAX_VERSIONS,
    compare_history_prefix,
    create_history,
    filename,
    verify_history,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pin = commands.add_parser("pin", help="Pin the exact numbered archive inventory.")
    pin.add_argument("directory", type=Path)
    pin.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("verify", help="Check all pinned archive bytes and transitions.")
    verify.add_argument("directory", type=Path)
    verify.add_argument("index", type=Path)
    verify.add_argument("--expect-history-sha256")
    verify.add_argument("--output", type=Path, required=True)
    prefix = commands.add_parser("prefix", help="Compare two history inventory claims.")
    prefix.add_argument("baseline", type=Path)
    prefix.add_argument("candidate", type=Path)
    prefix.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command != "prefix":
            reserved = {filename(i) for i in range(1, MAX_VERSIONS + 1)}
            if (args.output.parent.resolve() == args.directory.resolve()
                    and args.output.name.casefold() in reserved):
                raise BundleError("Output cannot occupy a version filename.")
        if args.command == "pin":
            raw = create_history(args.directory)
            publish_file(args.output, raw)
            print("History pinned. SHA-256:", digest(raw))
        elif args.command == "verify":
            report = verify_history(
                args.directory, read_regular(args.index, MAX_INDEX),
                expected_history_sha256=args.expect_history_sha256,
            )
            publish_file(args.output, canonical_json(report))
            print("Archive history verified; saved audit observations have not been replayed.")
        else:
            report = compare_history_prefix(
                read_regular(args.baseline, MAX_INDEX), read_regular(args.candidate, MAX_INDEX),
            )
            publish_file(args.output, canonical_json(report))
            if not report["append_only_inventory"]:
                print("History inventory is not append-only. Review the comparison.")
                return 7
            print("History inventory prefix consistent; archive bytes have not been checked.")
    except (BundleError, OSError):
        print("Collection history rejected. Check local artifacts and output path.",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
