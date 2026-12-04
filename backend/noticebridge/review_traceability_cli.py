"""Private, offline PDF evidence traceability and human-review coverage CLI.

The traceability index can include coordinator-only machine labels. Never send
it to blinded human reviewers. CLI stdout contains aggregate counts and hashes
only, not quotations, reviewer names, model text or freeform human notes.

Inputs are explicitly named local files, never a network source. JSON outputs
are private mode-0600 no-overwrite files; the index is reproducible from
existing source packets and independently attested human review submissions.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .review_packets import validate_coordinator_key, validate_packet
from .review_rounds import make_rounds, verify_rounds
from .review_traceability import (
    TraceabilityError,
    build_traceability,
    traceability_summary,
    verify_traceability,
)
from .review_wire import ReviewWireError, private_read, private_write


class TraceabilityCliError(ValueError):
    """Private source review CLI failure with no untrusted PDF quotations."""


def _read(path: Path) -> object:
    try:
        return private_read(path)
    except ReviewWireError as exc:
        raise TraceabilityCliError(
            "A required private review file is unreadable or invalid"
        ) from exc


def _rounds(directory: Path, plan: dict) -> list[dict]:
    if not directory.is_dir() or directory.is_symlink():
        raise TraceabilityCliError("Review rounds directory is missing or unsafe")
    results = []
    for row in plan["rounds"]:
        candidate = _read(directory / f"{row['round_id']}.json")
        if type(candidate) is not dict:
            raise TraceabilityCliError("A blinded review round packet is invalid")
        results.append(candidate)
    return results


def _submissions(directory: Path, plan: dict) -> list[tuple[dict, dict] | None]:
    if not directory.is_dir() or directory.is_symlink():
        raise TraceabilityCliError("Human review directory is missing or unsafe")
    results: list[tuple[dict, dict] | None] = []
    for row in plan["rounds"]:
        name = row["round_id"]
        paths = [directory / f"{name}-first.json", directory / f"{name}-second.json"]
        present = [path.exists() or path.is_symlink() for path in paths]
        # A partial review pair is never counted as two independent reviews.
        if not all(present):
            results.append(None)
            continue
        a, b = (_read(path) for path in paths)
        if type(a) is not dict or type(b) is not dict:
            raise TraceabilityCliError("A recorded human review pair is invalid")
        results.append((a, b))
    return results


def _adjudications(directory: Path | None, plan: dict) -> dict[str, dict]:
    if directory is None:
        return {}
    if not directory.is_dir() or directory.is_symlink():
        raise TraceabilityCliError("Private adjudication directory is missing or unsafe")
    result = {}
    for row in plan["rounds"]:
        name = row["round_id"]
        file = directory / f"{name}-adjudication.json"
        if file.exists() or file.is_symlink():
            loaded = _read(file)
            if type(loaded) is not dict:
                raise TraceabilityCliError("One adjudication form is invalid")
            result[name] = loaded
    return result


def _source(
    packet_file: Path,
    plan_file: Path,
    rounds_dir: Path,
    reviews_dir: Path,
    coordinator: Path | None,
    adjudications_dir: Path | None,
) -> tuple[dict, dict, list[dict], list[tuple[dict, dict] | None], dict | None, dict[str, dict]]:
    try:
        root = validate_packet(_read(packet_file))
    except ReviewWireError as exc:
        raise TraceabilityCliError("Root blinded packet is invalid") from exc
    plan = _read(plan_file)
    if type(plan) is not dict or type(plan.get("rounds")) is not list:
        raise TraceabilityCliError("Reviewer routing plan is invalid")
    # Recompute routing before using any round_id in a filesystem path.
    # A crafted plan must not smuggle ../../private.json into a file lookup.
    try:
        expected_plan, _ = make_rounds(
            root,
            plan.get("reviewer_pseudonyms"),
            max_cases=plan.get("max_cases_per_round"),
            seed=plan.get("seed"),
        )
        if plan != expected_plan:
            raise TraceabilityCliError("Reviewer round plan does not match source routing")
    except TraceabilityCliError:
        raise
    except ValueError as exc:
        raise TraceabilityCliError("Reviewer round plan cannot be reproduced") from exc
    round_packets = _rounds(rounds_dir, plan)
    try:
        verify_rounds(plan, root, round_packets)
    except (ValueError, ReviewWireError, TypeError, KeyError) as exc:
        raise TraceabilityCliError("Reviewer round routing differs from frozen source") from exc
    pairs = _submissions(reviews_dir, plan)
    key = _read(coordinator) if coordinator is not None else None
    if key is not None:
        try:
            validate_coordinator_key(key, root)
        except ReviewWireError as exc:
            raise TraceabilityCliError("Private coordinator key does not match source") from exc
    adj = _adjudications(adjudications_dir, plan)
    return root, plan, round_packets, pairs, key, adj


def build(
    packet_file: Path,
    plan_file: Path,
    rounds_dir: Path,
    reviews_dir: Path,
    output: Path,
    *,
    coordinator: Path | None = None,
    adjudications_dir: Path | None = None,
) -> dict:
    arguments = _source(
        packet_file, plan_file, rounds_dir, reviews_dir, coordinator, adjudications_dir
    )
    root, plan, rounds, pairs, key, adjudications = arguments
    result = build_traceability(
        root, plan, rounds, pairs, coordinator_key=key, adjudications=adjudications
    )
    try:
        private_write(output, result)
    except ReviewWireError as exc:
        raise TraceabilityCliError(
            "Private traceability output already exists or cannot be written"
        ) from exc
    return traceability_summary(result)


def verify(
    index_path: Path,
    packet_file: Path,
    plan_file: Path,
    rounds_dir: Path,
    reviews_dir: Path,
    *,
    coordinator: Path | None = None,
    adjudications_dir: Path | None = None,
) -> dict:
    arguments = _source(
        packet_file, plan_file, rounds_dir, reviews_dir, coordinator, adjudications_dir
    )
    root, plan, rounds, pairs, key, adjudications = arguments
    index = _read(index_path)
    result = verify_traceability(
        index, root, plan, rounds, pairs, coordinator_key=key, adjudications=adjudications
    )
    return traceability_summary(result)


def _parser(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--packet", type=Path, required=True)
    common.add_argument("--plan", type=Path, required=True)
    common.add_argument("--rounds-dir", type=Path, required=True)
    common.add_argument("--reviews-dir", type=Path, required=True)
    common.add_argument(
        "--coordinator",
        type=Path,
        help="Private coordinator mapping; never distribute to reviewers",
    )
    common.add_argument(
        "--adjudications-dir", type=Path, help="Optional verified third-review forms per round"
    )
    create = cmds.add_parser("build", parents=[common], help="Write private traceability index")
    create.add_argument("--output", type=Path, required=True)
    check = cmds.add_parser("verify", parents=[common], help="Replay traceability from sources")
    check.add_argument("--index", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parser(argv)
    common = dict(
        packet_file=args.packet,
        plan_file=args.plan,
        rounds_dir=args.rounds_dir,
        reviews_dir=args.reviews_dir,
        coordinator=args.coordinator,
        adjudications_dir=args.adjudications_dir,
    )
    try:
        if args.command == "build":
            result = build(**common, output=args.output)
        else:
            result = verify(args.index, **common)
    except (TraceabilityCliError, TraceabilityError) as exc:
        print(f"Traceability failed: {str(exc)[:200]}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
