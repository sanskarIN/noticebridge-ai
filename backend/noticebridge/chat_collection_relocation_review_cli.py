"""Publish fresh-review queues or reconciled selections to a new local directory."""

import argparse
import sys
from pathlib import Path

from .chat_collection_bundle import (
    ARTIFACTS,
    BundleError,
    canonical_json,
    read_regular,
    root_directory,
)
from .chat_collection_bundle_archive import publish_file
from .chat_collection_relocation import MAX_PLAN_BYTES, Pair
from .chat_collection_relocation_selection import MAX_SELECTION_BYTES


OUTPUT_NAMES = frozenset({"review.json", "selection.json", "labels.json", "evaluation.json"})


def publish_output(destination: Path, filename: str, raw: bytes | None, report: dict) -> None:
    """Never overwrite an existing directory; clean up our own files on ordinary failure."""
    if filename not in OUTPUT_NAMES or destination.name in {"", ".", ".."}:
        raise BundleError("Invalid output destination or artifact name.")
    root = root_directory(destination.parent)
    target = root / destination.name
    created = False
    written = []
    try:
        target.mkdir(mode=0o700, exist_ok=False)
        created = True
        if raw is not None:
            path = target / filename
            publish_file(path, raw)
            written.append(path)
        path = target / "audit.json"
        publish_file(path, canonical_json(report))
        written.append(path)
    except Exception:
        if created:
            for path in reversed(written):
                path.unlink(missing_ok=True)
            target.rmdir()
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("queue", "reconcile"):
        command = commands.add_parser(name)
        command.add_argument("left", type=Path)
        command.add_argument("right", type=Path)
        command.add_argument("plan", type=Path)
        command.add_argument("selection", type=Path)
        if name == "queue":
            command.add_argument("--existing-review", type=Path)
        else:
            command.add_argument("second_selection", type=Path)
        command.add_argument("destination", type=Path)
        command.add_argument("--pair", nargs=2, action="append", default=[],
                             metavar=("OLD_SHA256", "NEW_SHA256"))
        command.add_argument("--packet", type=Path)
        command.add_argument("--labels", type=Path)
    args = parser.parse_args(argv)
    try:
        from .chat_collection_audit import AuditError
        from .chat_collection_relocation_adapter import (
            queue_from_artifacts,
            reconcile_from_artifacts,
        )

        left = read_regular(args.left, ARTIFACTS["snapshot"].maximum)
        right = read_regular(args.right, ARTIFACTS["snapshot"].maximum)
        plan = read_regular(args.plan, MAX_PLAN_BYTES)
        selection = read_regular(args.selection, MAX_SELECTION_BYTES)
        pairs = tuple(Pair(old, new) for old, new in args.pair)
        packet = read_regular(args.packet, ARTIFACTS["packet"].maximum) if args.packet else None
        labels = read_regular(args.labels, ARTIFACTS["labels"].maximum) if args.labels else None
        try:
            if args.command == "queue":
                existing = read_regular(args.existing_review, 384 *
                    1024) if args.existing_review else None
                raw, report = queue_from_artifacts(plan, selection, left, right, pairs,
                                                   packet=packet, labels=labels, \
                                                       existing_review=existing)
                filename = "review.json"
            else:
                other = read_regular(args.second_selection, MAX_SELECTION_BYTES)
                raw, report = reconcile_from_artifacts(plan, selection, other, left, right,
                                                       pairs, packet=packet, labels=labels)
                filename = "selection.json"
        except AuditError as error:
            raise BundleError("Collection artifact rejected.") from error
        publish_output(args.destination, filename, raw, report)
        print("Decision result saved. Review remains incomplete; no old approval transferred.")
        return 0
    except (BundleError, OSError):
        print("Relocation decision rejected. Check local artifacts and output directory.",
            file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
