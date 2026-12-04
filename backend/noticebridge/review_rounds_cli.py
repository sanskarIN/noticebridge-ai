"""Offline, explicit-file routing of two independent human reviews per batch.

The CLI never chooses review labels, uploads PDFs, rewrites input files or
performs GitHub actions. It prints only counts and digests, not PDF quotations.

Usage examples::

    python -m noticebridge.review_rounds_cli plan --packet packet.json \
      --reviewer Reviewer_001 --reviewer Reviewer_002 --max-cases 20 \
      --output plan.json
    python -m noticebridge.review_rounds_cli packet --packet packet.json \
      --plan plan.json --round round-0001 --output round-0001.json
    python -m noticebridge.review_rounds_cli assess --packet packet.json \
      --plan plan.json --rounds-dir private_rounds \
      --reviews-dir private_reviews --output progress.json

Reviewers must each complete the same round packet independently. A
reviewer pseudonym is not authenticated identity. Assessment never approves a
release, authenticates a notice issuer or turns agreement into ground truth.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .review_packets import validate_packet, validate_submission
from .review_rounds import (
    ReviewRoundsError,
    assess_round_submissions,
    derived_coordinator_key,
    make_rounds,
    verify_rounds,
)
from .review_wire import (
    ReviewWireError,
    canonical_digest,
    private_read,
    private_write,
)


class ReviewRoundsCliError(ValueError):
    """Safe CLI failure with no private PDF source excerpts."""


def _load(path: Path) -> object:
    try:
        return private_read(path)
    except ReviewWireError as exc:
        raise ReviewRoundsCliError("A private JSON input could not be read or parsed") from exc


def _source(path: Path) -> dict:
    try:
        return validate_packet(_load(path))
    except ReviewWireError as exc:
        raise ReviewRoundsCliError("The input is not a blinded review packet") from exc


def _write(path: Path, payload: object) -> None:
    try:
        private_write(path, payload)
    except ReviewWireError as exc:
        raise ReviewRoundsCliError(
            "Cannot create private output without overwriting a file"
        ) from exc


def _plan(path: Path, packet: dict) -> tuple[dict, list[dict]]:
    raw = _load(path)
    if type(raw) is not dict:
        raise ReviewRoundsCliError("The review-round plan is invalid")
    rounds = make_rounds(
        packet,
        raw.get("reviewer_pseudonyms", []),
        max_cases=raw.get("max_cases_per_round"),
        seed=raw.get("seed"),
    )[1]
    verify_rounds(raw, packet, rounds)
    return raw, rounds


def _args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--packet", type=Path, required=True, help="Locally retained complete blinded packet"
    )
    cmds = parser.add_subparsers(dest="command", required=True)
    plan = cmds.add_parser("plan", parents=[common], help="Make a private assignment plan")
    plan.add_argument(
        "--reviewer",
        action="append",
        required=True,
        help="Distinct reviewer pseudonym, repeat for each reviewer",
    )
    plan.add_argument("--max-cases", type=int, default=20)
    plan.add_argument("--seed", default="review-round-1")
    plan.add_argument("--output", required=True, type=Path)
    for name in ("packet", "key", "verify", "assess"):
        sub = cmds.add_parser(name, parents=[common], help=f"Offline {name} command")
        sub.add_argument("--plan", type=Path, required=True)
        if name in ("packet", "key"):
            sub.add_argument(
                "--round", required=True, help="Exact round identifier printed in the private plan"
            )
            sub.add_argument("--output", required=True, type=Path)
        if name == "key":
            sub.add_argument(
                "--coordinator",
                required=True,
                type=Path,
                help="Private original coordinator key; never give to reviewers",
            )
        if name in ("verify", "assess"):
            sub.add_argument(
                "--rounds-dir",
                type=Path,
                required=True,
                help="Private directory containing round-0001.json files",
            )
        if name == "assess":
            sub.add_argument(
                "--reviews-dir",
                type=Path,
                required=True,
                help="Private directory with round-0001-first/second.json files",
            )
            sub.add_argument("--output", required=True, type=Path)
    return parser.parse_args(argv)


def _public_summary(plan: dict) -> dict[str, Any]:
    return {
        "round_count": len(plan["rounds"]),
        "source_pair_sha256": plan["source_fingerprints"],
        "plan_sha256": canonical_digest(plan),
        "case_count": plan["original_case_count"],
        "reviews_required_per_case": plan["reviews_required_per_case"],
        "source_authority_verified": False,
        "reviewer_identity_authenticated": False,
        "release_approved": False,
    }


def _round_index(plan: dict, name: str) -> int:
    matches = [i for i, row in enumerate(plan["rounds"]) if row["round_id"] == name]
    if len(matches) != 1:
        raise ReviewRoundsCliError("The requested round does not exist in this plan")
    return matches[0]


def _load_rounds(directory: Path, plan: dict, source: dict) -> list[dict]:
    if not directory.is_dir() or directory.is_symlink():
        raise ReviewRoundsCliError("The private review-round directory is not available")
    entries = [_source(directory / (row["round_id"] + ".json")) for row in plan["rounds"]]
    verify_rounds(plan, source, entries)
    return entries


def command(argv: list[str] | None = None) -> dict[str, Any]:
    args = _args(argv)
    packet = _source(args.packet)
    if args.command == "plan":
        plan, _ = make_rounds(packet, args.reviewer, max_cases=args.max_cases, seed=args.seed)
        _write(args.output, plan)
        return _public_summary(plan)
    plan, generated = _plan(args.plan, packet)
    summary = _public_summary(plan)
    if args.command == "packet":
        index = _round_index(plan, args.round)
        derived = generated[index]
        _write(args.output, derived)
        return {
            **summary,
            "round_id": args.round,
            "derived_packet_sha256": canonical_digest(derived),
            "round_case_count": len(derived["cases"]),
        }
    if args.command == "key":
        index = _round_index(plan, args.round)
        root_key = _load(args.coordinator)
        derived = derived_coordinator_key(root_key, packet, generated[index])
        _write(args.output, derived)
        return {
            **summary,
            "round_id": args.round,
            "coordinator_key_sha256": canonical_digest(derived),
            "key_is_private": True,
        }
    rounds = _load_rounds(args.rounds_dir, plan, packet)
    if args.command == "verify":
        return {**summary, "blinded_round_packets_verified": len(rounds)}
    if not args.reviews_dir.is_dir() or args.reviews_dir.is_symlink():
        raise ReviewRoundsCliError("The private review-submission directory is unavailable")
    pairs: list[tuple[dict, dict] | None] = []
    for row, batch in zip(plan["rounds"], rounds, strict=True):
        first_path = args.reviews_dir / (row["round_id"] + "-first.json")
        second_path = args.reviews_dir / (row["round_id"] + "-second.json")
        if not first_path.exists() and not second_path.exists():
            pairs.append(None)
            continue
        if not first_path.exists() or not second_path.exists():
            # Do not count a single human review as a verified two-review round.
            pairs.append(None)
            continue
        try:
            a = validate_submission(_load(first_path), batch)
            b = validate_submission(_load(second_path), batch)
        except ReviewWireError as exc:
            raise ReviewRoundsCliError("One private review submission was invalid") from exc
        pairs.append((a, b))
    result = assess_round_submissions(plan, packet, rounds, pairs)
    _write(args.output, result)
    return {
        **summary,
        "completed_round_count": result["completed_round_count"],
        "unreviewed_round_count": result["unreviewed_round_count"],
        "completed_case_count": result["completed_case_count"],
        "all_rounds_completed": result["all_assigned_cases_have_two_review_submissions"],
        "assessment_sha256": canonical_digest(result),
    }


def main(argv: list[str] | None = None) -> int:
    try:
        result = command(argv)
    except (ReviewRoundsCliError, ReviewRoundsError, ReviewWireError) as exc:
        print(f"Independent review routing failed: {str(exc)[:200]}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
