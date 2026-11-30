"""Offline, blinded, three-person PDF adjudication queue workflow.

The first two reviewers independently finish the original packet. `prepare`
then creates a neutral third-review packet and a separate coordinator-only
mapping. The third reviewer sees only the blind packet and source PDFs.
`finalize` requires a complete independently attested third review, then
exports an adjudication record and reconciliation. No network or AI is used.

Example::

  python -m noticebridge.adjudication_queue_cli prepare \
    --packet packet.json --first a.json --second b.json \
    --adjudicator Adjudicator_003 --queue queue.json \
    --blinded blind.json --coordinator coordinator.json

  python -m noticebridge.adjudication_queue_cli finalize \
    --packet packet.json --first a.json --second b.json \
    --queue queue.json --blinded blind.json --coordinator coordinator.json \
    --third third.json --adjudication adjudication.json \
    --reconciliation resolution.json

Source quotations are private and must never be printed in terminal summaries.
Human pseudonyms, labels and agreement never establish official authority.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .adjudication_queue import (
    AdjudicationQueueError,
    build_adjudication_queue,
    complete_adjudication,
    public_adjudication_progress,
    verify_adjudication_queue,
)
from .review_packets import validate_packet, validate_submission
from .review_wire import (
    ReviewWireError,
    canonical_digest,
    private_read,
    private_write_bundle,
)


class AdjudicationCliError(ValueError):
    """Quoted source evidence never appears in this error type."""


def _read(path: Path) -> object:
    try:
        return private_read(path)
    except ReviewWireError as exc:
        raise AdjudicationCliError(
            "A private adjudication JSON file is invalid or unavailable"
        ) from exc


def _packet(path: Path) -> dict:
    try:
        return validate_packet(_read(path))
    except ReviewWireError as exc:
        raise AdjudicationCliError("Original review packet is invalid") from exc


def _inputs(packet_path: Path, first_path: Path, second_path: Path) -> tuple[dict, dict, dict]:
    packet = _packet(packet_path)
    try:
        first = validate_submission(_read(first_path), packet)
        second = validate_submission(_read(second_path), packet)
    except ReviewWireError as exc:
        raise AdjudicationCliError("Initial reviews must be independently completed") from exc
    return packet, first, second


def _publish(items: list[tuple[Path, object]]) -> None:
    try:
        private_write_bundle(items)
    except ReviewWireError as exc:
        raise AdjudicationCliError("Private export could not be saved without overwrite") from exc


def prepare(
    packet_path: Path,
    first_path: Path,
    second_path: Path,
    *,
    adjudicator: str,
    queue_output: Path,
    blind_output: Path,
    coordinator_output: Path,
) -> dict:
    packet, first, second = _inputs(packet_path, first_path, second_path)
    queue, blind, coordinator = build_adjudication_queue(packet, first, second, adjudicator)
    _publish([(queue_output, queue), (blind_output, blind), (coordinator_output, coordinator)])
    return {
        "operation": "prepare-blind-adjudication",
        "source_fingerprints": packet["source_fingerprints"],
        "queue_sha256": canonical_digest(queue),
        "blind_packet_sha256": canonical_digest(blind),
        "total_cases": len(packet["cases"]),
        "unresolved_cases": len(blind["cases"]),
        "machine_predictions_exposed": False,
        "original_reviewer_votes_exposed": False,
        "human_identity_authenticated": False,
        "source_authority_verified": False,
        "release_approved": False,
    }


def verify(
    packet_path: Path,
    first_path: Path,
    second_path: Path,
    *,
    queue_path: Path,
    blind_path: Path,
    coordinator_path: Path,
    third_path: Path | None = None,
) -> dict:
    packet, first, second = _inputs(packet_path, first_path, second_path)
    queue, blind, coordinator = (_read(queue_path), _read(blind_path), _read(coordinator_path))
    verify_adjudication_queue(queue, blind, coordinator, packet, first, second)
    submission = _read(third_path) if third_path is not None else None
    progress = public_adjudication_progress(queue, blind, submission)
    return {"operation": "verify-blind-adjudication", **progress}


def finalize(
    packet_path: Path,
    first_path: Path,
    second_path: Path,
    *,
    queue_path: Path,
    blind_path: Path,
    coordinator_path: Path,
    third_path: Path,
    adjudication_output: Path,
    reconciliation_output: Path,
) -> dict:
    packet, first, second = _inputs(packet_path, first_path, second_path)
    queue, blind, coordinator = (_read(queue_path), _read(blind_path), _read(coordinator_path))
    third = _read(third_path)
    formal, reconciled = complete_adjudication(
        queue, blind, coordinator, packet, first, second, third
    )
    _publish([(adjudication_output, formal), (reconciliation_output, reconciled)])
    return {
        "operation": "finalize-manual-adjudication",
        "queue_sha256": canonical_digest(queue),
        "adjudication_sha256": canonical_digest(formal),
        "reconciliation_sha256": canonical_digest(reconciled),
        "case_count": reconciled["case_count"],
        "adjudicated_cases": reconciled["adjudicated_cases"],
        "unresolved_cases": reconciled["unresolved_cases"],
        "source_authority_verified": False,
        "human_identity_authenticated": False,
        "release_approved": False,
    }


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--packet", required=True, type=Path)
    common.add_argument("--first", required=True, type=Path)
    common.add_argument("--second", required=True, type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", parents=[common], help="Create blinded third-review packet")
    p.add_argument("--adjudicator", required=True)
    p.add_argument("--queue", type=Path, required=True)
    p.add_argument("--blinded", type=Path, required=True)
    p.add_argument("--coordinator", type=Path, required=True)
    for name in ("verify", "finalize"):
        command = sub.add_parser(
            name, parents=[common], help=f"{name} private third-review workflow"
        )
        for flag in ("queue", "blinded", "coordinator"):
            command.add_argument(f"--{flag}", type=Path, required=True)
        command.add_argument("--third", type=Path, required=name == "finalize")
        if name == "finalize":
            command.add_argument("--adjudication", type=Path, required=True)
            command.add_argument("--reconciliation", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    options = dict(packet_path=args.packet, first_path=args.first, second_path=args.second)
    try:
        if args.command == "prepare":
            result = prepare(
                **options,
                adjudicator=args.adjudicator,
                queue_output=args.queue,
                blind_output=args.blinded,
                coordinator_output=args.coordinator,
            )
        elif args.command == "verify":
            result = verify(
                **options,
                queue_path=args.queue,
                blind_path=args.blinded,
                coordinator_path=args.coordinator,
                third_path=args.third,
            )
        else:
            result = finalize(
                **options,
                queue_path=args.queue,
                blind_path=args.blinded,
                coordinator_path=args.coordinator,
                third_path=args.third,
                adjudication_output=args.adjudication,
                reconciliation_output=args.reconciliation,
            )
    except (AdjudicationCliError, AdjudicationQueueError) as exc:
        print(f"Adjudication failed: {str(exc)[:200]}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
