"""Plan or independently recompute literal evidence relocation offline."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import ARTIFACTS, BundleError, canonical_json, read_regular
from .chat_collection_bundle_archive import publish_file
from .chat_collection_relocation import MAX_PLAN_BYTES, Pair


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "verify"):
        command = commands.add_parser(name)
        command.add_argument("left", type=Path)
        command.add_argument("right", type=Path)
        if name == "verify":
            command.add_argument("report", type=Path)
        command.add_argument("--pair", nargs=2, action="append", default=[],
                             metavar=("OLD_SHA256", "NEW_SHA256"))
        command.add_argument("--packet", type=Path)
        command.add_argument("--labels", type=Path)
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        from .chat_collection_audit import AuditError
        from .chat_collection_relocation_adapter import relocation_from_artifacts, verify_relocation

        left = read_regular(args.left, ARTIFACTS["snapshot"].maximum)
        right = read_regular(args.right, ARTIFACTS["snapshot"].maximum)
        pairs = tuple(Pair(old, new) for old, new in args.pair)
        packet = read_regular(args.packet, ARTIFACTS["packet"].maximum) if args.packet else None
        labels = read_regular(args.labels, ARTIFACTS["labels"].maximum) if args.labels else None
        try:
            if args.command == "plan":
                report = relocation_from_artifacts(left, right, pairs, packet=packet, labels=labels)
            else:
                report = verify_relocation(read_regular(args.report, MAX_PLAN_BYTES), left, right,
                                           pairs, packet=packet, labels=labels)
        except AuditError as error:
            raise BundleError("Collection artifact rejected.") from error
        raw = canonical_json(report)
        if len(raw) > MAX_PLAN_BYTES:
            raise BundleError("Relocation exceeds output budget.")
        publish_file(args.output, raw)
        print(("Literal relocation written. Candidates "
            "require fresh review; no approval transferred."))
        return 0
    except (BundleError, OSError):
        print("Relocation rejected. Check local artifacts and explicit source pairs.",
            file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
