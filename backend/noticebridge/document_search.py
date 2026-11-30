"""Deterministic, offline text search over byte-matched NoticeBridge PDFs.

Unlike report Q&A, this component can retrieve *unchanged* PDF passages. Its
result is a list of quoted, role/page-located search hits, not a synthesized
answer or a claim that a requirement changed, applies, or has official force.

PDF parsing belongs inside the disposable search-worker process. Public callers
must not invoke ``extract_document`` on untrusted uploads in a web process.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Literal

import pymupdf

DocumentRole = Literal["original", "revised"]
SearchStatus = Literal["matches", "no_evidence", "limited"]

MAX_SOURCE_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_PAGES = 80
MAX_PAGE_LINES = 10000
MAX_PAGE_CHARS = 80000
MAX_DOCUMENT_CHARS = 1_000_000
MAX_INDEX_PASSAGES = 12000
MAX_PASSAGE_CHARS = 480
MAX_INDEX_TOKENS = 250000
MAX_QUERY_CHARS = 500
MAX_QUERIES = 20
MAX_HITS = 8
MAX_PAGE_HITS = 3
MAX_HIT_LENGTH = 480
MAX_TOKEN_CHARS = 60
MAX_QUERY_TOKENS = 40
MAX_WINDOW_LINES = 3

WORDS = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)
SPACE = re.compile(r"\s+")
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "give",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "of",
        "on",
        "or",
        "please",
        "show",
        "that",
        "the",
        "their",
        "there",
        "these",
        "this",
        "to",
        "us",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
        "document",
        "pdf",
        "notice",
        "source",
        "text",
        "page",
        "pages",
        "information",
        "about",
        "tell",
        "according",
        "find",
        "original",
        "updated",
        "revised",
        "old",
        "new",
        "compare",
        "versus",
        "vs",
    }
)
ALIASES = {
    "application": "apply",
    "applications": "apply",
    "applying": "apply",
    "registration": "register",
    "registrations": "register",
    "registered": "register",
    "deadlines": "deadline",
    "dates": "date",
    "timings": "time",
    "payments": "fee",
    "payment": "fee",
    "charges": "fee",
    "charged": "fee",
    "fees": "fee",
    "costs": "fee",
    "examinations": "examination",
    "exams": "examination",
    "students": "student",
    "candidates": "candidate",
    "applicants": "applicant",
    "eligible": "eligibility",
    "requirements": "requirement",
    "instructions": "instruction",
    "documents": "document",
    "forms": "form",
    "submission": "submit",
    "submissions": "submit",
    "dates": "date",
    "extensions": "extension",
}


class DocumentSearchError(ValueError):
    """Safe error without names, excerpts, paths, or raw PDF parser details."""


@dataclass(frozen=True)
class SourceLine:
    text: str
    page: int
    order: int
    x: float
    y: float


@dataclass(frozen=True)
class TextPassage:
    document_id: DocumentRole
    filename: str
    page: int
    text: str
    start_line: int
    end_line: int
    sequence: int
    extraction_method: Literal["native_text_layer"] = "native_text_layer"


@dataclass(frozen=True)
class SourceDocument:
    document_id: DocumentRole
    filename: str
    sha256: str
    page_count: int
    passages: tuple[TextPassage, ...]
    pages_without_text: tuple[int, ...]
    truncated_pages: tuple[int, ...]
    indexed_characters: int
    indexed_tokens: int
    index_limited: bool


@dataclass(frozen=True)
class SearchHit:
    document_id: DocumentRole
    filename: str
    page: int
    text: str
    score: float
    extraction_method: Literal["native_text_layer"]
    passage_sequence: int
    query_matches: tuple[str, ...]


@dataclass(frozen=True)
class SearchAnswer:
    question: str
    status: SearchStatus
    hits: tuple[SearchHit, ...]
    searched_pages: int
    indexed_passages: int
    uncovered_pages: dict[str, list[int]]
    truncated_pages: dict[str, list[int]]
    matching_roles: tuple[str, ...]
    authority_verified: bool
    comparison_verified: bool
    warnings: tuple[str, ...]
    limitation: str

    def to_dict(self, *, with_quotes: bool = True) -> dict[str, Any]:
        """Return a bounded, JSON-compatible result, optionally without source text."""
        result = asdict(self)
        if not with_quotes:
            result["question"] = None
            for hit in result["hits"]:
                hit["text"] = None
                hit["filename"] = None
                hit["query_matches"] = []
        return result


@dataclass(frozen=True)
class SearchIndex:
    documents: tuple[SourceDocument, SourceDocument]
    passages: tuple[TextPassage, ...]
    per_passage_tokens: tuple[frozenset[str], ...]
    frequencies: dict[str, int]
    total_pages: int
    limited: bool


def _role(value: str) -> DocumentRole:
    if value not in ("original", "revised"):
        raise DocumentSearchError("Unknown source PDF role.")
    return value  # type: ignore[return-value]


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _tokenize(value: str, *, limit: int = MAX_QUERY_TOKENS) -> tuple[str, ...]:
    tokens = []
    seen = set()
    for match in WORDS.finditer(_normalize(value)):
        token = match.group(0)
        if len(token) > MAX_TOKEN_CHARS:
            continue
        token = ALIASES.get(token, token)
        if token in STOPWORDS or len(token) < 2 or token in seen:
            continue
        tokens.append(token)
        seen.add(token)
        if len(tokens) >= limit:
            break
    return tuple(tokens)


def _clean_span(text: str) -> str:
    # Keep quotes as source data, not rendered HTML. Never execute PDF contents.
    filtered = "".join(
        char for char in text if unicodedata.category(char) not in ("Cc", "Cf") or char in "\t\n"
    )
    return SPACE.sub(" ", filtered).strip()


def _read_page_lines(page: pymupdf.Page) -> tuple[list[SourceLine], bool]:
    """Read only native text, bounding the normalized extraction payload.

    The upstream PyMuPDF allocation itself is not a memory quota: the caller
    must run this operation in the existing-style disposable subprocess.
    """
    try:
        dictionary = page.get_text(
            "dict",
            flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES,
            sort=True,
        )
    except (ValueError, RuntimeError, OSError) as exc:
        raise DocumentSearchError("Could not read the PDF text layer.") from exc
    result = []
    total = 0
    truncated = False
    for block in dictionary.get("blocks", []):
        if block.get("type") != 0:
            continue
        for raw_line in block.get("lines", []):
            spans = raw_line.get("spans", [])
            text = _clean_span(
                " ".join(
                    span.get("text", "") for span in spans if isinstance(span.get("text"), str)
                )
            )
            if not text:
                continue
            if len(result) >= MAX_PAGE_LINES or total + len(text) > MAX_PAGE_CHARS:
                truncated = True
                break
            box = raw_line.get("bbox") or (0, 0, 0, 0)
            if len(box) != 4 or not all(
                isinstance(n, (int, float)) and math.isfinite(n) for n in box
            ):
                continue
            result.append(
                SourceLine(
                    text=text,
                    page=page.number + 1,
                    order=len(result),
                    x=float(box[0]),
                    y=float(box[1]),
                )
            )
            total += len(text)
        if truncated:
            break
    return result, truncated


def _chunks(text: str, maximum: int = MAX_PASSAGE_CHARS) -> tuple[str, ...]:
    """Do not truncate a passage silently; index multiple local chunks instead."""
    if len(text) <= maximum:
        return (text,) if text else ()
    chunks = []
    rest = text
    while rest:
        if len(rest) <= maximum:
            chunks.append(rest)
            break
        boundary = rest.rfind(" ", maximum // 2, maximum + 1)
        if boundary < maximum // 2:
            boundary = maximum
        part = rest[:boundary].strip()
        if part:
            chunks.append(part)
        rest = rest[boundary:].strip()
        if len(chunks) > 150:
            break
    return tuple(chunks)


def _window_passages(
    lines: list[SourceLine],
    role: DocumentRole,
    filename: str,
    sequence: int,
) -> list[TextPassage]:
    """Avoid assembling passages across large visual column/row jumps."""
    results = []
    for index, first in enumerate(lines):
        picked = [first]
        for following in lines[index + 1 : index + MAX_WINDOW_LINES]:
            previous = picked[-1]
            if (
                following.page != previous.page
                or following.y < previous.y - 5
                or following.y - previous.y > 55
                or abs(following.x - previous.x) > 100
            ):
                break
            picked.append(following)
        quote = " ".join(part.text for part in picked)
        for piece in _chunks(quote):
            results.append(
                TextPassage(
                    document_id=role,
                    filename=filename,
                    page=first.page,
                    text=piece,
                    start_line=first.order,
                    end_line=picked[-1].order,
                    sequence=sequence + len(results),
                )
            )
    return results


def extract_document(
    source: bytes,
    *,
    role: str,
    sha256: str,
    filename: str,
    expected_pages: int,
) -> SourceDocument:
    """Extract bounded, native-only text from an exact source-fingerprint match.

    No OCR, network access, external models, issuer attestation or persisted
    source content occurs. The input may be sensitive and never goes in errors.
    """
    checked_role = _role(role)
    if type(source) is not bytes or not 0 < len(source) <= MAX_SOURCE_BYTES:
        raise DocumentSearchError("Each source PDF must be nonempty and at most 10 MiB.")
    if type(sha256) is not str or len(sha256) != 64 or hashlib.sha256(source).hexdigest() != sha256:
        raise DocumentSearchError("Source PDF fingerprint does not match the saved report.")
    if type(filename) is not str or not 0 < len(filename) <= 200:
        raise DocumentSearchError("Saved PDF display name is invalid.")
    if type(expected_pages) is not int or not 1 <= expected_pages <= MAX_DOCUMENT_PAGES:
        raise DocumentSearchError("Saved PDF page count is not supported.")
    if not source.lstrip().startswith(b"%PDF-"):
        raise DocumentSearchError("The selected source is not a recognized PDF.")
    try:
        pdf = pymupdf.open(stream=source, filetype="pdf")
    except (ValueError, RuntimeError, OSError) as exc:
        raise DocumentSearchError("Could not open source PDF text layers.") from exc
    indexed = []
    uncovered = []
    truncated_pages = []
    characters = 0
    tokens = 0
    limited = False
    try:
        if pdf.needs_pass:
            raise DocumentSearchError("Password-protected PDFs are unsupported.")
        if len(pdf) != expected_pages:
            raise DocumentSearchError("PDF page count differs from the saved comparison.")
        for page in pdf:
            page_num = page.number + 1
            if len(indexed) >= MAX_INDEX_PASSAGES or characters >= MAX_DOCUMENT_CHARS:
                limited = True
                truncated_pages.append(page_num)
                continue
            lines, truncated = _read_page_lines(page)
            if not lines:
                uncovered.append(page_num)
                if truncated:
                    truncated_pages.append(page_num)
                continue
            if truncated:
                truncated_pages.append(page_num)
            passages = _window_passages(lines, checked_role, filename, len(indexed))
            for passage in passages:
                passage_tokens = len(_tokenize(passage.text, limit=MAX_QUERY_TOKENS))
                if (
                    len(indexed) >= MAX_INDEX_PASSAGES
                    or tokens + passage_tokens > MAX_INDEX_TOKENS
                    or characters + len(passage.text) > MAX_DOCUMENT_CHARS
                ):
                    limited = True
                    if page_num not in truncated_pages:
                        truncated_pages.append(page_num)
                    break
                indexed.append(passage)
                characters += len(passage.text)
                tokens += passage_tokens
    finally:
        pdf.close()
    return SourceDocument(
        document_id=checked_role,
        filename=filename,
        sha256=sha256,
        page_count=expected_pages,
        passages=tuple(indexed),
        pages_without_text=tuple(uncovered),
        truncated_pages=tuple(truncated_pages),
        indexed_characters=characters,
        indexed_tokens=tokens,
        index_limited=limited,
    )


def build_index(original: SourceDocument, revised: SourceDocument) -> SearchIndex:
    if original.document_id != "original" or revised.document_id != "revised":
        raise DocumentSearchError("Both source roles must be present in the expected order.")
    passages = original.passages + revised.passages
    frequencies: Counter[str] = Counter()
    tokens = []
    for passage in passages:
        words = frozenset(_tokenize(passage.text, limit=MAX_QUERY_TOKENS))
        tokens.append(words)
        frequencies.update(words)
    return SearchIndex(
        documents=(original, revised),
        passages=passages,
        per_passage_tokens=tuple(tokens),
        frequencies=dict(frequencies),
        total_pages=original.page_count + revised.page_count,
        limited=original.index_limited or revised.index_limited,
    )


def _requested_roles(question: str) -> tuple[DocumentRole, ...]:
    text = _normalize(question)
    if re.search(r"\b(compare|comparison|between|both|versus|vs|difference|changed)\b", text):
        return ("original", "revised")
    old = bool(re.search(r"\b(original|before|earlier|old|previous)\b", text))
    new = bool(re.search(r"\b(revised|updated|after|new|latest)\b", text))
    if old and not new:
        return ("original",)
    if new and not old:
        return ("revised",)
    return ("original", "revised")


def _score_passage(
    passage: TextPassage,
    words: frozenset[str],
    query: tuple[str, ...],
    frequencies: dict[str, int],
    corpus_size: int,
) -> tuple[float, tuple[str, ...]]:
    common = tuple(token for token in query if token in words)
    if not common:
        return 0, ()
    total_weight = 0.0
    for token in common:
        idf = math.log((1 + corpus_size) / (1 + frequencies[token])) + 1
        total_weight += idf
    overlap = len(common) / len(query)
    focus = len(common) / max(1, min(20, len(words)))
    repeated_source = min(0.22, len(common) / 25)
    score = total_weight * (1.0 + overlap + focus + repeated_source)
    # Boost passages with a coherent multi-term answer, without inferring
    # that all words must appear in a single printed sentence.
    if len(query) > 1 and len(common) >= 2:
        score *= 1.20
    return score, common


def _warning_messages(index: SearchIndex) -> list[str]:
    warnings = []
    if any(document.pages_without_text for document in index.documents):
        warnings.append(
            "At least one source page has no embedded text. Native text search cannot inspect "
            "scanned or otherwise unreadable passages."
        )
    if any(document.truncated_pages for document in index.documents):
        warnings.append(
            "The source text index skipped some PDF text due to bounded extraction limits. "
            "Absence of a matching excerpt is inconclusive."
        )
    if index.limited:
        warnings.append("The total index limit was reached; some passages were not searched.")
    return warnings


def search_documents(
    index: SearchIndex,
    question: str,
    *,
    max_hits: int = MAX_HITS,
) -> SearchAnswer:
    if type(question) is not str or not question.strip() or len(question) > MAX_QUERY_CHARS:
        raise DocumentSearchError("The question must contain 1 to 500 characters.")
    if type(max_hits) is not int or not 1 <= max_hits <= MAX_HITS:
        raise DocumentSearchError("Search returns between 1 and 8 source excerpts.")
    query = _tokenize(question)
    roles = _requested_roles(question)
    candidates = []
    if query:
        for index_no, passage in enumerate(index.passages):
            if passage.document_id not in roles:
                continue
            score, shared = _score_passage(
                passage,
                index.per_passage_tokens[index_no],
                query,
                index.frequencies,
                len(index.passages),
            )
            # Two-topic queries must match at least two meaningful tokens, or
            # the sole distinctive token must carry strong source relevance.
            if score <= 0:
                continue
            if len(query) >= 3 and len(shared) == 1:
                continue
            candidates.append((score, index_no, passage, shared))
    candidates.sort(key=lambda row: (-row[0], row[1]))
    hits = []
    pages: Counter[tuple[str, int]] = Counter()
    roles_found: set[str] = set()
    # Cross-document comparisons reserve at least one slot for each matching
    # role (if such evidence exists), rather than allowing a long old PDF to
    # crowd all updated-notice results out of the response.
    selected: list[tuple[float, int, TextPassage, tuple[str, ...]]] = []
    if len(roles) > 1:
        for role in roles:
            for item in candidates:
                if item[2].document_id == role and item not in selected:
                    selected.append(item)
                    break
    for item in candidates:
        if len(selected) >= max_hits:
            break
        if item not in selected:
            selected.append(item)
    selected.sort(key=lambda row: (-row[0], row[1]))
    for score, _index, passage, shared in selected:
        if len(hits) >= max_hits:
            break
        page_key = (passage.document_id, passage.page)
        if pages[page_key] >= MAX_PAGE_HITS:
            continue
        pages[page_key] += 1
        roles_found.add(passage.document_id)
        hits.append(
            SearchHit(
                document_id=passage.document_id,
                filename=passage.filename,
                page=passage.page,
                text=passage.text[:MAX_HIT_LENGTH],
                score=round(score, 3),
                extraction_method="native_text_layer",
                passage_sequence=passage.sequence,
                query_matches=shared,
            )
        )
    warnings = _warning_messages(index)
    if len(roles) == 2 and hits and len(roles_found) != 2:
        warnings.append(
            "Only one PDF provided a matching source excerpt. This does not prove "
            "the other PDF lacks this requirement or that a change occurred."
        )
    if not query:
        warnings.append("The question contains no searchable source-specific terms.")
    if not hits:
        warnings.append(
            "No matching passage was retrieved. This does not prove the statement "
            "is absent from either PDF."
        )
    status: SearchStatus = "limited" if index.limited else "matches" if hits else "no_evidence"
    return SearchAnswer(
        question=question.strip(),
        status=status,
        hits=tuple(hits),
        searched_pages=index.total_pages,
        indexed_passages=len(index.passages),
        uncovered_pages={doc.document_id: list(doc.pages_without_text) for doc in index.documents},
        truncated_pages={doc.document_id: list(doc.truncated_pages) for doc in index.documents},
        matching_roles=tuple(role for role in roles if role in roles_found),
        authority_verified=False,
        comparison_verified=False,
        warnings=tuple(warnings),
        limitation=(
            "These are extracted PDF text excerpts, not an interpreted comparison or an "
            "issuer-authenticated official notice. Verify against the issuing organization."
        ),
    )


def search_pdf_pair(
    original: bytes,
    revised: bytes,
    *,
    original_sha256: str,
    revised_sha256: str,
    original_filename: str,
    revised_filename: str,
    original_pages: int,
    revised_pages: int,
    questions: list[str],
) -> list[SearchAnswer]:
    """Pure in-worker entry point; never use from a public HTTP request."""
    if type(questions) is not list or not 1 <= len(questions) <= MAX_QUERIES:
        raise DocumentSearchError("Provide between 1 and 20 search questions.")
    for question in questions:
        if type(question) is not str or not question.strip() or len(question) > MAX_QUERY_CHARS:
            raise DocumentSearchError("Each question must contain 1 to 500 characters.")
    first = extract_document(
        original,
        role="original",
        sha256=original_sha256,
        filename=original_filename,
        expected_pages=original_pages,
    )
    second = extract_document(
        revised,
        role="revised",
        sha256=revised_sha256,
        filename=revised_filename,
        expected_pages=revised_pages,
    )
    index = build_index(first, second)
    return [search_documents(index, question) for question in questions]
