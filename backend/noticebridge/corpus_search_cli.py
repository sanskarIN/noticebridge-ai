"""Offline, request-scoped evidence retrieval over explicitly selected source files."""

import argparse
import json
import re
import stat
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from .document_ingestion import (
    MAX_SOURCE_BYTES,
    IngestedDocument,
    IngestedPassage,
    IngestionError,
    ingest_document,
)

MAX_DOCUMENTS = 8
MAX_CORPUS_BYTES = 4 * 1024 * 1024
MAX_CORPUS_CHARACTERS = 1024 * 1024
MAX_CORPUS_PASSAGES = 8192
MAX_QUERY_CHARS = 512
MAX_TERMS = 24
MAX_RESULTS = 8
MAX_CITATION_BYTES = 64 * 1024
CITATION_SCHEMA = "noticebridge-lexical-citation-v1"
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_STOP = frozenset(
    "a an and are as at be by can do does for from how in is it of on or that "
    "the to was were what when where which who will with would".split()
)


class SearchError(ValueError):
    """Safe error through the local command line."""


@dataclass(frozen=True, slots=True)
class CorpusSource:
    filename: str
    content: bytes


def _query_terms(question: str) -> frozenset[str]:
    if (
        type(question) is not str
        or not 0 < len(question) <= MAX_QUERY_CHARS
        or any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in question)
    ):
        raise SearchError("Question must contain 1 to 512 characters without controls.")
    terms = frozenset(x for x in _WORD.findall(question.casefold()) if x not in _STOP)
    if len(terms) > MAX_TERMS:
        raise SearchError("Question has too many distinct search terms.")
    return terms


def _citation(slot: int, doc: IngestedDocument, passage: IngestedPassage) -> dict:
    return {
        "schema": CITATION_SCHEMA,
        "source_slot": slot,
        "filename": doc.filename,
        "sha256": doc.sha256,
        "format": doc.format,
        "evidence_id": passage.evidence_id,
        "location": asdict(passage.location),
        "extraction_method": passage.extraction_method,
        "start": 0,
        "end": len(passage.text),
        "quote": passage.text,
    }


def search_corpus(sources: tuple[CorpusSource, ...], question: str, *, limit: int = 5) -> dict:
    """Return exact lexical source excerpts, never a generated factual answer."""
    terms = _query_terms(question)
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise SearchError("Result limit must be between one and eight.")
    if not 1 <= len(sources) <= MAX_DOCUMENTS:
        raise SearchError("Supply between one and eight explicit documents.")
    if any(type(item.content) is not bytes for item in sources):
        raise SearchError("Document sources must be bytes.")
    if sum(len(item.content) for item in sources) > MAX_CORPUS_BYTES:
        raise SearchError("Combined document bytes exceed the 4 MiB limit.")
    docs = []
    characters = passages = 0
    seen = set()
    for source in sources:
        doc = ingest_document(source.content, filename=source.filename)
        identity = (doc.format, doc.sha256)
        if identity in seen:
            raise SearchError("Duplicate source bytes in the same format.")
        seen.add(identity)
        characters += doc.indexed_characters
        passages += len(doc.passages)
        if characters > MAX_CORPUS_CHARACTERS or passages > MAX_CORPUS_PASSAGES:
            raise SearchError("Combined extracted content exceeds corpus limits.")
        docs.append(doc)

    matches = []
    if terms:
        for slot, doc in enumerate(docs, 1):
            for passage in doc.passages:
                words = _WORD.findall(passage.text.casefold())
                if terms.issubset(words):
                    matches.append((len(words), slot, passage.sequence, doc, passage))
    best = sorted(matches, key=lambda row: row[:3])[:limit]
    return {
        "schema": "noticebridge-lexical-evidence-v1",
        "status": "excerpts" if best else "abstain",
        "reason": None if best else ("no_full_term_match" if terms else "no_search_terms"),
        "sources": [
            {
                "source_slot": slot, "filename": doc.filename, "sha256": doc.sha256,
                "format": doc.format, "warnings": doc.warnings,
            }
            for slot, doc in enumerate(docs, 1)
        ],
        "citations": [_citation(slot, doc, passage) for _, slot, _, doc, passage in best],
        "limitations": [
            "Exact lexical passages only; no generated answer, entailment or conflict check.",
            "No evidence outside the explicit sources or unsupported document regions.",
        ],
    }


