"""Private offline Q&A over a saved NoticeBridge comparison report.

Usage:
    python -m noticebridge.chat_cli report.json --question "Which deadlines changed?"
    python -m noticebridge.chat_cli report.json --interactive
    python -m noticebridge.chat_cli report.json --question "Show fees" --output answer.json

By default the terminal prints a **quote-free** summary only. Opt into a
private, atomic no-overwrite JSON export to retain source quotes and pages.
No network request, model call or source authority verification is implied.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .chat_queries import MAX_QUESTION_CHARS, VERIFY_NOTICE, Answer, ask_report, index_report

MAX_SESSION_QUESTIONS = 20
MAX_SAVED_REPORT_BYTES = 64 * 1024 * 1024
MAX_INTERACTIVE_INPUT = MAX_QUESTION_CHARS + 10


class QueryCliError(ValueError):
    """Do not include raw source passages or filesystem secrets in its message."""


def _load_validated_report(path: Path):
    """Reuse the existing fail-closed report schema validator, not a second grammar."""
    try:
        if path.stat().st_size > MAX_SAVED_REPORT_BYTES:
            raise QueryCliError("The local report exceeds the 64 MiB limit.")
    except OSError as exc:
        raise QueryCliError("Could not inspect the saved evidence report.") from exc
    # This import is intentionally late so library-only question answering
    # requires no OS worker, network stack, or FastAPI request lifecycle.
    from .verify_report import ReplayError, _load_report

    try:
        return _load_report(path)
    except ReplayError as exc:
        raise QueryCliError("The saved evidence report did not pass schema validation.") from exc


def _verify_optional_sources(report, original: Path | None, revised: Path | None) -> bool:
    if original is None and revised is None:
        return False
    if original is None or revised is None:
        raise QueryCliError("Provide both --original and --revised for local replay verification.")
    from .extract import MAX_UPLOAD_BYTES, InvalidDocument
    from .isolation import ProcessingFailed, ProcessingTimedOut
    from .provenance import InvalidReportProvenance
    from .verify_report import ReplayError, _read_bounded, verify_saved_report

    try:
        old_bytes = _read_bounded(original, MAX_UPLOAD_BYTES, "original PDF")
        new_bytes = _read_bounded(revised, MAX_UPLOAD_BYTES, "revised PDF")
        verify_saved_report(report, old_bytes, new_bytes)
    except (
        ReplayError,
        InvalidDocument,
        InvalidReportProvenance,
        ProcessingFailed,
        ProcessingTimedOut,
        OSError,
    ) as exc:
        raise QueryCliError(
            "Saved report replay failed; do not rely on this report until the "
            "source PDFs and OCR mode match."
        ) from exc
    return True


def _fingerprints(report) -> dict[str, str]:
    return {item.id: item.sha256 for item in report.documents}


def _summary(answer: Answer, *, replay_verified: bool) -> dict[str, Any]:
    """Quote-free output suitable for logfiles and shell pipelines."""
    result = answer.to_json(with_quotations=False)
    result["source_replay_verified"] = replay_verified
    result["type"] = "noticebridge-local-q-and-a-summary"
    result["notice"] = VERIFY_NOTICE
    return result


def _private_export(report, records: list[tuple[str, Answer]], *, replay_verified: bool) -> bytes:
    """JSON with quotations. Never export source PDF bytes or arbitrary paths."""
    payload = {
        "schema_version": 1,
        "type": "noticebridge-private-query-transcript",
        "document_fingerprints": _fingerprints(report),
        "source_replay_verified": replay_verified,
        "authority_verified": False,
        "notice": VERIFY_NOTICE,
        "questions": [
            {"question": question, "answer": answer.to_json(with_quotations=True)}
            for question, answer in records
        ],
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    return encoded.encode("utf-8")


def _save_private(path: Path, payload: bytes) -> None:
    """Use the existing atomic, no-clobber private-report writer."""
    if path.suffix.casefold() != ".json":
        raise QueryCliError("The private Q&A output must end with .json.")
    from .compare_cli import CliError, _publish_report

    try:
        _publish_report(path, payload)
    except CliError as exc:
        raise QueryCliError(
            "Private Q&A output could not be saved without overwriting a file."
        ) from exc


def _read_question() -> str | None:
    """A bounded line-based prompt; EOF ends the local session cleanly."""
    print("Question (or /exit to finish): ", end="", flush=True)
    line = sys.stdin.readline(MAX_INTERACTIVE_INPUT + 1)
    if not line:
        return None
    if len(line) > MAX_INTERACTIVE_INPUT:
        # Drain the remainder of this single line to avoid interpreting part
        # of an oversized input as an unrelated follow-up question.
        while line and "\n" not in line:
            line = sys.stdin.readline(2048)
        raise QueryCliError(f"Question exceeds {MAX_QUESTION_CHARS} characters.")
    question = line.strip()
    return None if question.lower() in ("/exit", "/quit", "exit", "quit") else question


def _print_summary(answer: Answer, *, replay_verified: bool, index: int) -> None:
    # Do not print PDF snippets or user questions by default. Terminal logs
    # can outlive a private analysis session on shared computers.
    print(
        f"Answer {index}: {answer.title} | status={answer.status} | "
        f"findings={len(answer.finding_ids)} | cited_pages={len(answer.citations)} | "
        f"source_replay={'passed' if replay_verified else 'not_run'}"
    )
    if answer.index_limited:
        print("Some later findings were not included in the search index.")
    print("Evidence is not independently issuer-authenticated.")


def execute(
    report,
    questions: list[str],
    *,
    output: Path | None = None,
    replay_verified: bool = False,
    stdout_json: bool = False,
) -> list[dict[str, Any]]:
    """Purely local saved-report session with max-history and no state leakage."""
    if not 1 <= len(questions) <= MAX_SESSION_QUESTIONS:
        raise QueryCliError(f"Session must contain 1 to {MAX_SESSION_QUESTIONS} questions.")
    index = index_report(report)
    records: list[tuple[str, Answer]] = []
    summaries: list[dict[str, Any]] = []
    prior: str | None = None
    for ordinal, question in enumerate(questions, start=1):
        try:
            answer = ask_report(report, question, previous_question=prior, search_index=index)
        except (ValueError, TypeError) as exc:
            raise QueryCliError("Invalid local question; enter a short text question.") from exc
        records.append((question, answer))
        prior = question
        result = _summary(answer, replay_verified=replay_verified)
        summaries.append(result)
        if not stdout_json:
            _print_summary(answer, replay_verified=replay_verified, index=ordinal)
    if output is not None:
        _save_private(output, _private_export(report, records, replay_verified=replay_verified))
        if not stdout_json:
            print(f"Saved a private Q&A JSON report ({len(records)} question(s)).")
    if stdout_json:
        print(
            json.dumps(
                {
                    "type": "noticebridge-local-q-and-a-session-summary",
                    "question_count": len(summaries),
                    "answers": summaries,
                    "source_replay_verified": replay_verified,
                    "private_export_sha256": (
                        None if output is None else hashlib.sha256(output.read_bytes()).hexdigest()
                    ),
                },
                ensure_ascii=True,
                sort_keys=True,
            )
        )
    return summaries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Existing private NoticeBridge report JSON")
    request = parser.add_mutually_exclusive_group(required=True)
    request.add_argument(
        "--question", action="append", help="Ask one question; repeat up to 20 times"
    )
    request.add_argument(
        "--interactive", action="store_true", help="Run a private local terminal Q&A session"
    )
    parser.add_argument(
        "--original", type=Path, help="Original source PDF for optional replay verification"
    )
    parser.add_argument(
        "--revised", type=Path, help="Revised source PDF for optional replay verification"
    )
    parser.add_argument(
        "--output", type=Path, help="Create new, private, no-overwrite .json with source quotations"
    )
    parser.add_argument(
        "--summary-json", action="store_true", help="Print quote-free JSON result metadata"
    )
    args = parser.parse_args(argv)
    try:
        report = _load_validated_report(args.report)
        verified = _verify_optional_sources(report, args.original, args.revised)
        if args.interactive:
            index = index_report(report)
            history: list[tuple[str, Answer]] = []
            prior: str | None = None
            while len(history) < MAX_SESSION_QUESTIONS:
                try:
                    question = _read_question()
                except QueryCliError:
                    # The oversized line has already been drained. Keep the
                    # valid in-memory session instead of losing its transcript.
                    print(f"Question exceeds {MAX_QUESTION_CHARS} characters; try a shorter one.")
                    continue
                if question is None:
                    break
                if not question:
                    continue
                try:
                    answer = ask_report(
                        report, question, previous_question=prior, search_index=index
                    )
                except ValueError:
                    print(f"Use 1 to {MAX_QUESTION_CHARS} characters.")
                    continue
                history.append((question, answer))
                prior = question
                _print_summary(answer, replay_verified=verified, index=len(history))
            if args.output and history:
                _save_private(
                    args.output, _private_export(report, history, replay_verified=verified)
                )
                print(f"Saved a private Q&A JSON report ({len(history)} question(s)).")
            if not history:
                print("No question was submitted; no private transcript was written.")
        else:
            execute(
                report,
                args.question,
                output=args.output,
                replay_verified=verified,
                stdout_json=args.summary_json,
            )
    except QueryCliError as exc:
        print(f"Q&A failed: {str(exc)[:240]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
