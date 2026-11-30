"""Private, no-clobber command-line workflow for offline independent PDF review.

Examples::

    python -m noticebridge.review_journal_cli init --packet packet.json \
        --reviewer Reviewer_001 --output journal-01.json
    python -m noticebridge.review_journal_cli decide --packet packet.json \
        --journal journal-01.json --case case-... --relation material_change \
        --change-kind deadline --inspection both_pages_checked \
        --note "Checked original and revised" --output journal-02.json
    python -m noticebridge.review_journal_cli attest --packet packet.json \
        --journal journal-06.json --output journal-07.json

This command never modifies an input file, never silently overwrites any
output, never uploads source PDFs, and never presents machine-generated labels
as independent human review. It prints only counters and digests by default.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

from .review_journal import (
    JournalError,
    append_event,
    complete_submission,
    journal_summary,
    merge_disjoint_journals,
    new_journal,
    parse_journal,
    replay_journal,
)
from .review_packets import validate_packet
from .review_wire import (
    MAX_JSON_BYTES,
    ReviewWireError,
    canonical_digest,
    private_write,
    strict_json,
)

MAX_JOURNAL_BYTES = 32 * 1024 * 1024
MAX_IMPORT_BYTES = 32 * 1024 * 1024


class JournalCliError(ValueError):
    """Safe, non-content-bearing terminal error."""


def _input(path: Path, *, limit: int, label: str) -> bytes:
    """Read explicit regular JSON only, denying symlinks and source devices."""
    if path.suffix.casefold() != ".json":
        raise JournalCliError(f"The {label} must be a JSON file")
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= limit:
            raise JournalCliError(f"The {label} must be a bounded regular file")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as handle:
            opened = os.fstat(handle.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise JournalCliError(f"The {label} source changed while opening")
            content = handle.read(limit + 1)
    except JournalCliError:
        raise
    except (OSError, ValueError) as exc:
        raise JournalCliError(f"Unable to read the {label}") from exc
    if not 0 < len(content) <= limit:
        raise JournalCliError(f"The {label} is empty or exceeds its limit")
    return content


def _packet(path: Path) -> dict:
    try:
        return validate_packet(strict_json(_input(path, limit=MAX_JSON_BYTES, label="packet")))
    except (ReviewWireError, RecursionError) as exc:
        raise JournalCliError("The blinded review packet is invalid") from exc


def _journal(path: Path, packet: dict) -> dict:
    try:
        return parse_journal(_input(path, limit=MAX_JOURNAL_BYTES, label="journal"), packet)
    except JournalError as exc:
        raise JournalCliError("The review journal cannot be verified against its packet") from exc


def _write(path: Path, payload: dict) -> str:
    if path.suffix.casefold() != ".json":
        raise JournalCliError("The output must end in .json")
    try:
        return private_write(path, payload, limit=MAX_IMPORT_BYTES)
    except (ReviewWireError, OSError) as exc:
        raise JournalCliError(
            "Private output could not be created without overwriting a file"
        ) from exc


def _summary(journal: dict, packet: dict) -> dict[str, Any]:
    summary = journal_summary(journal, packet)
    return {
        "kind": "noticebridge-private-review-journal-summary",
        **summary,
        "source_pdf_authority_verified": False,
        "release_approved": False,
    }


def _args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--packet", type=Path, required=True, help="Locally retained blinded review packet JSON"
    )
    actions = parser.add_subparsers(dest="command", required=True)
    init = actions.add_parser("init", parents=[common], help="Start a new unlabelled journal")
    init.add_argument("--reviewer", required=True, help="Local reviewer pseudonym")
    init.add_argument("--output", type=Path, required=True, help="New private JSON path")
    for action in ("decide", "clear", "note", "attest", "revoke", "verify", "submit"):
        sub = actions.add_parser(action, parents=[common], help=f"Offline {action} action")
        sub.add_argument("--journal", type=Path, required=True)
        if action not in {"verify"}:
            sub.add_argument("--output", type=Path, required=True)
        if action in {"decide", "clear", "note"}:
            sub.add_argument("--case", required=True, help="Exact blinded case identifier")
        if action == "decide":
            sub.add_argument("--relation", required=True)
            sub.add_argument("--change-kind", required=True)
            sub.add_argument("--inspection", required=True)
            sub.add_argument("--note", default="")
        if action == "note":
            sub.add_argument("--note", required=True)
        if action == "submit":
            sub.add_argument(
                "--confirm-human-review",
                action="store_true",
                help="Confirm that a person independently inspected source PDFs",
            )
    merge = actions.add_parser("merge", parents=[common], help="Merge disjoint offline forks")
    for label in ("base", "first", "second"):
        merge.add_argument("--" + label, type=Path, required=True)
    merge.add_argument("--output", type=Path, required=True)
    return parser.parse_args(argv)


def command(argv: list[str] | None = None) -> dict[str, Any]:
    args = _args(argv)
    packet = _packet(args.packet)
    if args.command == "init":
        result = new_journal(packet, args.reviewer)
        _write(args.output, result)
        return _summary(result, packet)
    if args.command == "merge":
        result = merge_disjoint_journals(
            _journal(args.base, packet),
            _journal(args.first, packet),
            _journal(args.second, packet),
            packet,
        )
        _write(args.output, result)
        return _summary(result, packet)
    journal = _journal(args.journal, packet)
    if args.command == "verify":
        replay_journal(journal, packet)
        return _summary(journal, packet)
    if args.command == "submit":
        if not args.confirm_human_review:
            raise JournalCliError("A person must explicitly confirm independent review")
        submission = complete_submission(journal, packet)
        _write(args.output, submission)
        summary = _summary(journal, packet)
        return {
            **summary,
            "submission_sha256": canonical_digest(submission),
            "submission_complete": True,
        }
    payload: dict[str, Any] = {}
    case: str | None = getattr(args, "case", None)
    if args.command == "decide":
        payload = {
            "relation": args.relation,
            "change_kind": args.change_kind,
            "inspection": args.inspection,
            "note": args.note,
        }
    elif args.command == "note":
        payload = {"note": args.note}
    result = append_event(journal, packet, action=args.command, case_id=case, payload=payload)
    _write(args.output, result)
    return _summary(result, packet)


def main(argv: list[str] | None = None) -> int:
    try:
        summary = command(argv)
    except (JournalCliError, JournalError, ReviewWireError) as exc:
        # All domain errors are deliberately constructed without PDF quotes,
        # source filenames or arbitrary reviewer free-text.
        print(f"Review journal failed: {str(exc)[:200]}", file=sys.stderr)
        return 1
    print(json.dumps(summary, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
