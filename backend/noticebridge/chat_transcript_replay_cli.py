"""Verify source quotes in a private NoticeBridge chat transcript without AI.

Usage:
  python -m noticebridge.chat_transcript_replay_cli report.json transcript.json \\
    --output private-chat-audit.json --summary-json

No question, response or quoted source passage is printed. All saved artifacts
remain local and are created with no-overwrite semantics. An exact report quote
is NOT independently verified against PDF bytes or an official issuer source.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from .chat_transcript_replay import (
    MAX_TRANSCRIPT_BYTES,
    TranscriptReplayError,
    check_chat_transcript,
    transcript_summary,
)
from .review_wire import ReviewWireError, private_write, safe_json_path


class ChatAuditCliError(ValueError):
    """Private-file error containing no file paths, questions or source words."""


def _safe_input(path: Path, max_bytes: int, label: str) -> bytes:
    if path.suffix.casefold() != ".json":
        raise ChatAuditCliError(f"{label} must be a JSON file")
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= max_bytes:
            raise ChatAuditCliError(f"{label} must be a bounded, regular private file")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or opened.st_size > max_bytes:
                raise ChatAuditCliError(f"{label} was replaced during opening")
            if os.name == "posix" and (opened.st_dev, opened.st_ino) != (
                before.st_dev,
                before.st_ino,
            ):
                raise ChatAuditCliError(f"{label} was swapped during import")
            content = stream.read(max_bytes + 1)
    except ChatAuditCliError:
        raise
    except OSError as exc:
        raise ChatAuditCliError(f"{label} cannot be read securely") from exc
    if not 0 < len(content) <= max_bytes:
        raise ChatAuditCliError(f"{label} exceeded the source byte limit")
    return content


def evaluate_export(
    report_path: Path, transcript_path: Path, output: Path, *, maximum_exchanges: int = 20
) -> dict:
    """Replay citation identity against a saved report and persist private audit."""
    if type(maximum_exchanges) is not int or not 1 <= maximum_exchanges <= 20:
        raise ChatAuditCliError("Chat exchange budget must be between 1 and 20")
    try:
        safe_json_path(output)
    except ReviewWireError as exc:
        raise ChatAuditCliError("Choose a new private JSON output file") from exc
    try:
        from .verify_report import _load_report
    except ImportError as exc:
        raise ChatAuditCliError("The complete comparison backend is required") from exc
    try:
        report = _load_report(report_path)
    except (ValueError, OSError) as exc:
        raise ChatAuditCliError("Saved comparison report is invalid or missing") from exc
    transcript = _safe_input(transcript_path, MAX_TRANSCRIPT_BYTES, "Chat transcript")
    try:
        audit = check_chat_transcript(transcript, report, maximum_exchanges=maximum_exchanges)
    except (TranscriptReplayError, TypeError, RecursionError) as exc:
        raise ChatAuditCliError("Transcript citations cannot be replayed safely") from exc
    try:
        private_write(output, audit, limit=4 * 1024 * 1024)
    except ReviewWireError as exc:
        raise ChatAuditCliError("Could not save a private no-overwrite chat audit") from exc
    return transcript_summary(audit)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Saved verified comparison JSON")
    parser.add_argument("transcript", type=Path, help="Saved browser chat export JSON")
    parser.add_argument(
        "--output", required=True, type=Path, help="New private JSON audit file (no overwrite)"
    )
    parser.add_argument(
        "--max-exchanges", default=20, type=int, help="Bound exchanges inspected, at most 20"
    )
    parser.add_argument(
        "--summary-json", action="store_true", help="Print a quote-free machine-readable status"
    )
    parser.add_argument(
        "--require-all-citations",
        action="store_true",
        help="Exit 2 if a reported citation is unsupported",
    )
    args = parser.parse_args(argv)
    try:
        summary = evaluate_export(
            args.report, args.transcript, args.output, maximum_exchanges=args.max_exchanges
        )
    except ChatAuditCliError as exc:
        print(f"Chat citation audit failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json:
        print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    else:
        print(
            f"Saved local chat citation audit: {summary['exact_report_citations']} exact and "
            f"{summary['report_excerpt_citations']} display excerpts match the comparison report "
            f"({summary['citation_count']} citation(s) total)."
        )
        print("Answer wording and official source authority are NOT verified.")
    if args.require_all_citations and (
        summary["unsupported_citations"] or summary["unrecognized_finding_ids"]
    ):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
