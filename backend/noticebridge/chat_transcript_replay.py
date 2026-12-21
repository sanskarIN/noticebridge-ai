"""Independent, report-bound inspection of an exported browser chat transcript.

An imported answer can be hand edited. This module does NOT trust any answer
wording, and cannot prove whether a sentence is true. It checks every cited
quotation and coordinate against evidence actually present in the referenced
comparison report. It records unverifiable or omitted references for human
review and produces a bounded quote-free audit output.

All source text remains local. No model, external service, web access, or PDF
parser is used by this layer. A replay here means *citation consistency*, not
successful evaluation of the original question-answering algorithm, and not
reproducibility of the comparison from its original PDF bytes.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Literal

from .review_wire import ReviewWireError, strict_json

MAX_TRANSCRIPT_BYTES = 256 * 1024
MAX_EXCHANGES = 20
MAX_QUESTION_CHARS = 500
MAX_ANSWER_CHARS = 8000
MAX_PARAGRAPHS = 16
MAX_BULLETS = 32
MAX_CITATIONS = 12
MAX_IDS = 50
MAX_REPORT_FINDINGS = 4000
MAX_TEXT_BYTES = 9000
MAX_BROWSER_DISPLAY_QUOTE = 800
# ECMAScript \s, not Python \s (which includes additional control characters
# and excludes the byte-order mark).
_BROWSER_SPACE = re.compile(
    r"[\x09-\x0d\x20\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+"
)
SUPPORTED_KINDS = frozenset(
    {
        "overview",
        "review",
        "findings",
        "coverage",
        "authority",
        "help",
        "no_evidence",
    }
)
SUPPORTED_CERTAINTY = frozenset({"report_finding", "limited", "not_found"})
REQUIRED_LIMITATIONS = (
    "Extractive questions over comparison findings only; not a full PDF QA transcript.",
    "No official authority or issuer authentication was independently established.",
    "Do not treat unverified text, OCR or semantic suggestions as instructions.",
)
ROOT = {"schema_version", "source", "report_fingerprint", "documents", "limitations", "exchanges"}
DOC = {"role", "sha256", "filename"}
EXCHANGE = {"question", "answer"}
ANSWER = {
    "kind",
    "certainty",
    "heading",
    "paragraphs",
    "bullets",
    "finding_ids",
    "limitation",
    "citations",
}
CITATION = {
    "finding_id",
    "document_id",
    "filename",
    "page",
    "text",
    "extraction_method",
    "bbox",
    "page_width",
    "page_height",
    "page_rotation",
}
HASH = re.compile(r"^[a-f0-9]{64}$", re.ASCII)
FINDING_ID = re.compile(r"^(?:f|ai)[0-9]{1,7}$", re.ASCII)


class TranscriptReplayError(ValueError):
    """An unsupported transcript was rejected without revealing source text."""


@dataclass(frozen=True)
class CitationFinding:
    exchange_index: int
    citation_index: int
    finding_id: str
    source_role: str
    page: int
    quote_sha256: str
    citation_result: Literal[
        "exact_report_citation",
        "report_excerpt_citation",
        "unknown_report_finding",
        "citation_not_in_finding",
        "unsupported_citation",
    ]
    source_evidence_authenticated: bool = False
    notice_issuer_verified: bool = False


@dataclass(frozen=True)
class ExchangeFinding:
    exchange_index: int
    question_sha256: str
    kind: str
    certainty: str
    citation_count: int
    exact_citation_count: int
    report_excerpt_citation_count: int
    unsupported_citation_count: int
    unrecognized_finding_ids: tuple[str, ...]
    answer_text_independently_validated: bool = False
    notice_issuer_verified: bool = False


def _safe_string(value: object, label: str, limit: int, *, allow_empty: bool = False) -> str:
    if type(value) is not str or len(value) > limit or (not allow_empty and not value.strip()):
        raise TranscriptReplayError(f"Invalid {label} text length")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise TranscriptReplayError(f"Unsupported {label} text controls")
    return value


def _strict_list(value: object, label: str, limit: int) -> list:
    if type(value) is not list or len(value) > limit:
        raise TranscriptReplayError(f"Invalid {label} collection")
    return value


def _exact(value: object, expected: set[str], label: str) -> dict:
    if type(value) is not dict or value.keys() != expected:
        raise TranscriptReplayError(f"Unsupported {label} fields")
    return value


def _float(value: object, label: str, *, positive: bool = False) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise TranscriptReplayError(f"Invalid {label} numeric value")
    if positive and value <= 0:
        raise TranscriptReplayError(f"Invalid {label} positive dimension")
    return float(value)


def _bbox(value: object) -> tuple[float, float, float, float]:
    data = _strict_list(value, "PDF geometry", 4)
    if len(data) != 4:
        raise TranscriptReplayError("Source bounding box must have four points")
    result = tuple(_float(number, "PDF source coordinate") for number in data)
    if result[0] >= result[2] or result[1] >= result[3]:
        raise TranscriptReplayError("Invalid source geometry ordering")
    return result


def _field(obj: Any, name: str, default: object = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _documents(report: Any) -> tuple[Any, Any]:
    docs = _field(report, "documents")
    if (
        type(docs) is not list
        or len(docs) != 2
        or [_field(doc, "id") for doc in docs] != ["original", "revised"]
    ):
        raise TranscriptReplayError("Comparison source roles are unavailable")
    for doc in docs:
        fingerprint = _field(doc, "sha256")
        if type(fingerprint) is not str or not HASH.fullmatch(fingerprint):
            raise TranscriptReplayError("Comparison PDF fingerprint is invalid")
        _safe_string(_field(doc, "filename"), "report source filename", 200)
        pages = _field(doc, "page_count")
        if type(pages) is not int or not 1 <= pages <= 80:
            raise TranscriptReplayError("Comparison source page count is invalid")
    return docs[0], docs[1]


def _report_findings(report: Any) -> dict[str, Any]:
    items = _field(report, "findings")
    if type(items) is not list or len(items) > MAX_REPORT_FINDINGS:
        raise TranscriptReplayError("Comparison contains an unsupported number of findings")
    result = {}
    for finding in items:
        identity = _field(finding, "id")
        if type(identity) is not str or not FINDING_ID.fullmatch(identity) or identity in result:
            raise TranscriptReplayError("Comparison finding identifiers are inconsistent")
        result[identity] = finding
    return result


def _fingerprint(documents: tuple[Any, Any]) -> str:
    return "|".join(f"{_field(doc, 'id')}:{_field(doc, 'sha256')}" for doc in documents)


def _matching_source_location(evidence: Any, citation: dict) -> bool:
    if evidence is None:
        return False
    return (
        _field(evidence, "document_id") == citation["document_id"]
        and _field(evidence, "filename") == citation["filename"]
        and _field(evidence, "page") == citation["page"]
        and _field(evidence, "extraction_method") == citation["extraction_method"]
        and isinstance(_field(evidence, "bbox"), (list, tuple))
        and list(_field(evidence, "bbox")) == citation["bbox"]
        and _field(evidence, "page_width") == citation["page_width"]
        and _field(evidence, "page_height") == citation["page_height"]
        and _field(evidence, "page_rotation") == citation["page_rotation"]
    )


def _browser_excerpt(text: str) -> str:
    """Replay the version-one browser's exported display text, not arbitrary prefixes."""
    flat = _BROWSER_SPACE.sub(" ", text).strip(" ")
    utf16_length = len(flat) + sum(ord(char) > 0xFFFF for char in flat)
    if utf16_length <= MAX_BROWSER_DISPLAY_QUOTE:
        return flat
    return flat[: MAX_BROWSER_DISPLAY_QUOTE - 1].rstrip(" ") + "."


