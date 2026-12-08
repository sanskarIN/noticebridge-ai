"""Local-only CLI for lifecycle and policy intelligence.

Usage:
    python -m noticebridge.notice_intelligence_cli old.pdf new.pdf --output intelligence.json

The command never authenticates the issuer and never overwrites an existing
report.  Full source quotations exist only in the requested JSON output; the
terminal summary is quote-free.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from .api import safe_filename
from .compare_cli import CliError, _input_pdf
from .extract import InvalidDocument, extract_pdf, parse_ocr_selection
from .notice_intelligence import build_notice_intelligence_report, quote_free_summary

MAX_OUTPUT_BYTES = 64 * 1024 * 1024
ERROR_LIMIT = 300


def _destination(path: Path) -> None:
    if path.suffix.casefold() != ".json":
        raise CliError("The intelligence output path must end in .json.")
    if path.exists() or path.is_symlink():
        raise CliError("The intelligence output already exists. Select a new filename.")
    if not path.parent.is_dir():
        raise CliError("The output parent directory does not exist.")


def _publish(path: Path, payload: bytes) -> None:
    _destination(path)
    if not payload or len(payload) > MAX_OUTPUT_BYTES:
        raise CliError("The generated intelligence report exceeds the local safety limit.")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b",
            prefix=".noticebridge-intelligence-",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    except FileExistsError as exc:
        raise CliError("The intelligence output already exists. Select a new filename.") from exc
    except OSError as exc:
        raise CliError("Unable to publish an atomic private intelligence report.") from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def compare_notice_intelligence(
    original_path: Path,
    revised_path: Path,
    output_path: Path,
    *,
    automatic_ocr: bool = False,
    original_ocr_pages: str = "",
    revised_ocr_pages: str = "",
) -> dict:
    _destination(output_path)
    try:
        first_pages = parse_ocr_selection(original_ocr_pages)
        second_pages = parse_ocr_selection(revised_ocr_pages)
    except InvalidDocument as exc:
        raise CliError(str(exc)) from exc

    first_bytes = _input_pdf(original_path, "original")
    second_bytes = _input_pdf(revised_path, "revised")
    first_name = safe_filename(original_path.name, fallback="original.pdf")
    second_name = safe_filename(revised_path.name, fallback="revised.pdf")
    try:
        original = extract_pdf(
            first_bytes,
            document_id="original",
            filename=first_name,
            enable_ocr=automatic_ocr,
            ocr_override_pages=first_pages,
        )
        revised = extract_pdf(
            second_bytes,
            document_id="revised",
            filename=second_name,
            enable_ocr=automatic_ocr,
            ocr_override_pages=second_pages,
        )
    except InvalidDocument as exc:
        raise CliError("A local source PDF was rejected by the bounded extractor.") from exc

    report = build_notice_intelligence_report(original, revised)
    payload = (report.model_dump_json(indent=2) + "\n").encode("utf-8")
    _publish(output_path, payload)
    return quote_free_summary(report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Extract lifecycle and policy wording from two local notice PDFs. "
            "The report is evidence-linked but does not authenticate issuer authority."
        )
    )
    parser.add_argument("original", type=Path)
    parser.add_argument("revised", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--automatic-ocr", action="store_true")
    parser.add_argument("--original-ocr-pages", default="", metavar="PAGES")
    parser.add_argument("--revised-ocr-pages", default="", metavar="PAGES")
    parser.add_argument("--summary-json", action="store_true")
    args = parser.parse_args(argv)

    try:
        summary = compare_notice_intelligence(
            args.original,
            args.revised,
            args.output,
            automatic_ocr=args.automatic_ocr,
            original_ocr_pages=args.original_ocr_pages,
            revised_ocr_pages=args.revised_ocr_pages,
        )
    except CliError as exc:
        print(f"Notice intelligence failed: {str(exc)[:ERROR_LIMIT]}", file=sys.stderr)
        return 1

    if args.summary_json:
        print(json.dumps(summary, sort_keys=True, ensure_ascii=True))
    else:
        value = summary["summary"]
        print(
            "Saved private notice intelligence report: "
            f"lifecycle={value['lifecycle_changes']} | "
            f"policy={value['policy_changes']} | "
            f"critical={value['critical_review_items']} | "
            f"ambiguous={value['ambiguous_items']}"
        )
        print("Issuer authority, legal effect and applicant eligibility remain unverified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
