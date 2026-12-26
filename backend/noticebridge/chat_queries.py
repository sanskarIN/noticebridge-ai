"""Conservative, offline question answering over a validated comparison report.

This module is independent of the browser's React runtime and local AI. A
comparison report contains the source passages selected by the comparison
algorithm, not all unchanged PDF text, and it cannot authenticate the issuer.
This module only returns existing fields and short quotations with source-page
references. It does not request a model, search the web, or infer new notices.

The calling CLI must validate the saved report with the existing replay schema.
No function here accepts a PDF path or executes text embedded in a PDF.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from .deadline_conditions import is_deadline_condition
from .facts import parse_clock, single_clock_token

if TYPE_CHECKING:
    from .models import ComparisonReport, Evidence, Finding

Status = Literal["report_match", "summary", "review", "no_evidence"]
Role = Literal["original", "revised"]

MAX_QUESTION_CHARS = 500
MAX_SOURCE_QUOTE = 640
MAX_FINDING_MATCHES = 8
MAX_SOURCE_CITATIONS = 12
MAX_REPORT_INDEX = 4000
MAX_CONTEXT_TOKENS = 20
MAX_RESULTS = 50
MAX_WORD_LENGTH = 80
MAX_QUERY_TERMS = 50
COUNT_QUERY_TOKENS = frozenset(
    {"many", "number", "count", "total", "case", "cases", "item", "items"}
)

STATUS_NAMES = {
    "confirmed_change": "Matched text difference",
    "possible_change": "Possible change requiring source review",
    "contradiction": "Potentially conflicting information",
    "missing_information": "Unmatched passage (not proof of cancellation)",
}
CATEGORY_NAMES = {
    "deadline": "deadline",
    "exam_date": "examination date",
    "correction_window": "correction window",
    "fee": "fee",
    "eligibility": "eligibility",
    "vacancy": "vacancy",
    "time": "time",
    "instruction": "instruction",
    "general": "general",
}
ALIASES: dict[str, str] = {}
for family in (
    ("deadline", "deadlines", "closing", "due", "duedate", "lastdate"),
    ("correction", "corrections", "rectification", "edit", "editing"),
    ("registration", "register", "registered", "registrations", "application", "applications"),
    ("exam", "examination", "exams", "examinations"),
    ("fee", "fees", "cost", "payment", "payments", "charges"),
    (
        "eligibility",
        "eligible",
        "qualification",
        "qualifications",
        "degree",
        "degrees",
        "diploma",
        "criteria",
    ),
    ("experience", "experienced"),
    ("vacancy", "vacancies", "post", "posts", "position", "positions"),
    ("time", "timing", "hour", "hours"),
    ("submission", "submit", "submitted"),
    ("revised", "updated", "amended", "amendment", "revision"),
    ("instruction", "instructions", "procedure", "directions"),
    ("date", "dates"),
):
    for alias in family:
        ALIASES[alias] = family[0]

STOP_WORDS = frozenset(
    "a an and are as at be both but can could did do does document documents "
    "earlier explain find finding findings for from has have how i in is it its "
    "me my new of on or our pdf pdfs please previous report revised show source "
    "the their this those to updated version what when where which who why with "
    "would you your notice notices change changed changes comparison compare "
    "difference differences information recorded give tell now then there was "
    "were should need need to that all more first next last original say said says "
    "summarize summary overview about them same one".split()
)
BROAD_WORDS = frozenset(
    {
        "deadline",
        "exam",
        "examination",
        "correction",
        "rectification",
        "fee",
        "eligibility",
        "qualification",
        "degree",
        "diploma",
        "experience",
        "vacancy",
        "instruction",
        "time",
        "date",
        "amount",
        "review",
        "possible",
        "confirmed",
        "missing",
        "unmatched",
        "statement",
        "contradiction",
        "conflicting",
        "authority",
        "original",
        "revised",
        # Generic phrasing must not become a required source topic merely
        # because the question uses extra words around a named requirement.
        "happen",
        "happened",
        "say",
        "said",
        "says",
        "vs",
        "versus",
        "total",
        "condition",
        "requirement",
        "rule",
        "rules",
        "much",
    }
)
BIDI_CONTROLS = frozenset(
    chr(point)
    for point in [
        0x200E,
        0x200F,
        *range(0x202A, 0x202F),
        *range(0x2066, 0x206A),
    ]
)


@dataclass(frozen=True)
class Query:
    original: str
    normalized: str
    tokens: tuple[str, ...]
    important: tuple[str, ...]
    specific: tuple[str, ...]
    category: str | None
    status: str | None
    focus: Literal["findings", "overview", "coverage", "authority", "review", "actions"]
    role: Role | None
    finding_id: str | None
    comparison: bool
    is_count: bool
    inherited_context: bool
    closing_time: bool = False


@dataclass(frozen=True)
class Citation:
    finding_id: str
    role: Role
    filename: str
    page: int
    quote: str
    extraction_method: str
    bbox: tuple[float, float, float, float]

    def to_json(self) -> dict[str, object]:
        return {
            "finding_id": self.finding_id,
            "document_id": self.role,
            "filename": self.filename,
            "page": self.page,
            "quote": self.quote,
            "extraction_method": self.extraction_method,
            "bbox": list(self.bbox),
        }


@dataclass
class Answer:
    status: Status
    title: str
    lines: list[str] = field(default_factory=list)
    bullets: list[str] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    finding_ids: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    examined: int = 0
    index_limited: bool = False

    def to_json(self, *, with_quotations: bool = True) -> dict[str, object]:
        citations = [item.to_json() for item in self.citations]
        if not with_quotations:
            # A quote-free CLI summary never returns source passages or user
            # question text. It retains only exact role/page/count metadata.
            for citation in citations:
                citation.pop("quote", None)
                citation.pop("bbox", None)
                citation.pop("filename", None)
        return {
            "status": self.status,
            "title": self.title,
            "lines": self.lines
            if with_quotations
            else ["Report-derived answer; inspect the private JSON export for quotations."],
            "bullets": self.bullets if with_quotations else [],
            "finding_ids": list(self.finding_ids),
            "citations": citations,
            "limitations": self.limitations,
            "examined": self.examined,
            "index_limited": self.index_limited,
            "authority_verified": False,
        }


VERIFY_NOTICE = (
    "Report text is not an independently authenticated official notice. "
    "Verify the cited PDF page, issuer and later amendments before acting."
)
NO_EVIDENCE_NOTICE = (
    "A missing finding does not prove the rule is absent. Comparisons omit "
    "many unchanged passages, and scanned pages may be unreadable."
)


def normalize(value: str) -> str:
    """Unicode-aware English-first normalization without executing source text."""
    value = unicodedata.normalize("NFKC", value).casefold()
    value = "".join(char for char in value if char not in BIDI_CONTROLS)
    return " ".join(
        "".join(
            char if (char.isalnum() or unicodedata.category(char).startswith("M")) else " "
            for char in value
        ).split()
    )


def tokens(value: str) -> tuple[str, ...]:
    result = []
    seen: set[str] = set()
    for word in normalize(value).split():
        if len(word) > MAX_WORD_LENGTH:
            continue
        token = ALIASES.get(word, word[:-1] if len(word) > 5 and word.endswith("s") else word)
        if token not in seen:
            result.append(token)
            seen.add(token)
    return tuple(result)


def _contains(text: str, phrase: str) -> bool:
    return f" {phrase} " in f" {text} "


def _has(text: str, phrases: tuple[str, ...]) -> bool:
    return any(_contains(text, phrase) for phrase in phrases)


def parse_query(question: str, *, preceding: str | None = None) -> Query:
    """Parse bounded user intent; never import text from an earlier answer."""
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= MAX_QUESTION_CHARS:
        raise ValueError(f"Question must contain 1 to {MAX_QUESTION_CHARS} characters")
    clean = normalize(question)
    words = tokens(clean)[:MAX_QUERY_TERMS]
    is_count = _has(clean, ("how many", "number of", "count of", "total findings"))
    important = tuple(
        word
        for word in words
        if word not in STOP_WORDS and not (is_count and word in COUNT_QUERY_TOKENS)
    )
    category = None
    for name, triggers in (
        (
            "correction_window",
            (
                "correction window",
                "correction period",
                "correction deadline",
                "rectification window",
                "edit window",
            ),
        ),
        (
            "exam_date",
            (
                "exam date", "examination date", "date of examination",
                "test date", "assessment date",
            ),
        ),
        ("deadline", ("deadline", "closing", "last date", "due")),
        ("fee", ("fee", "payment", "cost", "amount", "charge")),
        (
            "eligibility",
            (
                "eligibility", "eligible", "qualification", "qualifications",
                "degree", "diploma", "experience", "criteria",
            ),
        ),
        ("vacancy", ("vacancy", "vacancies", "number of posts", "total posts", "positions")),
        ("instruction", ("instruction", "how to", "procedure", "submit")),
        ("time", ("time", "hour", "timing", "clock")),
    ):
        if name in words or _has(clean, triggers):
            category = name
            break
    status = None
    for status_value, triggers in (
        (
            "confirmed_change",
            (
                "confirmed change",
                "confirmed changes",
                "matched text change",
                "matched text changes",
            ),
        ),
        (
            "possible_change",
            ("possible change", "possible changes", "unverified match", "unverified matches"),
        ),
        (
            "missing_information",
            (
                "missing information",
                "missing statements",
                "unmatched statement",
                "unmatched statements",
            ),
        ),
        (
            "contradiction",
            ("contradiction", "contradictions", "conflicting date", "conflicting dates",
             "conflicting information"),
        ),
    ):
        if _has(clean, triggers):
            status = status_value
            break
    first = _has(clean, ("original", "previous", "old", "earlier", "first notice"))
    second = _has(clean, ("revised", "updated", "new", "latest", "after", "second notice"))
    role = None if first == second else "original" if first else "revised"
    comparison = _has(
        clean,
        (
            "change",
            "changed",
            "changes",
            "compare",
            "comparison",
            "difference",
            "differences",
            "versus",
            "vs",
        ),
    ) or (first and second)
    id_match = re.search(r"\b(?:finding|case|item)\s*#?\s*(f[0-9]{1,7}|ai[0-9]{1,7})\b", clean)
    finding_id = id_match.group(1) if id_match else None
    has_identifying_terms = any(word not in BROAD_WORDS for word in important)
    focus = "findings"
    if _has(
        clean,
        (
            "official",
            "officially",
            "authentic",
            "authority",
            "verified",
            "verified by",
            "government verified",
            "can i rely",
            "safe to act",
            "is this correct",
        ),
    ):
        focus = "authority"
    elif _has(
        clean,
        (
            "coverage",
            "ocr",
            "unreadable",
            "scan",
            "scanned",
            "empty page",
            "missing text",
            "which pages need checking",
            "pages need checking",
        ),
    ):
        focus = "coverage"
    elif _has(
        clean,
        (
            "next steps",
            "what should i do next",
            "what to verify next",
            "what should i verify",
            "action plan",
            "verification tasks",
        ),
    ):
        focus = "actions"
    elif _has(clean, ("review", "unverified", "uncertain", "human check")) and category is None:
        focus = "review"
    elif (
        _has(clean, ("summary", "summarize", "overview", "all changes", "what changed"))
        and category is None
        and not has_identifying_terms
    ):
        focus = "overview"
    inherited = False
    if preceding and _has(clean, ("what about", "and what", "and the", "those", "them", "same")):
        try:
            previous_query = parse_query(preceding)
        except ValueError:
            previous_query = None
        if previous_query and previous_query.focus == "findings":
            category = category or previous_query.category
            if not important:
                important = previous_query.important[:MAX_CONTEXT_TOKENS]
            inherited = True
    closing_time = (
        category == "deadline"
        and _has(clean, ("closing time", "closing hour", "deadline time", "time of the deadline"))
        and not _has(clean, ("date", "dates"))
    )
    specific = tuple(
        word for word in important if word not in BROAD_WORDS
        and (not closing_time or word not in (finding_id, "finding", "case", "item"))
    )
    return Query(
        question,
        clean,
        words,
        important,
        specific,
        category,
        status,
        focus,
        role,
        finding_id,
        comparison,
        is_count,
        inherited,
        closing_time,
    )


def _safe_excerpt(value: str, limit: int = MAX_SOURCE_QUOTE) -> str:
    flat = " ".join(value.split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def _documents(report: ComparisonReport) -> dict[str, Any]:
    return {item.id: item for item in report.documents}


def valid_citation(source: Evidence | None, report: ComparisonReport) -> bool:
    if source is None:
        return False
    summary = _documents(report).get(getattr(source, "document_id", ""))
    if summary is None or source.filename != summary.filename:
        return False
    if not isinstance(source.page, int) or not 1 <= source.page <= summary.page_count:
        return False
    if not isinstance(source.text, str) or not source.text.strip() or len(source.text) > 5000:
        return False
    bbox = source.bbox
    if len(bbox) != 4 or not all(
        type(value) in (float, int) and math.isfinite(value) for value in bbox
    ):
        return False
    if not (bbox[0] < bbox[2] and bbox[1] < bbox[3]):
        return False
    if source.extraction_method not in ("native", "ocr"):
        return False
    return True


def _evidence(
    finding: Finding,
    report: ComparisonReport,
    role: Role | None = None,
) -> list[Evidence]:
    result = []
    seen: set[tuple[str, int, str, tuple[float, ...]]] = set()
    for source in [finding.original, finding.revised, *finding.supporting_evidence]:
        if not valid_citation(source, report):
            continue
        if role and source.document_id != role:
            continue
        key = (source.document_id, source.page, source.text, tuple(source.bbox))
        if key not in seen:
            result.append(source)
            seen.add(key)
    return result


def _citation(finding_id: str, source: Evidence) -> Citation:
    return Citation(
        finding_id,
        source.document_id,
        source.filename,
        source.page,
        _safe_excerpt(source.text),
        source.extraction_method,
        tuple(source.bbox),
    )


@dataclass
class FindingEntry:
    finding: Finding
    source: tuple[Evidence, ...]
    term_weights: dict[str, float]
    order: int
    # Each quote independently grounds the question; combining unrelated
    # source passages must never manufacture an identifying topic match.
    quote_terms: tuple[tuple[Role, frozenset[str]], ...]


@dataclass
class ReportSearchIndex:
    report: ComparisonReport
    entries: list[FindingEntry]
    frequencies: Counter[str]
    truncated: bool
    omitted: int


def index_report(report: ComparisonReport, limit: int = MAX_REPORT_INDEX) -> ReportSearchIndex:
    """Bounded retrieval materializes only authentic report source locations."""
    inspected = max(0, min(MAX_REPORT_INDEX, int(limit), len(report.findings)))
    entries: list[FindingEntry] = []
    frequency: Counter[str] = Counter()
    for index, finding in enumerate(report.findings[:inspected]):
        source = _evidence(finding, report)
        if not source:
            continue
        weights: dict[str, float] = {}
        quote_terms: list[tuple[Role, frozenset[str]]] = []
        for evidence in source:
            terms = frozenset(tokens(evidence.text)[:800])
            quote_terms.append((evidence.document_id, terms))
            for token in terms:
                weights[token] = max(weights.get(token, 0.0), 3.0)
        for change in finding.field_changes:
            for text in (change.original.raw, change.revised.raw):
                for token in tokens(text)[:100]:
                    weights[token] = max(weights.get(token, 0.0), 4.0)
        weights[finding.category] = max(weights.get(finding.category, 0.0), 2.0)
        entries.append(
            FindingEntry(finding, tuple(source), weights, index, tuple(quote_terms))
        )
        # Document frequency counts *findings containing a term*, not their
        # relevance weights. Summing weights produces df > N and can make the
        # BM25-style IDF negative, suppressing genuine one-finding matches.
        frequency.update(weights.keys())
    return ReportSearchIndex(
        report,
        entries,
        frequency,
        inspected < len(report.findings),
        len(report.findings) - inspected,
    )


_PRINTED_CLOSING_CUE = re.compile(
    r"\b(?:(?:closing (?:time|hour)|deadline time|deadline|"
    r"(?:applications?|registration|submissions?|filing)\s+(?:close[sd]?|ends?))"
    r"(?:\s+on\s+\d{1,2}\s+[a-z]{3,12}\s+\d{4})?\s*(?::|\bat|\bby)"
    r"|(?:application|registration)\s+deadline\s*:\s*\d{1,2}\s+[a-z]{3,12}\s+\d{4}"
    r"\s+(?:at|by))\s*$",
    re.IGNORECASE,
)


def _closing_clock_evidence(entry: FindingEntry, query: Query) -> list[Evidence]:
    finding = entry.finding
    if (finding.category != "deadline" or finding.status != "confirmed_change"
            or finding.match_method != "deterministic"):
        return []
    changes = [change for change in finding.field_changes if change.kind == "time"]
    if len(changes) != 1 or changes[0].outcome == "uncertain":
        return []
    anchors = []
    for source in (finding.original, finding.revised):
        if (source is None or source not in entry.source or source.extraction_method != "native"
                or (query.role is not None and not query.comparison
                    and source.document_id != query.role)):
            continue
        match = single_clock_token(source.text)
        if (match is None or (match["minute"] and ":" not in match["clock"])
                or not _PRINTED_CLOSING_CUE.search(source.text[:match.start()])):
            continue
        clock = parse_clock(match)
        value = changes[0].original if source.document_id == "original" else changes[0].revised
        if (clock.confidence != "parsed" or value.confidence != "parsed"
                or clock.canonical != value.canonical):
            continue
        evidence_terms = zip(entry.source, entry.quote_terms, strict=True)
        terms = next((terms for evidence, (_, terms) in evidence_terms
                      if evidence == source), frozenset())
        if all(term in terms for term in query.specific):
            anchors.append(source)
    roles = {anchor.document_id for anchor in anchors}
    if not roles or (query.comparison and len(roles) != 2):
        return []
    for source in finding.supporting_evidence:
        if source.document_id in roles and source not in anchors:
            anchors.append(source)
    if any(source not in entry.source or len(source.text) > MAX_SOURCE_QUOTE for source in anchors):
        return []
    return anchors


def _clock_blocked_by_date_conflict(index: ReportSearchIndex, query: Query) -> bool:
    """Do not pick a clock while its source records conflicting deadline dates."""
    if not query.closing_time:
        return False
    target = next(
        (entry for entry in index.entries
         if query.finding_id and entry.finding.id.casefold() == query.finding_id),
        None,
    )
    if query.finding_id and target is None:
        return False
    role = query.role if not query.comparison else None

    def identity(source: Evidence) -> tuple:
        return (source.document_id, source.filename, source.page, source.text, tuple(source.bbox))

    anchors = {identity(source) for source in target.source} if target else set()
    for entry in index.entries:
        finding = entry.finding
        if finding.status != "contradiction" or finding.category != "deadline":
            continue
        if query.status and query.status != "contradiction":
            continue
        scoped = [
            (source, terms)
            for source, (_, terms) in zip(entry.source, entry.quote_terms, strict=True)
            if role is None or source.document_id == role
        ]
        if len(scoped) != 2 or not any(all(term in terms for term in query.specific)
                                       for _, terms in scoped):
            continue
        (first, _), (second, _) = scoped
        if (
            first.extraction_method != "native" or second.extraction_method != "native"
            or first.document_id != second.document_id or first.filename != second.filename
            or first.page != second.page or normalize(first.text) == normalize(second.text)
        ):
            continue
        if target and target.finding.id != finding.id and not any(
            identity(source) in anchors for source, _ in scoped
        ):
            continue
        return True
    return False


def _score(index: ReportSearchIndex, query: Query) -> list[tuple[float, FindingEntry]]:
    terms = tuple(dict.fromkeys(query.important))
    total = len(index.entries)
    scores: list[tuple[float, FindingEntry]] = []
    for entry in index.entries:
        finding = entry.finding
        if query.category and finding.category != query.category:
            continue
        if query.status and finding.status != query.status:
            continue
        if query.closing_time and not _closing_clock_evidence(entry, query):
            continue
        if (
            query.role
            and not query.comparison
            and not any(e.document_id == query.role for e in entry.source)
        ):
            continue
        hits = [word for word in terms if word in entry.term_weights]
        # Ordinary retrieval must be supported by a genuine source
        # quotation too. Metadata-only tokens must not trigger a finding, and
        # revised-only questions cannot borrow original-side evidence.
        quote_specific_hits = max(
            (
                sum(word in terms for word in query.specific)
                for role, terms in entry.quote_terms
                if not query.role or query.comparison or role == query.role
            ),
            default=0,
        )
        # Named multi-term questions require one genuine quotation that
        # supports the complete topic. Unrelated passages must not be joined
        # into a fictional composite requirement or misleading citation.
        if query.specific and quote_specific_hits < len(query.specific):
            continue
        if not hits and not query.category and not query.status:
            continue
        value = sum(
            entry.term_weights[word]
            * math.log(
                1 + (total - index.frequencies[word] + 0.5) / (index.frequencies[word] + 0.5)
            )
            for word in hits
        )
        if query.category:
            value += 2.0
        if query.status:
            value += 1.0
        if query.comparison and finding.original and finding.revised:
            value += 1.5
        if value > 0:
            scores.append((value, entry))
    scores.sort(key=lambda item: (-item[0], item[1].order))
    return scores


def _unknown(message: str, *, limited: bool = False) -> Answer:
    return Answer(
        "no_evidence",
        "No supporting finding",
        [message, NO_EVIDENCE_NOTICE],
        limitations=[VERIFY_NOTICE],
        index_limited=limited,
    )


def _overview(report: ComparisonReport, limited: bool, omitted: int) -> Answer:
    counts = Counter(finding.status for finding in report.findings)
    answer = Answer("summary", "Comparison overview")
    answer.lines.append(
        f"The report records {len(report.findings)} finding(s). "
        "This is not a count of verified policy changes."
    )
    for status in STATUS_NAMES:
        answer.bullets.append(f"{STATUS_NAMES[status]}: {counts[status]}")
    if limited:
        answer.lines.append(f"Interactive search omitted {omitted} later finding(s).")
    if report.text_coverage != "all_pages_have_text":
        answer.lines.append("Some PDF pages were not readable by the comparison engine.")
    answer.limitations.append(VERIFY_NOTICE)
    return answer


def _coverage(report: ComparisonReport) -> Answer:
    answer = Answer("summary", "Extraction coverage")
    answer.lines.append(f"The engine reports text coverage as {report.text_coverage}.")
    for doc in report.documents:
        uncovered = ", ".join(str(page) for page in doc.pages_without_text[:30]) or "none"
        answer.bullets.append(
            f"{doc.id}: {doc.pages_with_text}/{doc.page_count} pages with text; "
            f"{doc.ocr_page_count} pages used OCR; pages without text: {uncovered}."
        )
        if doc.pages_with_unchecked_images:
            answer.bullets.append(
                f"{doc.id} has {len(doc.pages_with_unchecked_images)} "
                "page(s) with unchecked images."
            )
    answer.lines.append(
        "A page with some extracted text can still omit table cells, images or annotations."
    )
    answer.limitations.append(NO_EVIDENCE_NOTICE)
    return answer


def _authority() -> Answer:
    return Answer(
        "summary",
        "Issuer authority is not verified",
        [
            "Neither the uploaded order nor a report hash certifies an official publication.",
            "Check the issuer's official notice publication channel and later amendments.",
        ],
        limitations=[VERIFY_NOTICE],
    )


def _review(report: ComparisonReport, *, actions: bool) -> Answer:
    answer = Answer(
        "review", "Source checks to perform next" if actions else "Findings needing review"
    )
    by_id = {finding.id: finding for finding in report.findings}
    seen: set[str] = set()
    pending: list[tuple[int, int, str, Finding, list[Evidence]]] = []
    for order, task in enumerate(report.checklist[:MAX_REPORT_INDEX]):
        if task.finding_id in seen or task.finding_id not in by_id:
            continue
        finding = by_id[task.finding_id]
        evidence = _evidence(finding, report)
        if not evidence:
            continue
        seen.add(task.finding_id)
        important = finding.status == "contradiction" or (
            finding.category in ("deadline", "exam_date", "correction_window")
            and finding.status != "confirmed_change"
        )
        priority = (
            0
            if important
            else 1
            if finding.category
            in (
                "deadline",
                "exam_date",
                "correction_window",
                "fee",
                "eligibility",
                "vacancy",
            )
            else 2
        )
        pending.append((priority, order, task.description_en, finding, evidence))
    pending.sort(key=lambda item: (item[0], item[1]))
    answer.lines.append(
        f"{len(pending)} checklist task(s) have a source reference. "
        "A reviewed checkbox does not establish official authority."
    )
    for priority, _, task, finding, evidence in pending[:MAX_FINDING_MATCHES]:
        _ = priority
        caption = " ".join(task.split())[:240] if isinstance(task, str) else ""
        if not caption:
            caption = f"Inspect finding {finding.id} against its source PDF"
        answer.bullets.append(
            f"{finding.id}: {caption}; {evidence[0].document_id} page {evidence[0].page}."
        )
        answer.finding_ids.append(finding.id)
        for source in evidence:
            if len(answer.citations) >= MAX_SOURCE_CITATIONS:
                break
            answer.citations.append(_citation(finding.id, source))
    if len(pending) > MAX_FINDING_MATCHES:
        answer.lines.append(
            f"{len(pending) - MAX_FINDING_MATCHES} additional task(s) remain in the review list."
        )
    if report.text_coverage != "all_pages_have_text":
        answer.lines.append(
            "Inspect uncovered and scanned pages before declaring the review complete."
        )
    if not pending:
        answer.lines.append(
            "No source-backed checklist tasks were found; "
            "this does not mean all requirements are verified."
        )
    answer.examined = min(len(pending), MAX_FINDING_MATCHES)
    answer.limitations.append(VERIFY_NOTICE)
    return answer


def _value_summary(finding: Finding) -> list[str]:
    lines = []
    for change in finding.field_changes[:3]:
        kind = change.kind
        old = _safe_excerpt(change.original.raw, 100)
        new = _safe_excerpt(change.revised.raw, 100)
        lines.append(f"{kind}: original '{old}', revised '{new}' ({change.outcome}).")
    return lines


def _render_finding(finding: Finding, selected: Evidence | None = None) -> str:
    prefix = (
        f"{finding.id}: {STATUS_NAMES.get(finding.status, 'Unverified finding')} "
        f"· {finding.category}."
    )
    if selected is not None:
        # A role-specific answer must not appear to assert a fact from the
        # opposite PDF, whose quotation and qualifications are not cited.
        role = selected.document_id.capitalize()
        prefix += f" {role} passage: '{_safe_excerpt(selected.text, 190)}'."
        if selected.extraction_method == "ocr":
            prefix += " Machine OCR transcription must be checked visually."
        return prefix
    details = _value_summary(finding)
    if details:
        prefix += " " + " ".join(details)
    else:
        original = _safe_excerpt(finding.original.text, 115) if finding.original else "no match"
        revised = _safe_excerpt(finding.revised.text, 115) if finding.revised else "no match"
        prefix += f" Original: '{original}'; revised: '{revised}'."
    if finding.match_method == "semantic_proposal":
        prefix += " Local-AI pairing was not verified."
    elif finding.match_method == "explicit_amendment":
        prefix += " Source amendment wording still needs inspection."
    if not finding.original or not finding.revised:
        prefix += " An unmatched statement does not prove introduction or cancellation."
    if any(
        source.extraction_method == "ocr"
        for source in (
            finding.original,
            finding.revised,
            *finding.supporting_evidence,
        )
        if source is not None
    ):
        prefix += " Machine OCR transcription must be checked visually."
    return prefix


def _answer_found(
    index: ReportSearchIndex, query: Query, entries: list[FindingEntry], max_sources: int
) -> Answer:
    answer = Answer("report_match", "Matching report findings")
    answer.examined = len(entries)
    answer.index_limited = index.truncated
    answer.lines.append(
        f"Found {len(entries)} matched report finding(s). These are reported text observations, "
        "not a fresh independent check of the original notices."
    )
    for entry in entries:
        finding = entry.finding
        role_scoped = query.role is not None and not query.comparison
        if query.closing_time:
            sources = _closing_clock_evidence(entry, query)
            if not sources or len(answer.citations) + len(sources) > max_sources:
                continue
            answer.citations.extend(_citation(finding.id, source) for source in sources)
            answer.finding_ids.append(finding.id)
            answer.bullets.append(
                f"{finding.id}: See the quoted closing clock and any recorded qualifications. "
                "No effective cutoff was selected."
            )
            continue
        # A narrow citation budget must cite the quotation that actually
        # contains the requested topic before generic counterpart passages.
        candidates = [
            (source, terms)
            for source, (_, terms) in zip(entry.source, entry.quote_terms, strict=True)
            if not query.role or query.comparison or source.document_id == query.role
        ]
        candidates.sort(
            key=lambda item: not all(term in item[1] for term in query.specific)
        )
        if finding.status == "contradiction":
            conflict = [source for source, _ in candidates]
            if query.role and not query.comparison and not conflict:
                continue
            if (
                len(conflict) != 2
                or conflict[0].document_id != conflict[1].document_id
                or conflict[0].page != conflict[1].page
                or len(answer.citations) + len(conflict) > max_sources
            ):
                return _unknown(
                    "The report records conflicting dates but both source quotations "
                    "cannot be shown. No date was selected.",
                    limited=index.truncated,
                )
            role = conflict[0].document_id
            answer.finding_ids.append(finding.id)
            answer.lines.append(
                f"{finding.id}: The {role} PDF records conflicting dates. No date was selected."
            )
            answer.bullets.append(f"{finding.id}: Read both date quotations together.")
            answer.citations.extend(_citation(finding.id, source) for source in conflict)
            continue
        required: list[Evidence] = []
        qualified_roles: list[Role] = []
        if finding.category == "deadline":
            eligible = [source for source, _ in candidates]
            for anchor in (finding.original, finding.revised):
                if anchor is None or anchor not in eligible:
                    continue
                related = [
                    source
                    for source in finding.supporting_evidence
                    if source in eligible and is_deadline_condition(anchor, source)
                ]
                if related:
                    required.extend([anchor, *related])
                    qualified_roles.append(anchor.document_id)
            if required:
                # In comparison mode preserve both date quotations as well as
                # their qualifications; never cite only half the comparison.
                for anchor in (finding.original, finding.revised):
                    if query.comparison and anchor in eligible and anchor not in required:
                        required.append(anchor)
                if len(answer.citations) + len(required) > max_sources:
                    return _unknown(
                        "The citation limit cannot show the conditional deadline in full.",
                        limited=index.truncated,
                    )
                labels = " and ".join(qualified_roles)
                subject = "deadlines are" if len(qualified_roles) > 1 else "deadline is"
                answer.lines.append(
                    f"{finding.id}: The cited {labels} {subject} conditional. "
                    "Read the quoted qualification before relying on the date."
                )
        order = required + [source for source, _ in candidates if source not in required]
        if role_scoped and (not order or len(answer.citations) >= max_sources):
            # Do not display source prose for a finding we cannot cite.
            continue
        answer.finding_ids.append(finding.id)
        answer.bullets.append(_render_finding(finding, order[0] if role_scoped else None))
        for source in order:
            if len(answer.citations) < max_sources:
                answer.citations.append(_citation(finding.id, source))
    if any(
        entry.finding.status != "confirmed_change" or entry.finding.match_method != "deterministic"
        for entry in entries
    ):
        answer.lines.append(
            "Possible or unmatched pairings must not be interpreted as confirmed official changes."
        )
    if index.truncated:
        answer.lines.append(f"The local search omitted {index.omitted} later finding(s).")
    if not answer.citations:
        return _unknown(
            "No source quotation was recorded for the requested PDF role.", limited=index.truncated
        )
    if query.closing_time:
        answer.lines.append(
            "These times come from the comparison findings, which may omit conditions "
            "printed elsewhere. Check the complete notice before relying on a time."
        )
    answer.limitations.append(VERIFY_NOTICE)
    return answer


def _count(
    index: ReportSearchIndex,
    query: Query,
    max_findings: int,
    max_sources: int,
) -> Answer:
    """Never turn a named-topic count into a count of unrelated report findings."""
    # Broad category/status counts can use all entries (including findings
    # without quotes). An identifying term, explicit ID or requested PDF side
    # must instead be grounded in the bounded, citation-validated source index.
    scoped = bool(query.specific or query.finding_id or query.role)
    if not scoped:
        matching = [
            item
            for item in index.report.findings
            if (not query.category or item.category == query.category)
            and (not query.status or item.status == query.status)
        ]
        return Answer(
            "summary",
            "Recorded finding count",
            [
                f"The report contains {len(matching)} finding(s) "
                "matching the requested category/status.",
                "This is not a count of legally effective or independently verified changes.",
            ],
            limitations=[VERIFY_NOTICE],
        )

    matching = [
        entry
        for entry in index.entries
        if (not query.category or entry.finding.category == query.category)
        and (not query.status or entry.finding.status == query.status)
        and (
            not query.finding_id or entry.finding.id.casefold() == query.finding_id
        )
        and (
            not query.role
            or query.comparison
            or any(source.document_id == query.role for source in entry.source)
        )
        and (
            query.finding_id
            or any(
                (not query.role or query.comparison or role == query.role)
                and all(word in terms for word in query.specific)
                for role, terms in entry.quote_terms
            )
        )
    ]
    if not matching:
        return _unknown(
            "No source-backed finding matches this count's identifying terms and PDF role.",
            limited=index.truncated,
        )

    count = len(matching)
    qualifier = "at least " if index.truncated else ""
    answer = Answer(
        "summary",
        "Source-backed finding count",
        [
            f"The inspected source index contains {qualifier}{count} "
            "finding(s) matching the requested terms, status and PDF role.",
            "This is not a count of legally effective or independently verified changes.",
        ],
        index_limited=index.truncated,
        limitations=[VERIFY_NOTICE],
    )
    for entry in matching[:max_findings]:
        answer.finding_ids.append(entry.finding.id)
        candidates = [
            (source, terms)
            for source, (_, terms) in zip(entry.source, entry.quote_terms, strict=True)
            if not query.role or query.comparison or source.document_id == query.role
        ]
        # Evidence that actually contains the query terms must come first:
        # a narrow citation budget cannot silently select only a generic
        # counterpart passage and imply it backs the named topic.
        candidates.sort(
            key=lambda item: not all(term in item[1] for term in query.specific)
        )
        for source, _ in candidates:
            if len(answer.citations) < max_sources:
                answer.citations.append(_citation(entry.finding.id, source))
    answer.examined = len(matching)
    if len(answer.citations) < len(answer.finding_ids):
        answer.lines.append(
            "The citation limit was reached; inspect the full findings list for other references."
        )
    if index.truncated:
        answer.lines.append(
            f"The index omitted {index.omitted} later finding(s); this is a lower-bound "
            "count, not a complete total."
        )
    if count > max_findings:
        answer.lines.append(
            f"Only the first {max_findings} matching finding IDs are listed."
        )
    return answer


def ask_report(
    report: ComparisonReport,
    question: str,
    *,
    previous_question: str | None = None,
    search_index: ReportSearchIndex | None = None,
    max_findings: int = MAX_FINDING_MATCHES,
    max_sources: int = MAX_SOURCE_CITATIONS,
) -> Answer:
    """Return deterministic evidence references or abstain if unsupported."""
    query = parse_query(question, preceding=previous_question)
    index = search_index or index_report(report)
    if index.report is not report:
        raise ValueError("Search index belongs to a different report instance")
    max_findings = max(1, min(MAX_FINDING_MATCHES, int(max_findings)))
    max_sources = max(1, min(MAX_SOURCE_CITATIONS, int(max_sources)))
    if query.focus == "authority":
        return _authority()
    if query.focus == "coverage":
        return _coverage(report)
    if query.focus == "actions":
        return _review(report, actions=True)
    if query.focus == "review":
        return _review(report, actions=False)
    if query.is_count and not query.closing_time:
        return _count(index, query, max_findings, max_sources)
    if query.focus == "overview" and not query.category and not query.status:
        return _overview(report, index.truncated, index.omitted)
    if _clock_blocked_by_date_conflict(index, query):
        return _unknown(
            "The report records conflicting dates for the requested cutoff. "
            "No closing time or date was selected. Review the source pages.",
            limited=index.truncated,
        )
    if query.finding_id:
        match = next(
            (item for item in index.entries if item.finding.id.casefold() == query.finding_id),
            None,
        )
        if not match:
            return _unknown(
                f"The finding ID {query.finding_id} is not available in this source index.",
                limited=index.truncated,
            )
        if query.closing_time and not _closing_clock_evidence(match, query):
            return _unknown(
                "No closing clock is supported for that finding.", limited=index.truncated
            )
        return _answer_found(index, query, [match], max_sources)
    ranking = _score(index, query)
    if not ranking:
        return _unknown("No report finding supports this question.", limited=index.truncated)
    threshold = max(0.7, ranking[0][0] * (0.25 if query.specific else 0.1))
    selected = [entry for score, entry in ranking if score >= threshold]
    # Put matching conflicts ahead of single-date answers before taking the result limit.
    selected.sort(key=lambda entry: entry.finding.status != "contradiction")
    return _answer_found(index, query, selected[:max_findings], max_sources)