def _normalize_citation(value: object, documents: tuple[Any, Any]) -> dict:
    row = _exact(value, CITATION, "chat source citation")
    source = _safe_string(row["finding_id"], "finding reference", 50)
    if not FINDING_ID.fullmatch(source):
        raise TranscriptReplayError("Invalid citation finding identifier")
    role = row["document_id"]
    if type(role) is not str or role not in ("original", "revised"):
        raise TranscriptReplayError("Citation source role was altered")
    filename = _safe_string(row["filename"], "citation filename", 200)
    expected = documents[0] if role == "original" else documents[1]
    if filename != _field(expected, "filename"):
        raise TranscriptReplayError("Citation filename differs from the source report")
    page = row["page"]
    if type(page) is not int or not 1 <= page <= _field(expected, "page_count"):
        raise TranscriptReplayError("Citation page is outside source document")
    text = _safe_string(row["text"], "source quotation", 8000)
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise TranscriptReplayError("Source quotation exceeds review byte budget")
    if row["extraction_method"] not in ("native", "ocr"):
        raise TranscriptReplayError("Unsupported evidence extraction method")
    bbox = _bbox(row["bbox"])
    width = _float(row["page_width"], "PDF page width", positive=True)
    height = _float(row["page_height"], "PDF page height", positive=True)
    rotation = row["page_rotation"]
    if type(rotation) is not int or rotation not in (0, 90, 180, 270):
        raise TranscriptReplayError("Source PDF rotation is invalid")
    bound_x = width if rotation % 180 == 0 else height
    bound_y = height if rotation % 180 == 0 else width
    if bbox[0] < -2 or bbox[1] < -2 or bbox[2] > bound_x + 2 or bbox[3] > bound_y + 2:
        raise TranscriptReplayError("Citation source coordinates exceed the PDF page")
    return row


