"""Select a declared lexical profile on development labels and evaluate it on held-out sources."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import ARTIFACTS, BundleError, canonical_json, read_regular
from .chat_collection_bundle_archive import publish_file
from .chat_collection_relocation_review_cli import publish_output
from .chat_collection_retrieval_experiment import MAX_REPORT_BYTES, PROFILE_CONFIGS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "verify"):
        command = commands.add_parser(name)
        for field in ("development_snapshot", "development_labels", "heldout_snapshot",
            "heldout_labels"):
            command.add_argument(field, type=Path)
        command.add_argument("--profile", choices=PROFILE_CONFIGS, action="append", required=True)
        if name == "run":
            command.add_argument("destination", type=Path)
        else:
            command.add_argument("evaluation", type=Path)
            command.add_argument("report", type=Path)
            command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        from .chat_collection_audit import AuditError
        from .chat_collection_retrieval_experiment_adapter import (
            evaluate_experiment,
            verify_experiment,
        )

        inputs = (
            read_regular(args.development_snapshot, ARTIFACTS["snapshot"].maximum),
            read_regular(args.development_labels, ARTIFACTS["labels"].maximum),
            read_regular(args.heldout_snapshot, ARTIFACTS["snapshot"].maximum),
            read_regular(args.heldout_labels, ARTIFACTS["labels"].maximum),
            tuple(args.profile),
        )
        try:
            if args.command == "run":
                evaluation, report = evaluate_experiment(*inputs)
                publish_output(args.destination, "evaluation.json", evaluation, report)
            else:
                result = verify_experiment(*inputs,
                                           read_regular(args.evaluation,
                                               ARTIFACTS["evaluation"].maximum),
                                           read_regular(args.report, MAX_REPORT_BYTES))
                publish_file(args.output, canonical_json(result))
        except AuditError as error:
            raise BundleError("Collection artifact rejected.") from error
        print(("Profile experiment complete. Held-out source "
            "independence and accuracy are not established."))
        return 0
    except (BundleError, OSError):
        print(("Profile experiment rejected. Check "
            "disjoint sources, labels and declared profiles."), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
