"""Run, replay or compare a deterministic offline BM25 reference baseline."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import ARTIFACTS, BundleError, canonical_json, read_regular
from .chat_collection_bundle_archive import publish_file
from .chat_collection_relocation_review_cli import publish_output
from .chat_collection_retrieval_baseline import MAX_DIAGNOSTIC_BYTES, MODES, Config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "verify", "compare"):
        command = commands.add_parser(name)
        command.add_argument("snapshot", type=Path)
        command.add_argument("labels", type=Path)
        command.add_argument("--match-mode", choices=MODES, default="any")
        command.add_argument("--strict-top-k", type=int, default=4)
        command.add_argument("--context-top-k", type=int, default=6)
        command.add_argument("--k1", type=float, default=1.2)
        command.add_argument("--b", type=float, default=.75)
        if name == "run":
            command.add_argument("destination", type=Path)
        else:
            command.add_argument("evaluation", type=Path)
            command.add_argument("diagnostics", type=Path)
            if name == "compare":
                command.add_argument("alternative", type=Path)
            command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        from .chat_collection_audit import AuditError
        from .chat_collection_retrieval_baseline_adapter import (
            compare_baseline,
            evaluate_baseline,
            verify_baseline,
        )

        config = Config(args.match_mode, args.strict_top_k, args.context_top_k, args.k1, args.b)
        snapshot = read_regular(args.snapshot, ARTIFACTS["snapshot"].maximum)
        labels = read_regular(args.labels, ARTIFACTS["labels"].maximum)
        try:
            if args.command == "run":
                evaluation, report = evaluate_baseline(snapshot, labels, config)
                publish_output(args.destination, "evaluation.json", evaluation, report)
            else:
                evaluation = read_regular(args.evaluation, ARTIFACTS["evaluation"].maximum)
                diagnostics = read_regular(args.diagnostics, MAX_DIAGNOSTIC_BYTES)
                if args.command == "verify":
                    report = verify_baseline(snapshot, labels, evaluation, diagnostics, config)
                else:
                    alternative = read_regular(args.alternative, ARTIFACTS["evaluation"].maximum)
                    report = compare_baseline(snapshot, labels, evaluation, diagnostics,
                        alternative, config)
                publish_file(args.output, canonical_json(report))
        except AuditError as error:
            raise BundleError("Collection artifact rejected.") from error
        print(("Independent lexical baseline complete. No "
            "browser execution or answer-accuracy claim."))
        return 0
    except (BundleError, OSError):
        print("Lexical baseline rejected. Check exact local artifacts and configuration.",
            file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
