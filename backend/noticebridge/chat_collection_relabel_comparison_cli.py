"""Compare independently audited recorded retrieval metrics across explicit relabeling."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import ARTIFACTS, BundleError, canonical_json, read_regular
from .chat_collection_bundle_archive import publish_file
from .chat_collection_relabel import MAX_DECISIONS_BYTES, MAX_LABEL_BYTES, MAX_PLAN_BYTES
from .chat_collection_relabel_comparison import MAX_REPORT_BYTES
from .chat_collection_relocation import Pair


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("compare", "verify"):
        command = commands.add_parser(name)
        for field in ("left", "right", "old_labels", "new_labels", "old_report", "new_report",
                      "relabel_plan", "decisions", "relabel_audit"):
            command.add_argument(field, type=Path)
        if name == "verify":
            command.add_argument("comparison", type=Path)
        command.add_argument("--pair", nargs=2, action="append", default=[],
                             metavar=("OLD_SHA256", "NEW_SHA256"))
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        from .chat_collection_audit import AuditError
        from .chat_collection_relabel_comparison_adapter import (
            comparison_from_artifacts,
            verify_comparison,
        )

        inputs = (
            read_regular(args.left, ARTIFACTS["snapshot"].maximum),
            read_regular(args.right, ARTIFACTS["snapshot"].maximum),
            read_regular(args.old_labels, MAX_LABEL_BYTES),
            read_regular(args.new_labels, MAX_LABEL_BYTES),
            read_regular(args.old_report, ARTIFACTS["evaluation"].maximum),
            read_regular(args.new_report, ARTIFACTS["evaluation"].maximum),
            read_regular(args.relabel_plan, MAX_PLAN_BYTES),
            read_regular(args.decisions, MAX_DECISIONS_BYTES),
            read_regular(args.relabel_audit, MAX_REPORT_BYTES),
            tuple(Pair(old, new) for old, new in args.pair),
        )
        try:
            if args.command == "compare":
                report = comparison_from_artifacts(*inputs)
            else:
                report = verify_comparison(read_regular(args.comparison, MAX_REPORT_BYTES), *inputs)
        except AuditError as error:
            raise BundleError("Collection artifact rejected.") from error
        publish_file(args.output, canonical_json(report))
        print(("Recorded evaluation comparison written. No "
            "controlled improvement or accuracy claim."))
        return 0
    except (BundleError, OSError):
        print(("Evaluation comparison rejected. Check "
            "exact relabel and retrieval artifacts."), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
