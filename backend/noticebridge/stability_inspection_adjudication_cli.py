"""Private offline third-review arbitration for unresolved source observations.

This workflow MUST NOT be used as evidence of publisher authenticity or as
release approval. The adjudicator sees printed source evidence only; the
coordinator retains the earlier human outcomes and case mapping separately.

Prepare:
  python -m noticebridge.stability_inspection_adjudication_cli prepare \
    --coordinator first-coordinator.json --packet-a first-reviewer-a.json \
    --review-a complete-a.json --packet-b first-reviewer-b.json \
    --review-b complete-b.json --output-dir ./private --prefix third \
    --confirm-private-quotes

Resolve:
  python -m noticebridge.stability_inspection_adjudication_cli resolve \
    --index third-index.json --first-round first-reconciled.json \
    --packet third-reviewer.json --completed third-completed.json \
    --output third-result.json
"""

from __future__ import annotations

import argparse
import json
import re
import stat
import sys
from pathlib import Path

from .review_wire import ReviewWireError, private_read, private_write, private_write_bundle
from .stability_inspection import StabilityInspectionError, reconcile_inspections
from .stability_inspection_adjudication import prepare_adjudication, resolve_adjudication

MAX_PRIVATE_BYTES = 32 * 1024 * 1024
PREFIX = re.compile(r"[a-z][a-z0-9_-]{0,39}\Z", re.ASCII)


class AdjudicationCliError(ValueError):
    """Sanitized message without private PDF passages or filesystem paths."""


def _load(*paths: Path) -> list[object]:
    try:
        return [private_read(path, limit=MAX_PRIVATE_BYTES) for path in paths]
    except (ReviewWireError, OSError, ValueError, TypeError, RecursionError) as exc:
        raise AdjudicationCliError("A private source file is invalid or unreadable") from exc


def _directory(path: Path) -> None:
    try:
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise AdjudicationCliError("Output directory must be a real existing directory")
    except OSError as exc:
        raise AdjudicationCliError("Private output directory is not accessible") from exc


def prepare_files(
    coordinator: Path,
    packet_a: Path,
    review_a: Path,
    packet_b: Path,
    review_b: Path,
    directory: Path,
    *,
    prefix: str = "adjudication",
    permission_to_export: bool = False,
) -> dict:
    """Create a coordinator-only index and a separate blinded review packet."""
    if permission_to_export is not True:
        raise AdjudicationCliError("Explicit permission to export quoted source text is required")
    if type(prefix) is not str or PREFIX.fullmatch(prefix) is None:
        raise AdjudicationCliError("Unsafe private output prefix")
    _directory(directory)
    targets = (
        directory / f"{prefix}-index.json",
        directory / f"{prefix}-reviewer.json",
        directory / f"{prefix}-first-round.json",
    )
    if any(target.exists() or target.is_symlink() for target in targets):
        raise AdjudicationCliError("Third-review output already exists; never overwrite records")
    inputs = _load(coordinator, packet_a, review_a, packet_b, review_b)
    try:
        first = reconcile_inspections(*inputs)
        queue = prepare_adjudication(*inputs)
        # Save the exact first-round bytes used for the index, not a later
        # in-place revision of the human-review source files.
        private_write_bundle(
            zip(
                targets,
                (
                    queue["coordinator"],
                    queue["adjudicator"],
                    first,
                ),
                strict=True,
            ),
            limit_each=MAX_PRIVATE_BYTES,
        )
    except (
        ReviewWireError,
        StabilityInspectionError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
    ) as exc:
        raise AdjudicationCliError("Could not prepare an independent third review") from exc
    return {
        "unresolved_case_count": queue["coordinator"]["case_count"],
        "blinded_reviewer_packet_created": True,
        "coordinator_mapping_is_private": True,
        "human_adjudication_completed": False,
        "source_quotations_in_reviewer_packet": True,
        "official_authority_verified": False,
        "release_approved": False,
    }


def resolve_files(
    index: Path, first_round: Path, packet: Path, completed: Path, output: Path
) -> dict:
    """Persist a bounded, non-overwriting reconciliation without source quotes."""
    if output.exists() or output.is_symlink():
        raise AdjudicationCliError("Adjudication output already exists; never overwrite records")
    inputs = _load(index, first_round, packet, completed)
    try:
        result = resolve_adjudication(*inputs)
        private_write(output, result, limit=MAX_PRIVATE_BYTES)
    except (
        ReviewWireError,
        StabilityInspectionError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        IndexError,
    ) as exc:
        raise AdjudicationCliError("Third-review inputs are invalid or incomplete") from exc
    return {
        "case_count": result["case_count"],
        "source_match_count": result["counts"]["adjudicated_source_match"],
        "source_issue_count": result["counts"]["adjudicated_source_issue"],
        "unresolved_count": result["counts"]["adjudicator_uncertain"],
        "human_review_required": result["human_review_required"],
        "official_authority_verified": False,
        "release_approved": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="Create a blinded source-only third round")
    for name in ("coordinator", "packet-a", "review-a", "packet-b", "review-b"):
        prepare.add_argument(f"--{name}", required=True, type=Path)
    prepare.add_argument("--output-dir", required=True, type=Path)
    prepare.add_argument("--prefix", default="adjudication")
    prepare.add_argument("--confirm-private-quotes", action="store_true")
    resolve = commands.add_parser("resolve", help="Reconcile a completed third review")
    for name in ("index", "first-round", "packet", "completed", "output"):
        resolve.add_argument(f"--{name}", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            result = prepare_files(
                args.coordinator,
                args.packet_a,
                args.review_a,
                args.packet_b,
                args.review_b,
                args.output_dir,
                prefix=args.prefix,
                permission_to_export=args.confirm_private_quotes,
            )
        else:
            result = resolve_files(
                args.index, args.first_round, args.packet, args.completed, args.output
            )
    except AdjudicationCliError as exc:
        print(f"Adjudication failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
