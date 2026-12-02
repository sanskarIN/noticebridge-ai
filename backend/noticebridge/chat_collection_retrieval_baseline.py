"""Independent, deterministic English-first lexical retrieval baseline.

This is a BM25 reference implementation over supplied native fragments, not
NoticeBridge's browser ranker and not an answer generator. It has no network,
model, OCR or authority dependencies. Physical-page restrictions are enforced
before ranking; the optional context flag only controls the retrieval cap.
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Literal

from .chat_collection_bundle import canonical_json, digest, fail
from .chat_collection_relabel import PageParser, Seed, page_for, text, validate_seeds
from .chat_collection_relocation import Coordinate, Corpus, Document, index_corpus

FORMAT = "noticebridge-collection-lexical-baseline"
POLICY = ("Independent English lexical retrieval on supplied "
    "native text only; not an answer or authority claim.")
MAX_QUERY_TERMS = 80
MAX_DIAGNOSTIC_BYTES = 1024 * 1024
# ASCII lexical tokens intentionally exclude non-English word morphology.
TOKEN = re.compile(r"[A-Za-z0-9]+")
PAGE_DIRECTIVE = re.compile(
    r"\b(?:on|from|in)\s+(?:physical\s+)?(?:pdf\s+)?page\s+([0-9]+)\b",
    re.IGNORECASE | re.ASCII,
)
STOP_WORDS = frozenset((
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "could", "did", "do",
    "does", "for", "from", "had", "has", "have", "how", "i", "in", "is", "it", "may",
    "of", "on", "or", "please", "should", "the", "this", "to", "was", "were", "what",
    "when", "where", "which", "who", "why", "will", "with", "would", "you",
))
MODES = ("any", "majority", "all")
MatchMode = Literal["any", "majority", "all"]


@dataclass(frozen=True)
class Config:
    match_mode: MatchMode = "any"
    strict_top_k: int = 4
    context_top_k: int = 6
    k1: float = 1.2
    b: float = 0.75

    def wire(self) -> dict:
        validate_config(self)
        return {
            "match_mode": self.match_mode,
            "strict_top_k": self.strict_top_k,
            "context_top_k": self.context_top_k,
            "k1": self.k1,
            "b": self.b,
            "tokenizer": "ascii-alphanumeric-casefold-v1",
            "query_stop_words": "english-reference-v1",
            "score_round_digits": 12,
            "context_expansion": False,
        }


@dataclass(frozen=True)
class IndexedFragment:
    coordinate: Coordinate
    length: int


@dataclass(frozen=True)
class DocumentIndex:
    document_id: str
    fragments: tuple[IndexedFragment, ...]
    postings: dict[str, tuple[tuple[int, int], ...]]
    pages: dict[int, tuple[int, ...]]
    total_length: int


@dataclass(frozen=True)
class Ranked:
    coordinate: Coordinate
    score: float
    matched_terms: int


@dataclass(frozen=True)
class Retrieval:
    document_id: str
    physical_page: int | None
    query_terms: int
    matched_query_terms: int
    minimum_matches: int
    scoped_fragments: int
    lexical_candidates: int
    qualified_candidates: int
    limit: int
    rows: tuple[Ranked, ...]

    def coordinates(self) -> list[dict]:
        return [{"page": row.coordinate.page, "ordinal": row.coordinate.ordinal} for row
            in self.rows]

    def diagnostics(self) -> dict:
        return {
            "document_id": self.document_id,
            "physical_page": self.physical_page,
            "distinct_query_terms": self.query_terms,
            "query_terms_with_matches": self.matched_query_terms,
            "minimum_distinct_matches": self.minimum_matches,
            "scoped_fragments": self.scoped_fragments,
            "lexical_candidates": self.lexical_candidates,
            "qualified_candidates": self.qualified_candidates,
            "retrieval_limit": self.limit,
            "retrieved": [{**row.coordinate.wire(), "score": row.score,
                           "matched_terms": row.matched_terms} for row in self.rows],
        }


def integer(value, lower: int, upper: int) -> int:
    if type(value) is not int or not lower <= value <= upper:
        fail()
    return value


def validate_config(config: Config) -> None:
    if not isinstance(config, Config) or config.match_mode not in MODES:
        fail()
    integer(config.strict_top_k, 1, 4)
    integer(config.context_top_k, 1, 6)
    if (type(config.k1) not in (int, float) or not math.isfinite(config.k1)
            or not 0.1 <= config.k1 <= 5):
        fail()
    if type(config.b) not in (int, float) or not math.isfinite(config.b) or not 0 <= config.b <= 1:
        fail()


def tokenize(value: str) -> tuple[str, ...]:
    """Case-fold ASCII runs only. Preserve numbers and individual identifiers."""
    if type(value) is not str:
        fail()
    return tuple(match.group().lower() for match in TOKEN.finditer(value))


def query_terms(question: str, physical_page: int | None) -> tuple[str, ...]:
    text(question, 400, trimmed=True)
    matches = list(PAGE_DIRECTIVE.finditer(question))
    if physical_page is None and matches:
        fail()
    if physical_page is not None:
        integer(physical_page, 1, 80)
        # The production question parser has already admitted exactly one
        # supported physical-page directive. Do not rank its page number.
        if len(matches) != 1 or int(matches[0].group(1)) != physical_page:
            fail()
        question = question[:matches[0].start()] + " " + question[matches[0].end():]
    terms = tuple(sorted(set(tokenize(question)) - STOP_WORDS))
    if len(terms) > MAX_QUERY_TERMS:
        fail()
    return terms


def minimum_matches(mode: MatchMode, terms: int) -> int:
    if mode not in MODES:
        fail()
    integer(terms, 0, MAX_QUERY_TERMS)
    if not terms:
        return 0
    if mode == "all":
        return terms
    if mode == "majority":
        return terms // 2 + 1
    return 1


def build_index(document: Document) -> DocumentIndex:
    """Index immutable validated fragments once, preserving original coordinates."""
    # Public baseline entrypoint validates aggregate corpus budgets as well.
    index_corpus(Corpus("0" * 64, (document,)))
    indexed = []
    pages = defaultdict(list)
    postings = defaultdict(list)
    total_length = 0
    for fragment in document.fragments:
        words = tokenize(fragment.text)
        length = len(words)
        position = len(indexed)
        indexed.append(IndexedFragment(fragment.coordinate, length))
        pages[fragment.coordinate.page].append(position)
        total_length += length
        for word, count in Counter(words).items():
            postings[word].append((position, count))
    return DocumentIndex(document.id, tuple(indexed),
                         {word: tuple(rows) for word, rows in postings.items()},
                         {page: tuple(rows) for page, rows in pages.items()}, total_length)


def build_indexes(corpus: Corpus) -> dict[str, DocumentIndex]:
    documents, _ = index_corpus(corpus)
    return {key: build_index(document) for key, document in documents.items()}


def inverse_document_frequency(population: int, frequency: int) -> float:
    if type(population) is not int or type(frequency) is not int or not 1 <= frequency <= \
        population:
        fail()
    # Standard nonnegative BM25 IDF variant.
    return math.log1p((population - frequency + 0.5) / (frequency + 0.5))


def term_score(tf: int, length: int, average: float, idf: float, config: Config) -> float:
    if not 1 <= tf <= length or average <= 0 or idf <= 0:
        fail()
    denominator = tf + config.k1 * (1 - config.b + config.b * length / average)
    return idf * tf * (config.k1 + 1) / denominator


def retrieve(
    index: DocumentIndex, question: str, *, physical_page: int | None,
    include_context: bool, config: Config = Config(),
) -> Retrieval:
    validate_config(config)
    if not isinstance(index, DocumentIndex) or type(include_context) is not bool:
        fail()
    terms = query_terms(question, physical_page)
    threshold = minimum_matches(config.match_mode, len(terms))
    limit = config.context_top_k if include_context else config.strict_top_k
    if physical_page is None:
        population = len(index.fragments)
        average = index.total_length / population if population else 0
        scope = None
    else:
        positions = index.pages.get(physical_page, ())
        population = len(positions)
        average = sum(index.fragments[i].length for i in
            positions) / population if population else 0
        scope = set(positions)
    if not terms or not population or not average:
        return Retrieval(index.document_id, physical_page, len(terms), 0, threshold,
                         population, 0, 0, limit, ())
    scores = defaultdict(float)
    matches = Counter()
    matched_terms = 0
    # Terms are sorted so summation order is deterministic even if the user
    # repeats or rearranges the same distinct lexical terms.
    for term in terms:
        postings = index.postings.get(term, ())
        if scope is not None:
            postings = tuple((i, tf) for i, tf in postings if i in scope)
        if not postings:
            continue
        matched_terms += 1
        idf = inverse_document_frequency(population, len(postings))
        for i, tf in postings:
            scores[i] += term_score(tf, index.fragments[i].length, average, idf, config)
            matches[i] += 1
    ranked = [Ranked(index.fragments[i].coordinate, round(score, 12), matches[i])
              for i, score in scores.items() if matches[i] >= threshold]
    # Rounded scores stabilize near-ties; physical coordinate order is the
    # final deterministic tie-break. No later-page authority is inferred.
    ranked.sort(key=lambda row: (-row.score, -row.matched_terms, row.coordinate))
    return Retrieval(index.document_id, physical_page, len(terms), matched_terms, threshold,
                     population, len(scores), len(ranked), limit, tuple(ranked[:limit]))


def run_baseline(
    corpus: Corpus, seeds: tuple[Seed, ...], parse_page: PageParser, config: Config = Config(),
) -> tuple[tuple[Retrieval, ...], dict]:
    """Run real independent lexical retrieval against every admitted label case."""
    validate_config(config)
    validate_seeds(seeds, corpus, parse_page)
    indexes = build_indexes(corpus)
    results = tuple(retrieve(indexes[seed.document_id], seed.question,
                             physical_page=page_for(seed.question, parse_page),
                             include_context=seed.include_context, config=config) for seed in seeds)
    report = {
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "native_extraction_replayed": False,
        "pdf_bytes_verified": False,
        "browser_ranker_replayed": False,
        "independent_lexical_retrieval_executed": True,
        "snapshot_sha256": corpus.sha256,
        "config": config.wire(),
        "case_count": len(seeds),
        "empty_query_cases": sum(not row.query_terms for row in results),
        "empty_scope_cases": sum(not row.scoped_fragments for row in results),
        "no_qualified_candidate_cases": sum(not row.qualified_candidates for row in results),
        "candidate_limit_cases": sum(row.qualified_candidates > row.limit for row in results),
        "retrieved_fragments": sum(len(row.rows) for row in results),
        "cases": [{"case_id": seed.case_id, **row.diagnostics()}
                  for seed, row in zip(seeds, results, strict=True)],
    }
    if len(canonical_json(report)) > MAX_DIAGNOSTIC_BYTES:
        fail()
    return results, report


def config_sha256(config: Config) -> str:
    return digest(canonical_json(config.wire()))
