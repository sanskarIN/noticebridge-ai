"""Prepare, apply, or verify fresh collection retrieval labels locally."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import ARTIFACTS, BundleError, canonical_json, read_regular
from .chat_collection_bundle_archive import publish_file
from .chat_collection_relabel import MAX_DECISIONS_BYTES, MAX_LABEL_BYTES, MAX_PLAN_BYTES
from .chat_collection_relocation import Pair
from .chat_collection_relocation_review_cli import publish_output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "template", "apply", "verify"):
        command = commands.add_parser(name)
        command.add_argument("left", type=Path)
        command.add_argument("right", type=Path)
        command.add_argument("labels", type=Path)
        command.add_argument("--pair", nargs=2, action="append", default=[],
                             metavar=("OLD_SHA256", "NEW_SHA256"))
        if name != "plan":
            command.add_argument("plan", type=Path)
        if name in ("apply", "verify"):
            command.add_argument("decisions", type=Path)
        if name == "apply":
            command.add_argument("destination", type=Path)
        elif name == "verify":
            command.add_argument("audit", type=Path)
            command.add_argument("--new-labels", type=Path)
            command.add_argument("--output", type=Path, required=True)
        else:
            command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        from .chat_collection_audit import AuditError
        from .chat_collection_relabel_adapter import (
            apply_decisions,
            decision_template,
            plan_from_artifacts,
            verify_relabel_output,
        )

        left = read_regular(args.left, ARTIFACTS["snapshot"].maximum)
        right = read_regular(args.right, ARTIFACTS["snapshot"].maximum)
        labels = read_regular(args.labels, MAX_LABEL_BYTES)
        pairs = tuple(Pair(old, new) for old, new in args.pair)
        try:
            if args.command == "plan":
                report = plan_from_artifacts(left, right, labels, pairs)
                publish_file(args.output, canonical_json(report))
            else:
                plan = read_regular(args.plan, MAX_PLAN_BYTES)
                if args.command == "template":
                    publish_file(args.output, decision_template(plan, left, right, labels, pairs))
                else:
                    decisions = read_regular(args.decisions, MAX_DECISIONS_BYTES)
                    if args.command == "apply":
                        output, report = apply_decisions(plan, decisions, left, right,
                            labels, pairs)
                        publish_output(args.destination, "labels.json", output, report)
                        if report["undecided"] or report["new_label_file_empty"]:
                            print(("Partial or empty label decisions "
                                "saved; fresh labeling remains incomplete."))
                            return 4
                    else:
                        output = read_regular(args.new_labels,
                            MAX_LABEL_BYTES) if args.new_labels else None
                        audit = read_regular(args.audit, MAX_PLAN_BYTES)
                        report = verify_relabel_output(plan, decisions, left, right, labels, pairs,
                                                       output_raw=output, audit_raw=audit)
                        publish_file(args.output, canonical_json(report))
        except AuditError as error:
            raise BundleError("Collection artifact rejected.") from error
        print("Relabel operation complete. No previous retrieval score or approval was reused.")
        return 0
    except (BundleError, OSError):
        print("Relabel operation rejected. Check exact artifacts and target decisions.",
            file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
