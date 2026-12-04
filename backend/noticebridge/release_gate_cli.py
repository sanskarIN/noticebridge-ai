"""Offline, predeclared release-quality evidence gates without publication approval.

Use this command to inspect an immutable locally recorded candidate. It does
not query GitHub, authenticate human reviewers, download issuer PDFs, push
commits, publish releases or submit to competitions.

Example:
  python -m noticebridge.release_gate_cli plan --corpus frozen.json \\
      --candidate build-2026-11-30 --output acceptance.json
  python -m noticebridge.release_gate_cli candidate --corpus frozen.json \\
      --plan acceptance.json --output candidate.json
  python -m noticebridge.release_gate_cli assess --corpus frozen.json \\
      --plan acceptance.json --candidate candidate.json \\
      --review adjudicated-batch.json --output assessment.json

Operator input must describe CI and manual checks already independently
performed. A generated plan cannot establish that thresholds were truly set
before examining held-out results; the operator must preserve their history.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .corpus_store import CorpusStoreError, read_registry
from .release_gate import (
    ReleaseGateError,
    assess,
    blank_candidate,
    load_plan,
    make_plan,
    plan_digest,
    validate_candidate,
)
from .review_wire import ReviewWireError, private_read, private_write


class ReleaseGateCliError(ValueError):
    """Safe command failure; no PDF text is included."""


def plan_file(corpus: Path, output: Path, *, candidate: str, note: str = "") -> dict:
    registry = read_registry(corpus)
    plan = make_plan(registry, candidate_reference=candidate, note=note)
    private_write(output, plan.to_dict())
    return {
        "command": "plan",
        "plan_sha256": plan_digest(plan),
        "corpus_sha256": plan.corpus_sha256,
        "thresholds_predeclared_by_operator": True,
        "release_approved": False,
    }


def candidate_file(corpus: Path, plan_path: Path, output: Path) -> dict:
    registry = read_registry(corpus)
    plan = load_plan(private_read(plan_path))
    value = blank_candidate(plan=plan, registry=registry)
    private_write(output, value)
    return {
        "command": "candidate",
        "plan_sha256": plan_digest(plan),
        "unverified_checks": 4,
        "human_review_provenance_verified": False,
        "release_approved": False,
    }


def check_plan(corpus: Path, plan_path: Path) -> dict:
    registry = read_registry(corpus)
    plan = load_plan(private_read(plan_path))
    if registry.state != "frozen":
        raise ReleaseGateCliError("Candidate plan requires a frozen local corpus")
    from .corpus_registry import corpus_digest

    if plan.corpus_sha256 != corpus_digest(registry):
        raise ReleaseGateCliError("Plan source corpus fingerprint is inconsistent")
    return {
        "command": "check-plan",
        "plan_sha256": plan_digest(plan),
        "source_count": len(registry.sources),
        "predeclared": plan.operator_predeclared,
        "release_approved": False,
    }


def check_candidate(corpus: Path, plan_path: Path, candidate_path: Path) -> dict:
    registry = read_registry(corpus)
    plan = load_plan(private_read(plan_path))
    from .corpus_registry import corpus_digest

    if plan.corpus_sha256 != corpus_digest(registry) or registry.state != "frozen":
        raise ReleaseGateCliError("Candidate evidence references a different corpus snapshot")
    value = validate_candidate(private_read(candidate_path), plan=plan)
    return {
        "command": "check-candidate",
        "plan_sha256": plan_digest(plan),
        "reported_ci_passes": sum(status == "passed" for status in value["ci_jobs"].values()),
        "ci_statuses_independently_verified": False,
        "release_approved": False,
    }


def assess_files(
    corpus: Path, plan_path: Path, candidate_path: Path, review_paths: list[Path], output: Path
) -> dict:
    registry = read_registry(corpus)
    plan = load_plan(private_read(plan_path))
    candidate = private_read(candidate_path)
    if len(review_paths) > 500 or len(set(review_paths)) != len(review_paths):
        raise ReleaseGateCliError("Too many or duplicate human-review files")
    reconciliations = [private_read(path) for path in review_paths]
    result = assess(plan, registry, candidate, reconciliations)
    private_write(output, result)
    return {
        "command": "assess",
        "plan_sha256": result["plan_sha256"],
        "engineering_gates_passed": result["passed_engineering_gates"],
        "failed_gates": result["failed_gates"],
        "human_review_cases": result["human_review_cases"],
        "evaluated_review_batches": result["evaluated_review_batches"],
        "release_approved": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    command = commands.add_parser("plan", help="Freeze acceptance thresholds before scoring")
    command.add_argument("--corpus", type=Path, required=True)
    command.add_argument("--candidate", required=True)
    command.add_argument("--note", default="")
    command.add_argument("--output", type=Path, required=True)
    command = commands.add_parser(
        "candidate", help="Create empty manual CI and evaluation evidence form"
    )
    command.add_argument("--corpus", type=Path, required=True)
    command.add_argument("--plan", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    command = commands.add_parser(
        "check-plan", help="Validate pinned corpus and acceptance thresholds"
    )
    command.add_argument("--corpus", type=Path, required=True)
    command.add_argument("--plan", type=Path, required=True)
    command = commands.add_parser(
        "check-candidate", help="Validate operator-supplied candidate evidence"
    )
    command.add_argument("--corpus", type=Path, required=True)
    command.add_argument("--plan", type=Path, required=True)
    command.add_argument("--candidate", type=Path, required=True)
    command = commands.add_parser(
        "assess", help="Compare frozen evidence against predeclared gates"
    )
    command.add_argument("--corpus", type=Path, required=True)
    command.add_argument("--plan", type=Path, required=True)
    command.add_argument("--candidate", type=Path, required=True)
    command.add_argument("--review", type=Path, action="append", default=[])
    command.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "plan":
            output = plan_file(args.corpus, args.output, candidate=args.candidate, note=args.note)
        elif args.action == "candidate":
            output = candidate_file(args.corpus, args.plan, args.output)
        elif args.action == "check-plan":
            output = check_plan(args.corpus, args.plan)
        elif args.action == "check-candidate":
            output = check_candidate(args.corpus, args.plan, args.candidate)
        else:
            output = assess_files(args.corpus, args.plan, args.candidate, args.review, args.output)
    except (CorpusStoreError, ReleaseGateError, ReleaseGateCliError, ReviewWireError) as exc:
        print(f"Release gate failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(output, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
