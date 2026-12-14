"""Offline full-PDF text search for NoticeBridge's exact saved source pair.

Examples:
  python -m noticebridge.document_search_cli report.json original.pdf revised.pdf \\
    --question "What did the revised notice say about registration?"
  python -m noticebridge.document_search_cli report.json original.pdf revised.pdf \\
    --questions-file private-questions.json --output private-text-excerpts.json

All PDF bytes remain local. The default stdout result never includes question
text, filenames or PDF quotations. A private JSON export is explicit, atomic,
and never overwrites an existing path. The source PDF parser runs in a bounded
subprocess, not in the CLI process. No issuer authentication is claimed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from .document_search import (
    MAX_QUERIES,
    MAX_QUERY_CHARS,
    MAX_SOURCE_BYTES,
    DocumentSearchError,
    SearchAnswer,
)
from .document_search_process import (
    SearchWorkerError,
    SearchWorkerTimedOut,
    run_isolated_document_search,
)

MAX_REPORT_BYTES = 64 * 1024 * 1024
MAX_QUESTION_FILE_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 2 * 1024 * 1024


class DocumentSearchCliError(ValueError):
    """An actionable diagnostic, never including private source or question text."""


def _read_source(path: Path, role: str) -> bytes:
    if path.suffix.casefold() != ".pdf":
        raise DocumentSearchCliError(f"The {role} source must use a .pdf filename.")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_SOURCE_BYTES + 1)
    except OSError as exc:
        raise DocumentSearchCliError(f"Could not read the {role} PDF.") from exc
    if not 0 < len(data) <= MAX_SOURCE_BYTES:
        raise DocumentSearchCliError(f"The {role} PDF must be nonempty and at most 10 MiB.")
    if not data.lstrip().startswith(b"%PDF-"):
        raise DocumentSearchCliError(f"The {role} source is not a recognized PDF.")
    return data


def _read_report(path: Path):
    try:
        if not 0 < path.stat().st_size <= MAX_REPORT_BYTES:
            raise DocumentSearchCliError("The saved comparison is empty or too large.")
    except OSError as exc:
        raise DocumentSearchCliError("Could not inspect the saved comparison.") from exc
    from .verify_report import ReplayError, _load_report

    try:
        result = _load_report(path)
    except ReplayError as exc:
        raise DocumentSearchCliError("The saved comparison failed schema validation.") from exc
    if len(result.documents) != 2 or [d.id for d in result.documents] != ["original", "revised"]:
        raise DocumentSearchCliError("The saved comparison has invalid PDF roles.")
    return result


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise DocumentSearchCliError("Question file has a duplicate JSON field.")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise DocumentSearchCliError("Question file contains an invalid JSON number.")


def _read_questions(path: Path) -> list[str]:
    if path.suffix.casefold() != ".json":
        raise DocumentSearchCliError("The question file must be a .json file.")
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_QUESTION_FILE_BYTES + 1)
    except OSError as exc:
        raise DocumentSearchCliError("Could not read the question file.") from exc
    if not raw or len(raw) > MAX_QUESTION_FILE_BYTES:
        raise DocumentSearchCliError("The question file must be at most 64 KiB.")
    try:
        value = json.loads(
            raw,
            object_pairs_hook=_unique_members,
            parse_constant=_reject_constant,
        )
    except DocumentSearchCliError:
        raise
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise DocumentSearchCliError("Question file is not valid JSON.") from exc
    if type(value) is not dict or value.keys() != {"questions"}:
        raise DocumentSearchCliError("Question JSON must have exactly one questions array.")
    return _check_questions(value["questions"])


def _check_questions(questions: object) -> list[str]:
    if type(questions) is not list or not 1 <= len(questions) <= MAX_QUERIES:
        raise DocumentSearchCliError("Provide between 1 and 20 questions.")
    if any(
        type(item) is not str or not item.strip() or len(item) > MAX_QUERY_CHARS
        for item in questions
    ):
        raise DocumentSearchCliError("Each question must be 1 to 500 characters.")
    return [item.strip() for item in questions]


def _quote_free_summary(
    answers: list[SearchAnswer],
    original: bytes,
    revised: bytes,
    *,
    exported: bytes | None,
) -> dict[str, Any]:
    status = Counter(answer.status for answer in answers)
    roles = Counter(hit.document_id for answer in answers for hit in answer.hits)
    return {
        "schema_version": 1,
        "type": "noticebridge-local-full-text-search-summary",
        "question_count": len(answers),
        "source_sha256": {
            "original": hashlib.sha256(original).hexdigest(),
            "revised": hashlib.sha256(revised).hexdigest(),
        },
        "result_statuses": dict(sorted(status.items())),
        "cited_roles": {"original": roles["original"], "revised": roles["revised"]},
        "total_source_excerpts": sum(len(answer.hits) for answer in answers),
        "pages_without_text": {
            "original": answers[0].uncovered_pages["original"],
            "revised": answers[0].uncovered_pages["revised"],
        },
        "source_parser_isolated": True,
        "authority_verified": False,
        "comparison_verified": False,
        "private_export_sha256": hashlib.sha256(exported).hexdigest() if exported else None,
        "notice": (
            "Source excerpts are not an issuer-authenticated official notice and do not "
            "prove a legal or administrative change. Check the original publications."
        ),
    }


def _private_payload(
    answers: list[SearchAnswer],
    original: bytes,
    revised: bytes,
    *,
    local_model: bool = False,
) -> bytes:
    output = {
        "schema_version": 1,
        "type": "noticebridge-private-full-text-search-results",
        "authority_verified": False,
        "comparison_verified": False,
        "source_sha256": {
            "original": hashlib.sha256(original).hexdigest(),
            "revised": hashlib.sha256(revised).hexdigest(),
        },
        "questions": [answer.to_dict(with_quotes=True) for answer in answers],
    }
    if local_model:
        from .grounded_answer import add_grounded_answer

        output["local_model_answer"] = add_grounded_answer(answers[0], output["source_sha256"])
    return (json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _save_no_replace(path: Path, content: bytes) -> None:
    if path.suffix.casefold() != ".json":
        raise DocumentSearchCliError("Private output must end with .json.")
    if not 0 < len(content) <= MAX_OUTPUT_BYTES:
        raise DocumentSearchCliError("Private source excerpt export exceeds the 2 MiB limit.")
    from .compare_cli import CliError, _publish_report

    try:
        _publish_report(path, content)
    except CliError as exc:
        raise DocumentSearchCliError(
            "Private source excerpts could not be saved without overwriting a file."
        ) from exc


def execute(
    report,
    original: bytes,
    revised: bytes,
    questions: list[str],
    *,
    output: Path | None = None,
    json_stdout: bool = False,
    local_model: bool = False,
) -> list[SearchAnswer]:
    """Compare saved hashes, run isolated native search and print quote-free results."""
    questions = _check_questions(questions)
    if local_model and (output is None or len(questions) != 1):
        raise DocumentSearchCliError("Local model selection requires one question and --output.")
    first, second = report.documents
    if [first.id, second.id] != ["original", "revised"]:
        raise DocumentSearchCliError("The report does not contain the expected two PDF roles.")
    try:
        answers = run_isolated_document_search(
            original,
            revised,
            original_sha256=first.sha256,
            revised_sha256=second.sha256,
            original_filename=first.filename,
            revised_filename=second.filename,
            original_pages=first.page_count,
            revised_pages=second.page_count,
            questions=questions,
        )
    except DocumentSearchError as exc:
        raise DocumentSearchCliError(
            "Source bytes, PDF page counts or questions do not match the saved report."
        ) from exc
    except SearchWorkerTimedOut as exc:
        raise DocumentSearchCliError("The isolated PDF text search timed out.") from exc
    except SearchWorkerError as exc:
        raise DocumentSearchCliError("The isolated PDF text search could not finish.") from exc
    private = (
        _private_payload(answers, original, revised, local_model=local_model)
        if output is not None else None
    )
    if output is not None and private is not None:
        _save_no_replace(output, private)
    summary = _quote_free_summary(answers, original, revised, exported=private)
    if json_stdout:
        print(json.dumps(summary, sort_keys=True, ensure_ascii=True))
    else:
        print(
            f"Searched {len(answers)} question(s); found "
            f"{summary['total_source_excerpts']} page-linked source excerpt(s). "
            f"Unmatched: {summary['result_statuses'].get('no_evidence', 0)}."
        )
        print("No official issuer authority or change conclusion was established.")
    return answers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Saved NoticeBridge comparison JSON")
    parser.add_argument("original", type=Path, help="Exact original PDF")
    parser.add_argument("revised", type=Path, help="Exact revised PDF")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument(
        "--question",
        action="append",
        help="Question (repeat up to 20 times)",
    )
    selection.add_argument(
        "--questions-file",
        type=Path,
        help='Private JSON with a {"questions": ["...", "..."]} array',
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="New private JSON excerpt file (never overwrite)",
    )
    parser.add_argument(
        "--summary-json",
        action="store_true",
        help="Print quote-free JSON counters",
    )
    parser.add_argument(
        "--local-model-excerpts", action="store_true",
        help="Allow one question and selected excerpts to reach trusted cloud-disabled Ollama",
    )
    args = parser.parse_args(argv)
    try:
        report = _read_report(args.report)
        questions = _read_questions(args.questions_file) if args.questions_file else args.question
        questions = _check_questions(questions)
        original = _read_source(args.original, "original")
        revised = _read_source(args.revised, "revised")
        execute(
            report,
            original,
            revised,
            questions,
            output=args.output,
            json_stdout=args.summary_json,
            local_model=args.local_model_excerpts,
        )
    except DocumentSearchCliError as exc:
        print(f"PDF source search failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