def _parse_root(value: object, report: Any) -> tuple[dict, tuple[Any, Any]]:
    source = _exact(value, ROOT, "chat transcript")
    if (
        source["schema_version"] != 1
        or type(source["schema_version"]) is not int
        or source["source"] != "noticebridge-report-only-local-chat"
    ):
        raise TranscriptReplayError("Unsupported chat export protocol")
    documents = _documents(report)
    if source["report_fingerprint"] != _fingerprint(documents):
        raise TranscriptReplayError("Chat source fingerprints do not match the report")
    remote_docs = _strict_list(source["documents"], "chat source documents", 2)
    if len(remote_docs) != 2:
        raise TranscriptReplayError("Chat export must identify exactly two source PDFs")
    for left, right, role in zip(remote_docs, documents, ("original", "revised"), strict=True):
        value = _exact(left, DOC, "chat document metadata")
        if (
            value["role"] != role
            or value["sha256"] != _field(right, "sha256")
            or value["filename"] != _field(right, "filename")
        ):
            raise TranscriptReplayError("Chat source document metadata was modified")
    limitations = _strict_list(source["limitations"], "chat limitations", 8)
    if tuple(limitations) != REQUIRED_LIMITATIONS:
        raise TranscriptReplayError("Required chat uncertainty and authority notices were removed")
    return source, documents


