"""Replay selected collection history audits or append into a new directory."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import BundleError, read_regular
from .chat_collection_bundle_archive import MAX_ARCHIVE, publish_file
from .chat_collection_bundle_history import MAX_INDEX, MAX_VERSIONS, filename
from .chat_collection_bundle_history_ops import (
    Selection,
    encode_result,
    exit_status,
    extend_history,
    replay_history,
)


def version_number(value: str) -> int:
    if not value.isascii() or not value.isdecimal() or len(value) > 2:
        raise argparse.ArgumentTypeError("Select a version number from 1 to 16.")
    number = int(value)
    if not 1 <= number <= MAX_VERSIONS:
        raise argparse.ArgumentTypeError("Select a version number from 1 to 16.")
    return number


def selections(replay: list[int], verify: list[int], pdfs:
    list[list[str]]) -> tuple[Selection, ...]:
    modes = {}
    for mode, versions in ((True, replay), (False, verify)):
        for version in versions:
            if version in modes:
                raise BundleError("Version selected more than once.")
            modes[version] = mode
    grouped = {}
    for version, path in pdfs:
        try:
            number = version_number(version)
        except argparse.ArgumentTypeError as error:
            raise BundleError("Invalid PDF version selection.") from error
        if number not in modes:
            raise BundleError("PDF assigned to unselected version.")
        grouped.setdefault(number, []).append(Path(path))
    return tuple(Selection(number, mode, tuple(grouped[number]) if number in grouped else None)
                 for number, mode in sorted(modes.items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("audit", help="Run fresh audits of selected pinned versions.")
    audit.add_argument("directory", type=Path)
    audit.add_argument("index", type=Path)
    audit.add_argument("--replay", type=version_number, action="append", default=[])
    audit.add_argument("--verify", type=version_number, action="append", default=[])
    audit.add_argument("--pdf", action="append", nargs=2, default=[], metavar=("VERSION", "PATH"))
    audit.add_argument("--output", type=Path, required=True)
    audit.add_argument("--expect-history-sha256")
    append = commands.add_parser("append", help="Create a separate extended history directory.")
    append.add_argument("directory", type=Path)
    append.add_argument("index", type=Path)
    append.add_argument("candidate", type=Path)
    append.add_argument("destination", type=Path)
    append.add_argument("--expect-history-sha256")
    append.add_argument("--expect-candidate-sha256")
    args = parser.parse_args(argv)
    try:
        index = read_regular(args.index, MAX_INDEX)
        if args.command == "append":
            report = extend_history(
                args.directory, index, read_regular(args.candidate, MAX_ARCHIVE), args.destination,
                expected_history_sha256=args.expect_history_sha256,
                expected_candidate_sha256=args.expect_candidate_sha256,
            )
            print("New history created. SHA-256:", report["new_history_sha256"])
            return 0
        reserved = {filename(number) for number in range(1, MAX_VERSIONS + 1)}
        if (args.output.parent.resolve() == args.directory.resolve()
                and args.output.name.casefold() in reserved):
            raise BundleError("Output cannot occupy a version filename.")
        chosen = selections(args.replay, args.verify, args.pdf)
        from .chat_collection_audit import AuditError
        from .chat_collection_bundle_inspect import inspect_collection

        try:
            report = replay_history(args.directory, index, chosen, inspect_collection,
                                    expected_history_sha256=args.expect_history_sha256)
        except AuditError as error:
            raise BundleError("Collection audit rejected.") from error
        publish_file(args.output, encode_result(report))
        print("Fresh history audit written; no chronology, authority or accuracy verified.")
        return exit_status(report)
    except (BundleError, OSError):
        print("History operation rejected. Check local artifacts and selections.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