def _same_json(expected: object, supplied: object) -> bool:
    # JSON numbers and booleans compare equal in Python; never coerce evidence.
    if type(expected) is not type(supplied):
        return False
    if isinstance(expected, dict):
        return expected.keys() == supplied.keys() and all(
            _same_json(value, supplied[key]) for key, value in expected.items()
        )
    return expected == supplied


def replay_citation(sources: tuple[CorpusSource, ...], citation: object) -> bool:
    """Recreate exactly one versioned citation from its slot's original bytes.

    This validates provenance only, not the answer, source authority, retrieval
    order, other source slots, or the complete original search request.
    """
    if type(citation) is not dict or citation.get("schema") != CITATION_SCHEMA:
        return False
    slot = citation.get("source_slot")
    evidence_id = citation.get("evidence_id")
    fingerprint = citation.get("sha256")
    if (
        type(slot) is not int
        or not 1 <= slot <= len(sources) <= MAX_DOCUMENTS
        or type(evidence_id) is not str
        or len(evidence_id) > 128
        or type(fingerprint) is not str
        or len(fingerprint) != 64
    ):
        return False
    source = sources[slot - 1]
    try:
        doc = ingest_document(
            source.content, filename=source.filename, expected_sha256=fingerprint
        )
    except IngestionError:
        return False
    return any(
        passage.evidence_id == evidence_id
        and _same_json(_citation(slot, doc, passage), citation)
        for passage in doc.passages
    )


def _unique_json_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise SearchError("Citation JSON contains a duplicate key.")
        result[key] = value
    return result


def _read_citation(path: Path) -> object:
    if not stat.S_ISREG(path.stat().st_mode):
        raise SearchError("Citation must be a regular JSON file.")
    with path.open("rb") as file:
        data = file.read(MAX_CITATION_BYTES + 1)
    if len(data) > MAX_CITATION_BYTES:
        raise SearchError("Citation JSON exceeds 64 KiB.")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_json_keys)
    except (ValueError, RecursionError):
        raise SearchError("Citation must be unambiguous UTF-8 JSON.") from None


def _read_sources(paths: list[Path]) -> tuple[CorpusSource, ...]:
    if not 1 <= len(paths) <= MAX_DOCUMENTS:
        raise SearchError("Supply between one and eight explicit documents.")
    sources = []
    remaining = MAX_CORPUS_BYTES
    for path in paths:
        # The scope is the user's explicit local files; do not enumerate a directory.
        if not stat.S_ISREG(path.stat().st_mode):
            raise SearchError("Each source must be a regular local file.")
        cap = min(remaining, MAX_SOURCE_BYTES)
        with path.open("rb") as file:
            content = file.read(cap + 1)
        if not 0 < len(content) <= cap:
            raise SearchError("Source is empty or exceeds a byte limit.")
        remaining -= len(content)
        sources.append(CorpusSource(path.name, content))
    return tuple(sources)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--question")
    mode.add_argument("--verify-citation", type=Path)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("sources", nargs="+", type=Path)
    args = parser.parse_args(argv)
    try:
        sources = _read_sources(args.sources)
        if args.verify_citation is not None:
            verified = replay_citation(sources, _read_citation(args.verify_citation))
            print(json.dumps({"schema": CITATION_SCHEMA, "verified": verified}, sort_keys=True))
            return 0 if verified else 1
        result = search_corpus(sources, args.question, limit=args.limit)
    except (SearchError, IngestionError) as exc:
        parser.exit(2, f"noticebridge: {exc}\n")
    except OSError:
        parser.exit(2, "noticebridge: could not read an explicit source.\n")
    json.dump(result, sys.stdout, ensure_ascii=True, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