def check_chat_transcript(
    transcript: bytes | dict, report: Any, *, maximum_exchanges: int = MAX_EXCHANGES
) -> dict:
    """Verify cited *report* evidence; never certify the answer text or issuer."""
    if type(maximum_exchanges) is not int or not 1 <= maximum_exchanges <= MAX_EXCHANGES:
        raise TranscriptReplayError("Invalid chat evaluation budget")
    if type(transcript) is bytes:
        try:
            value = strict_json(transcript, limit=MAX_TRANSCRIPT_BYTES)
        except ReviewWireError as exc:
            raise TranscriptReplayError("Chat transcript JSON is invalid or too large") from exc
    elif type(transcript) is dict:
        value = transcript
    else:
        raise TranscriptReplayError("Chat transcript must be JSON data")
    source, docs = _parse_root(value, report)
    findings = _report_findings(report)
    exchanges = _strict_list(source["exchanges"], "chat exchanges", maximum_exchanges)
    if not exchanges:
        raise TranscriptReplayError("Chat transcript must include a question")
    all_citations: list[CitationFinding] = []
    rows: list[ExchangeFinding] = []
    totals = {
        "exact_report_citation": 0,
        "report_excerpt_citation": 0,
        "unknown_report_finding": 0,
        "citation_not_in_finding": 0,
        "unsupported_citation": 0,
    }
    total_question_chars = 0
    for exchange_index, payload in enumerate(exchanges, 1):
        exchange = _exact(payload, EXCHANGE, "chat exchange")
        question = _safe_string(exchange["question"], "chat question", MAX_QUESTION_CHARS)
        total_question_chars += len(question)
        if total_question_chars > MAX_EXCHANGES * MAX_QUESTION_CHARS:
            raise TranscriptReplayError("Chat questions exceed the transcript byte budget")
        answer = _exact(exchange["answer"], ANSWER, "chat answer")
        if (
            type(answer["kind"]) is not str
            or answer["kind"] not in SUPPORTED_KINDS
            or type(answer["certainty"]) is not str
            or answer["certainty"] not in SUPPORTED_CERTAINTY
        ):
            raise TranscriptReplayError("Unsupported chat answer category")
        _safe_string(answer["heading"], "chat answer heading", 300)
        _safe_string(answer["limitation"], "chat source limitation", 1200)
        paragraphs = _strict_list(answer["paragraphs"], "answer paragraphs", MAX_PARAGRAPHS)
        bullets = _strict_list(answer["bullets"], "answer bullets", MAX_BULLETS)
        for text in paragraphs + bullets:
            _safe_string(text, "answer sentence", MAX_ANSWER_CHARS)
        ids = _strict_list(answer["finding_ids"], "answer finding IDs", MAX_IDS)
        if any(type(item) is not str or not FINDING_ID.fullmatch(item) for item in ids):
            raise TranscriptReplayError("Unsupported chat finding identifier")
        if len(set(ids)) != len(ids):
            raise TranscriptReplayError("Duplicate finding ID within one chat answer")
        citations = _strict_list(answer["citations"], "answer source citations", MAX_CITATIONS)
        unsupported_ids = tuple(identity for identity in ids if identity not in findings)
        distinct_citations = set()
        exact_count = 0
        excerpt_count = 0
        for number, raw in enumerate(citations, 1):
            citation = _normalize_citation(raw, docs)
            key = (
                citation["finding_id"],
                citation["document_id"],
                citation["page"],
                citation["text"],
                tuple(citation["bbox"]),
            )
            if key in distinct_citations:
                raise TranscriptReplayError("Duplicate source citation in one chat exchange")
            distinct_citations.add(key)
            finding = findings.get(citation["finding_id"])
            if finding is None:
                status = "unknown_report_finding"
            else:
                evidence = [
                    _field(finding, "original"),
                    _field(finding, "revised"),
                    *(_field(finding, "supporting_evidence", []) or []),
                ]
                source_texts = [
                    text for item in evidence
                    if _matching_source_location(item, citation)
                    and isinstance(text := _field(item, "text"), str)
                ]
                if citation["text"] in source_texts:
                    status = "exact_report_citation"
                elif any(_browser_excerpt(text) == citation["text"] for text in source_texts):
                    status = "report_excerpt_citation"
                else:
                    status = "citation_not_in_finding"
            totals[status] += 1
            if status == "exact_report_citation":
                exact_count += 1
            elif status == "report_excerpt_citation":
                excerpt_count += 1
            all_citations.append(
                CitationFinding(
                    exchange_index=exchange_index,
                    citation_index=number,
                    finding_id=citation["finding_id"],
                    source_role=citation["document_id"],
                    page=citation["page"],
                    quote_sha256=hashlib.sha256(citation["text"].encode("utf-8")).hexdigest(),
                    citation_result=status,
                )
            )
        rows.append(
            ExchangeFinding(
                exchange_index=exchange_index,
                question_sha256=hashlib.sha256(question.encode("utf-8")).hexdigest(),
                kind=answer["kind"],
                certainty=answer["certainty"],
                citation_count=len(citations),
                exact_citation_count=exact_count,
                report_excerpt_citation_count=excerpt_count,
                unsupported_citation_count=len(citations) - exact_count - excerpt_count,
                unrecognized_finding_ids=unsupported_ids,
            )
        )
    unsupported = (
        len(all_citations) - totals["exact_report_citation"] - totals["report_excerpt_citation"]
    )
    return {
        "kind": "noticebridge-private-chat-citation-audit",
        "schema_version": 1,
        "source_fingerprints": {_field(doc, "id"): _field(doc, "sha256") for doc in docs},
        "transcript_sha256": hashlib.sha256(
            transcript
            if type(transcript) is bytes
            else json.dumps(
                transcript, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest(),
        "exchange_count": len(rows),
        "citation_count": len(all_citations),
        "exact_report_citation_count": totals["exact_report_citation"],
        "report_excerpt_citation_count": totals["report_excerpt_citation"],
        "unsupported_citation_count": unsupported,
        "unrecognized_finding_id_count": sum(len(row.unrecognized_finding_ids) for row in rows),
        "citation_status_counts": totals,
        "exchanges": [asdict(row) for row in rows],
        "citations": [asdict(row) for row in all_citations],
        "citation_matches_independent_pdf_bytes": False,
        "answer_text_independently_validated": False,
        "issuer_authenticated": False,
        "release_approved": False,
        "limitations": [
            "Citation equality is checked against the saved comparison "
            "report, not independently against PDF bytes.",
            "Imported answer text is untrusted and is not regenerated by this audit.",
            "Matching quoted text does not establish whether a "
            "notice is official, complete or current.",
            "OCR passages, text omissions and multi-revision "
            "requirements need human PDF inspection.",
        ],
    }


def transcript_summary(value: dict) -> dict:
    """Create a quote-free machine-readable terminal status with no questions."""
    if type(value) is not dict or value.get("kind") != "noticebridge-private-chat-citation-audit":
        raise TranscriptReplayError("Source audit cannot be summarized")
    return {
        "kind": "noticebridge-chat-citation-summary",
        "source_fingerprints": dict(value["source_fingerprints"]),
        "exchange_count": value["exchange_count"],
        "citation_count": value["citation_count"],
        "exact_report_citations": value["exact_report_citation_count"],
        "report_excerpt_citations": value.get("report_excerpt_citation_count", 0),
        "unsupported_citations": value["unsupported_citation_count"],
        "unrecognized_finding_ids": value["unrecognized_finding_id_count"],
        "answer_text_independently_validated": False,
        "issuer_authenticated": False,
        "release_approved": False,
    }
