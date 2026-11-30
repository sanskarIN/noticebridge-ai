"""Build a non-authoritative human correction work queue from third-review files.

No private notes or quotations are logged. The result has SHA fingerprints,
source page numbers, and manual inspection flags. It never authenticates a
publisher or overwrites any prior work.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .adjudication_followup import (
    FollowupError,
    build_followup,
    safe_followup_summary,
    verify_saved_followup,
)
from .review_wire import ReviewWireError, private_read, private_write

MAX_INPUT_BYTES = 32 * 1024 * 1024


class FollowupCliError(ValueError):
    """Sanitized CLI failure with no user-controlled PDF quotation text."""


def prepare_files(
    index: Path, first_round: Path, blank: Path, completed: Path, result: Path, output: Path
) -> dict:
    if output.exists() or output.is_symlink():
        raise FollowupCliError("The private follow-up already exists; select a new path")
    try:
        inputs = [
            private_read(path, limit=MAX_INPUT_BYTES)
            for path in (index, first_round, blank, completed, result)
        ]
        queue = build_followup(*inputs)
        private_write(output, queue, limit=MAX_INPUT_BYTES)
        return safe_followup_summary(queue)
    except (
        FollowupError,
        ReviewWireError,
        OSError,
        ValueError,
        TypeError,
        RecursionError,
        KeyError,
    ) as exc:
        raise FollowupCliError("Private source adjudication could not be validated") from exc


def verify_files(
    index: Path, first_round: Path, blank: Path, completed: Path, result: Path, saved_followup: Path
) -> dict:
    """Verify the exact saved output without creating or changing any files."""
    try:
        values = [
            private_read(path, limit=MAX_INPUT_BYTES)
            for path in (index, first_round, blank, completed, result, saved_followup)
        ]
        return verify_saved_followup(*values)
    except (
        FollowupError,
        ReviewWireError,
        OSError,
        ValueError,
        TypeError,
        RecursionError,
        KeyError,
    ) as exc:
        raise FollowupCliError("The saved follow-up failed independent source replay") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("index", "first-round", "blank", "completed", "result"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--output", type=Path, help="New private work queue (no overwrite)")
    target.add_argument(
        "--verify-existing", type=Path, help="Recheck a saved queue without writing"
    )
    args = parser.parse_args(argv)
    try:
        if args.verify_existing is not None:
            summary = verify_files(
                args.index,
                args.first_round,
                args.blank,
                args.completed,
                args.result,
                args.verify_existing,
            )
        else:
            summary = prepare_files(
                args.index, args.first_round, args.blank, args.completed, args.result, args.output
            )
    except FollowupCliError as exc:
        print(f"Follow-up failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
