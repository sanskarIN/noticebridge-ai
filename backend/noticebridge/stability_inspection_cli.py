"""Private CLI for blinded independent inspection of reanalysis stability.

Examples:
  python -m noticebridge.stability_inspection_cli prepare \
    --report first.json --report second.json \
    --output-dir ./private-review --prefix stability \
    --confirm-private-quotes

  python -m noticebridge.stability_inspection_cli reconcile \
    --coordinator ./private-review/stability-coordinator.json \
    --packet-a ./private-review/stability-reviewer-a.json \
    --review-a ./private-review/reviewer-a-complete.json \
    --packet-b ./private-review/stability-reviewer-b.json \
    --review-b ./private-review/reviewer-b-complete.json \
    --output ./private-review/reconciled.json

No public uploads, API calls, real human attestation, or issuer verification are
performed. Reviewer files contain PRIVATE verbatim PDF text. Keep the coordinator
mapping separate from blinded reviewers. These outputs never overwrite files.
"""

from __future__ import annotations

import argparse
import json
import re
import stat
import sys
from pathlib import Path

from .comparison_drift_cli import DriftCliError, _report_input
from .review_wire import ReviewWireError, private_read, private_write, private_write_bundle
from .stability_inspection import (
    StabilityInspectionError,
    make_inspection_packets,
    reconcile_inspections,
)

PREFIX = re.compile(r"^[a-z][a-z0-9_-]{0,39}$", re.ASCII)
MAX_PACKET_BYTES = 32 * 1024 * 1024


class InspectionCliError(ValueError):
    """Sanitized command failure without quoted PDF text or local paths."""


def create_packets(
    paths: list[Path],
    directory: Path,
    *,
    prefix: str = "inspection",
    limit: int = 80,
    controls: int = 0,
    permit_private_quotes: bool = False,
) -> dict:
    if not permit_private_quotes:
        raise InspectionCliError("Explicit permission for private source quotations is required")
    if type(prefix) is not str or PREFIX.fullmatch(prefix) is None:
        raise InspectionCliError("Output prefix is not a safe local filename")
    try:
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise InspectionCliError("Output must be an existing real directory")
    except OSError as exc:
        raise InspectionCliError("The private output directory is unavailable") from exc
    if not 2 <= len(paths) <= 16:
        raise InspectionCliError("Provide between two and sixteen ordered comparison reports")
    targets = [
        directory / f"{prefix}-{label}.json"
        for label in ("coordinator", "reviewer-a", "reviewer-b")
    ]
    if any(target.exists() or target.is_symlink() for target in targets):
        raise InspectionCliError("An inspection output already exists; never overwrite it")
    reports = []
    for number, path in enumerate(paths, start=1):
        try:
            reports.append(_report_input(path, f"Comparison run {number}"))
        except DriftCliError as exc:
            raise InspectionCliError(f"Comparison report {number} is invalid") from exc
    try:
        packets = make_inspection_packets(reports, max_cases=limit, stable_controls=controls)
        private_write_bundle(
            zip(
                targets,
                (packets["coordinator"], packets["reviewer_a"], packets["reviewer_b"]),
                strict=True,
            ),
            limit_each=MAX_PACKET_BYTES,
        )
    except (ReviewWireError, StabilityInspectionError, OSError, TypeError, ValueError) as exc:
        raise InspectionCliError("Could not publish a complete blinded source packet") from exc
    return {
        "case_count": packets["coordinator"]["case_count"],
        "packet_count": 2,
        "analysis_series_sha256": packets["coordinator"]["analysis_series_sha256"],
        "source_quotations_in_reviewer_files": True,
        "human_reviews_completed": False,
        "official_authority_verified": False,
        "release_approved": False,
    }


def reconcile_files(
    coordinator: Path,
    first_packet: Path,
    first_review: Path,
    second_packet: Path,
    second_review: Path,
    output: Path,
) -> dict:
    if output.exists() or output.is_symlink():
        raise InspectionCliError("The private reconciliation already exists")
    try:
        inputs = [
            private_read(path, limit=MAX_PACKET_BYTES)
            for path in (coordinator, first_packet, first_review, second_packet, second_review)
        ]
        result = reconcile_inspections(*inputs)
        private_write(output, result, limit=MAX_PACKET_BYTES)
    except (
        ReviewWireError,
        StabilityInspectionError,
        ValueError,
        TypeError,
        RecursionError,
        KeyError,
        IndexError,
    ) as exc:
        raise InspectionCliError("One private inspection input was invalid or incomplete") from exc
    return {
        "case_count": result["case_count"],
        "agreement": result["counts"]["agreement"],
        "uncertain": result["counts"]["agreed_uncertainty"],
        "disagreement": result["counts"]["reviewer_disagreement"],
        "human_review_required": result["human_review_required"],
        "official_authority_verified": False,
        "release_approved": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="Create two blinded reviewer packets")
    prepare.add_argument("--report", action="append", type=Path, required=True)
    prepare.add_argument("--output-dir", type=Path, required=True)
    prepare.add_argument("--prefix", default="inspection")
    prepare.add_argument("--max-cases", type=int, default=80)
    prepare.add_argument("--stable-controls", type=int, default=0)
    prepare.add_argument(
        "--confirm-private-quotes",
        action="store_true",
        help="Confirm that local exports include verbatim PDF text",
    )
    reconcile = commands.add_parser("reconcile", help="Verify and reconcile completed forms")
    for name in ("coordinator", "packet-a", "review-a", "packet-b", "review-b", "output"):
        reconcile.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            result = create_packets(
                args.report,
                args.output_dir,
                prefix=args.prefix,
                limit=args.max_cases,
                controls=args.stable_controls,
                permit_private_quotes=args.confirm_private_quotes,
            )
        else:
            result = reconcile_files(
                args.coordinator,
                args.packet_a,
                args.review_a,
                args.packet_b,
                args.review_b,
                args.output,
            )
    except InspectionCliError as exc:
        print(f"Inspection failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
