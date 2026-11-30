"""Private, local-only held-out evidence evaluation with finite-sample bounds.

No source PDFs, quotations, reviewer names, or API credentials are required.
The dataset is an operator-built record of source-byte hashes and independent
labels. A fingerprint is NOT issuer authentication. A plan records the exact
dataset digest, thresholds, and metadata but cannot prove that the operator
chose the thresholds before looking at held-out labels.

Examples::

    python -m noticebridge.uncertainty_evaluation_cli plan \\
      --dataset evaluation.json --output frozen-plan.json
    python -m noticebridge.uncertainty_evaluation_cli assess \\
      --dataset evaluation.json --plan frozen-plan.json --output scores.json
    python -m noticebridge.uncertainty_evaluation_cli verify \\
      --dataset evaluation.json --plan frozen-plan.json --assessment scores.json
    python -m noticebridge.uncertainty_evaluation_cli summary \\
      --dataset evaluation.json --plan frozen-plan.json --summary-json

All file writes use no-overwrite atomic creation and mode-0600 where supported.
Only quote-free counts and confidence bounds are printed to stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .review_wire import ReviewWireError, private_read, private_write
from .uncertainty_evaluation import (
    UncertaintyEvaluationError,
    default_thresholds,
    evaluate_uncertainty,
    evaluation_summary,
    new_plan,
    thresholds_from_json,
    verify_evaluation,
)

MAX_DATASET_BYTES = 16 * 1024 * 1024
MAX_REPORT_BYTES = 16 * 1024 * 1024


class UncertaintyCliError(ValueError):
    """User-actionable error without source text or private reviewer labels."""


def _load(path: Path, label: str, *, limit: int = MAX_DATASET_BYTES) -> dict:
    try:
        data = private_read(path, limit=limit)
    except (ReviewWireError, OSError, ValueError) as exc:
        raise UncertaintyCliError(f"{label} could not be safely imported") from exc
    if type(data) is not dict:
        raise UncertaintyCliError(f"{label} must be a JSON object")
    return data


def _save(path: Path, value: dict) -> None:
    try:
        private_write(path, value, limit=MAX_REPORT_BYTES)
    except (ReviewWireError, OSError, ValueError) as exc:
        raise UncertaintyCliError("Evidence output could not be saved privately") from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--dataset",
        type=Path,
        required=True,
        help="Frozen, fingerprint-only private evaluation dataset JSON",
    )
    common.add_argument(
        "--summary-json",
        action="store_true",
        help="Print quote-free metrics in machine-readable JSON",
    )

    plan = actions.add_parser(
        "plan", parents=[common], help="Bind explicit thresholds to the frozen dataset"
    )
    plan.add_argument(
        "--thresholds", type=Path, help="Optional private JSON file with all threshold fields"
    )
    plan.add_argument("--note", default="Operator-entered thresholds; timing unverified.")
    plan.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New plan output path; existing files are never replaced",
    )

    planned = argparse.ArgumentParser(add_help=False, parents=[common])
    planned.add_argument(
        "--plan",
        type=Path,
        required=True,
        help="Predeclared evaluation policy bound to this exact dataset",
    )
    assess = actions.add_parser(
        "assess", parents=[planned], help="Compute Wilson intervals, strata and gates"
    )
    assess.add_argument(
        "--output", type=Path, required=True, help="New private assessment file; never overwritten"
    )
    check = actions.add_parser(
        "verify", parents=[planned], help="Replay a saved assessment field-for-field"
    )
    check.add_argument("--assessment", type=Path, required=True)
    actions.add_parser(
        "summary", parents=[planned], help="Show fresh, source-free evaluation metrics"
    )
    return parser


def _run(args: argparse.Namespace) -> dict:
    data = _load(args.dataset, "Uncertainty evaluation dataset")
    try:
        if args.action == "plan":
            thresholds = (
                thresholds_from_json(_load(args.thresholds, "Threshold policy"))
                if args.thresholds is not None
                else default_thresholds()
            )
            plan = new_plan(data, thresholds=thresholds, note=args.note)
            _save(args.output, plan)
            return {
                "kind": "noticebridge-uncertainty-plan-summary",
                "corpus_sha256": plan["corpus_sha256"],
                "dataset_sha256": plan["dataset_sha256"],
                "thresholds": asdict(thresholds),
                "operator_predeclared": True,
                "chronological_predeclaration_independently_proven": False,
                "release_approved": False,
            }

        plan = _load(args.plan, "Uncertainty evaluation plan")
        if args.action == "verify":
            recorded = _load(args.assessment, "Saved uncertainty assessment")
            outcome = verify_evaluation(recorded, data, plan)
        else:
            outcome = evaluate_uncertainty(data, plan)
        if args.action == "assess":
            _save(args.output, outcome)
        return evaluation_summary(outcome)
    except UncertaintyCliError:
        raise
    except (UncertaintyEvaluationError, ReviewWireError, TypeError, ValueError) as exc:
        raise UncertaintyCliError(
            "Frozen statistical evidence, thresholds or assessment are inconsistent"
        ) from exc


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        summary = _run(args)
    except UncertaintyCliError as exc:
        print(f"Uncertainty evaluation failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json or args.action == "summary":
        print(json.dumps(summary, separators=(",", ":"), sort_keys=True))
        return 0
    if args.action == "plan":
        print(
            "Saved private threshold plan; "
            "chronological predeclaration is not independently proven."
        )
        return 0
    precision = summary["confirmed_precision"]
    recall = summary["material_change_recall"]
    print(
        f"Held-out cases: {summary['heldout_cases']} | "
        f"95% precision lower bound: {precision['lower_95']} | "
        f"95% material-change recall lower bound: {recall['lower_95']} | "
        f"failed declared gates: {len(summary['failed_gates'])}"
    )
    print("Source issuer identity and publication approval are NOT verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
