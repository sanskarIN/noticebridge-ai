"""Offline, rule-based closing-time decisions for one or two trusted fixture PDFs."""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path

from .corpus_pdf import (
    LAYOUT_UNITS_PER_POINT,
    MAX_PDF_DOCUMENTS,
    PdfLine,
    PdfWorkerUnavailable,
    _citation,
    _read_pdf_corpus,
)
from .corpus_search_cli import CorpusSource, SearchError, _read_sources
from .document_ingestion import IngestionError

_MONTHS = {month: i for i, month in enumerate(
    "january february march april may june july august september october november december".split(),
    1,
)}
_CLOCK = (
    r"(?P<hour>[0-9]{1,2}):(?P<minute>[0-5][0-9])"
    r"(?: +(?P<meridiem>AM|PM))?(?: +(?P<zone>UTC|GMT|IST))?\.?"
)
_LABEL = re.compile(r"application(?: submission)? closing time: +" + _CLOCK, re.ASCII | re.I)
_SENTENCE = re.compile(
    r"applications close(?: on (?P<day>[0-9]{1,2}) (?P<month>[A-Za-z]+) "
    r"(?P<year>[0-9]{4}))? at +" + _CLOCK,
    re.ASCII | re.I,
)
_RELATED = re.compile(
    r"\b(?:applications?|submissions?)\b.*\b(?:clos\w*|deadline|cutoff)\b"
    r"|\b(?:clos\w*|deadline|cutoff)\b.*\b(?:applications?|submissions?)\b",
    re.I | re.ASCII,
)
# Deliberately accept only standalone, self-referential status statements.
# Relevance or retrieval scores cannot override a marked inactive source.
_INACTIVE = re.compile(
    r"this (?:notice|document) (?:"
    r"(?:is|was|has been) (?:withdrawn|superseded|cancelled|canceled|revoked|rescinded)"
    r"|is no longer (?:valid|in effect))\.?",
    re.ASCII | re.I,
)


def _looks_like_wrap(first: PdfLine, second: PdfLine) -> bool:
    if (
        first.page != second.page or first.line + 1 != second.line
        or first.origin is None or second.origin is None
    ):
        return False
    x, y = first.origin
    next_x, next_y = second.origin
    unit = LAYOUT_UNITS_PER_POINT
    # Conservative text-layout heuristic, not a reading-order reconstruction:
    # require a similar left edge and a nearby, lower line, not a peer column.
    return abs(next_x - x) <= 12 * unit and 7 * unit <= next_y - y <= 24 * unit


def _marked_inactive(lines: tuple[PdfLine, ...]) -> bool:
    previous: PdfLine | None = None
    for current in lines:
        if _INACTIVE.fullmatch(current.text):
            return True
        if (
            previous is not None
            and _looks_like_wrap(previous, current)
            and _INACTIVE.fullmatch(f"{previous.text} {current.text}")
        ):
            return True
        previous = current
    return False


Clock = tuple[int, int, str | None]


def _explicit_time(text: str) -> tuple[Clock, date | None] | None:
    match = _LABEL.fullmatch(text) or _SENTENCE.fullmatch(text)
    if not match:
        return None
    part = match.groupdict()
    stated_date = None
    if part.get("year"):
        try:
            stated_date = date(int(part["year"]), _MONTHS[part["month"].lower()], int(part["day"]))
        except (KeyError, ValueError):
            return None
    hour = int(part["hour"])
    meridiem = part["meridiem"]
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem.lower() == "pm" else 0)
    elif len(part["hour"]) != 2 or hour > 23:
        return None
    clock = hour, int(part["minute"]), part["zone"].upper() if part["zone"] else None
    return clock, stated_date


def inspect_closing_time(sources: tuple[CorpusSource, ...]) -> dict:
    """Inspect explicit lines, without choosing which document or time applies."""
    docs = _read_pdf_corpus(sources)
    out = {
        "schema": "noticebridge-explicit-closing-time-v1",
        "status": "abstain",
        "reason": None,
        "reported_time": None,
        "citations": [],
        "authority_or_applicability_verified": False,
    }
    if any(doc.unindexed_pages for doc in docs):
        return {**out, "reason": "pdf_text_incomplete"}

    if any(_marked_inactive(doc.lines) for doc in docs):
        return {**out, "reason": "source_marked_inactive"}

    choices: dict[Clock, list[dict]] = {}
    dated_evidence: dict[date, dict] = {}
    has_undated_time = False
    uncertain = False
    for slot, (source, doc) in enumerate(zip(sources, docs, strict=True), 1):
        seen_on_source = set()
        for line in doc.lines:
            value = _explicit_time(line.text)
            if value is None:
                uncertain |= bool(_RELATED.search(line.text))
                continue
            if value not in seen_on_source:
                clock, stated_date = value
                citation = _citation(slot, source, doc, line)
                choices.setdefault(clock, []).append(citation)
                if stated_date is None:
                    has_undated_time = True
                else:
                    dated_evidence.setdefault(stated_date, citation)
                seen_on_source.add(value)
        uncertain |= not seen_on_source
    if len(choices) > 1:
        distinct = list(choices.values())
        return {
            **out, "status": "conflicting_excerpts", "reason": "different_explicit_closing_times",
            "citations": [distinct[0][0], distinct[1][0]],
        }
    if len(dated_evidence) > 1:
        return {
            **out, "status": "conflicting_excerpts", "reason": "different_explicit_closing_dates",
            "citations": list(dated_evidence.values())[:2],
        }
    if len(choices) != 1 or uncertain:
        return {**out, "reason": "no_unambiguous_explicit_time_in_every_source"}
    (hour, minute, zone), citations = next(iter(choices.items()))
    return {
        **out, "status": "explicit_excerpt",
        "reason": "clock_only_missing_date" if dated_evidence and has_undated_time else None,
        "reported_time": {"clock": f"{hour:02d}:{minute:02d}", "zone_as_printed": zone},
        "citations": citations,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdfs", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        if not 1 <= len(args.pdfs) <= MAX_PDF_DOCUMENTS:
            raise SearchError("Select one or two PDFs.")
        result = inspect_closing_time(_read_sources(args.pdfs))
    except (OSError, SearchError, PdfWorkerUnavailable, IngestionError):
        parser.exit(2, "noticebridge: could not inspect the selected trusted PDFs.\n")
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
