"""Plan fresh retrieval labels after a native collection snapshot changes.

Old labels are prompts for a new review, not transferable truth. Explicit
source mapping, new question decisions and target coordinates are required.
The private output may contain newly entered questions and notes; audit reports
contain only hashes, fixed statuses, source coordinates and counts.
"""

import json
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from .chat_collection_bundle import canonical_json, digest, fail, pairs, validate_digest
from .chat_collection_relocation import (
    Coordinate,
    Corpus,
    Pair,
    Reference,
    index_corpus,
    plan_relocation,
    validate_coordinate,
    validate_pairs,
)
from .chat_collection_relocation_selection import coordinate_from_wire

MAX_CASES = 64
MAX_EXPECTED = 24
MAX_PLAN_BYTES = 12 * 1024 * 1024
MAX_DECISIONS_BYTES = 2 * 1024 * 1024
MAX_LABEL_BYTES = 512 * 1024
PLAN_FORMAT = "noticebridge-collection-relabel-plan"
PLAN_POLICY = "Old retrieval labels are review prompts only; fresh target evidence is required."
DECISIONS_FORMAT = "noticebridge-collection-relabel-decisions"
DECISIONS_POLICY = "Explicit new target label decisions; no automatic label or evaluation reuse."
LABELS = ("evidence", "no_expected_match")
JS_TRIM = ("\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680\u2000\u2001\u2002"
           "\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029"
           "\u202f\u205f\u3000\ufeff")
PageParser = Callable[[str], int | None]


@dataclass(frozen=True)
class Seed:
    document_id: str
    question: str
    include_context: bool
    label: str
    expected: tuple[Coordinate, ...]

    @property
    def case_id(self) -> str:
        return digest(canonical_json({
            "document_id": self.document_id,
            "question": self.question,
            "include_context": self.include_context,
        }))


@dataclass(frozen=True)
class NewLabel:
    case_id: str
    question: str
    include_context: bool
    label: str
    expected: tuple[Coordinate, ...]
    note: str


@dataclass(frozen=True)
class Skip:
    case_id: str


Decision = NewLabel | Skip


def text(value, maximum: int, *, empty: bool = False, trimmed: bool = False) -> str:
    if type(value) is not str:
        fail()
    try:
        units = len(value.encode("utf-16-le")) // 2
    except UnicodeError:
        fail()
    if (units > maximum or not empty and not value.strip(JS_TRIM)
            or trimmed and value.strip(JS_TRIM) != value
            or any(ord(ch) < 32 and ch not in "\t\n" or ord(ch) == 127 for ch in value)):
        fail()
    return value


def page_for(question: str, parse_page: PageParser) -> int | None:
    value = parse_page(question)
    if value is not None and (type(value) is not int or not 1 <= value <= 80):
        fail()
    return value


def validate_expected(
    expected: tuple[Coordinate, ...], document: str, label: str, page: int | None, fragments: dict,
) -> None:
    if type(expected) is not tuple or len(expected) > MAX_EXPECTED:
        fail()
    if label not in LABELS or bool(expected) != (label == "evidence"):
        fail()
    previous = None
    for coordinate in expected:
        validate_coordinate(coordinate)
        if (coordinate.document_id != document or coordinate not in fragments
                or page is not None and coordinate.page != page
                or previous is not None and coordinate <= previous):
            fail()
        previous = coordinate


def validate_seeds(seeds: tuple[Seed, ...], left: Corpus, parse_page: PageParser) -> None:
    documents, fragments = index_corpus(left)
    if type(seeds) is not tuple or not 1 <= len(seeds) <= MAX_CASES:
        fail()
    seen = set()
    for seed in seeds:
        if not isinstance(seed, Seed):
            fail()
        validate_digest(seed.document_id)
        if seed.document_id not in documents or type(seed.include_context) is not bool:
            fail()
        question = text(seed.question, 400, trimmed=True)
        validate_expected(seed.expected, seed.document_id, seed.label,
                          page_for(question, parse_page), fragments)
        if seed.case_id in seen:
            fail()
        seen.add(seed.case_id)


def build_plan(
    left: Corpus, right: Corpus, old_labels_sha256: str, seeds: tuple[Seed, ...],
    source_pairs: tuple[Pair, ...], parse_page: PageParser,
) -> dict:
    validate_digest(old_labels_sha256)
    validate_seeds(seeds, left, parse_page)
    old, _ = index_corpus(left)
    new, _ = index_corpus(right)
    mapping = validate_pairs(source_pairs, old, new)
    references = tuple(Reference(coordinate, "label") for seed in seeds for coordinate in
        seed.expected)
    relocation = plan_relocation(left, right, source_pairs, references)
    by_source = {coordinate_from_wire(row["source"]): row for row in relocation["rows"]}
    cases = []
    for seed in seeds:
        target = mapping.get(seed.document_id)
        state_counts = Counter(by_source[coordinate]["state"] for coordinate in seed.expected)
        cases.append({
            "case_id": seed.case_id,
            "old_document_id": seed.document_id,
            "target_document_id": target,
            "old_question_sha256": digest(seed.question.encode("utf-8")),
            "old_include_context": seed.include_context,
            "old_physical_page": page_for(seed.question, parse_page),
            "old_label": seed.label,
            "old_expected": [coordinate.wire() for coordinate in seed.expected],
            "candidate_state_counts": dict.fromkeys(relocation["counts"], 0) | dict(state_counts),
            "target_coverage_unlimited": None if target is None else new[target].unlimited,
            "fresh_label_required": True,
        })
    result = {
        "format": PLAN_FORMAT,
        "version": 1,
        "policy": PLAN_POLICY,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "previous_labels_reused": False,
        "previous_evaluation_reused": False,
        "target_label_independence_verified": False,
        "left_snapshot_sha256": left.sha256,
        "right_snapshot_sha256": right.sha256,
        "old_labels_sha256": old_labels_sha256,
        "pairs": relocation["pairs"],
        "case_count": len(cases),
        "mapped_cases": sum(case["target_document_id"] is not None for case in cases),
        "old_negative_cases": sum(case["old_label"] == "no_expected_match" for case in cases),
        "cases": cases,
        "literal_candidates": relocation["rows"],
    }
    if len(canonical_json(result)) > MAX_PLAN_BYTES:
        fail()
    return result


def encode_decisions(plan_sha256: str, decisions: tuple[Decision, ...]) -> bytes:
    validate_digest(plan_sha256)
    if type(decisions) is not tuple or len(decisions) > MAX_CASES:
        fail()
    rows = []
    for decision in decisions:
        if not isinstance(decision, (Skip, NewLabel)):
            fail()
        case_id = validate_digest(decision.case_id)
        if isinstance(decision, Skip):
            rows.append({"case_id": case_id, "action": "skip"})
            continue
        if type(decision.expected) is not tuple:
            fail()
        for coordinate in decision.expected:
            validate_coordinate(coordinate)
        rows.append({
            "case_id": case_id, "action": "relabel", "target_review_confirmed": True,
            "question": text(decision.question, 400, trimmed=True),
            "include_context": decision.include_context,
            "label": decision.label,
            "expected": [coordinate.wire() for coordinate in decision.expected],
            "note": text(decision.note, 300, empty=True),
        })
    raw = canonical_json({
        "format": DECISIONS_FORMAT,
        "version": 1,
        "policy": DECISIONS_POLICY,
        "authority_verified": False,
        "plan_sha256": plan_sha256,
        "decisions": sorted(rows, key=lambda row: row["case_id"]),
    })
    parse_decisions(raw, plan_sha256)
    return raw


def parse_decisions(raw: bytes, plan_sha256: str) -> tuple[Decision, ...]:
    validate_digest(plan_sha256)
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_DECISIONS_BYTES:
        fail()
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                           parse_constant=lambda _: fail())
    except (UnicodeError, ValueError, RecursionError):
        fail()
    if type(value) is not dict or set(value) != {
        "format", "version", "policy", "authority_verified", "plan_sha256", "decisions",
    }:
        fail()
    if (value["format"] != DECISIONS_FORMAT or type(value["version"]) is not int
            or value["version"] != 1 or value["policy"] != DECISIONS_POLICY
            or value["authority_verified"] is not False
            or validate_digest(value["plan_sha256"]) != plan_sha256):
        fail()
    rows = value["decisions"]
    if type(rows) is not list or len(rows) > MAX_CASES:
        fail()
    previous = ""
    output = []
    for row in rows:
        if type(row) is not dict or "case_id" not in row or "action" not in row:
            fail()
        case_id = validate_digest(row["case_id"])
        if case_id <= previous:
            fail()
        previous = case_id
        if row["action"] == "skip":
            if set(row) != {"case_id", "action"}:
                fail()
            output.append(Skip(case_id))
            continue
        if row["action"] != "relabel" or set(row) != {
            "case_id", "action", "target_review_confirmed", "question", "include_context",
            "label", "expected", "note",
        }:
            fail()
        if (row["target_review_confirmed"] is not True or type(row["include_context"]) is not bool
                or row["label"] not in LABELS or type(row["expected"]) is not list
                or len(row["expected"]) > MAX_EXPECTED):
            fail()
        expected = tuple(coordinate_from_wire(coordinate) for coordinate in row["expected"])
        if tuple(sorted(set(expected))) != expected or bool(expected) != (row["label"] ==
            "evidence"):
            fail()
        output.append(NewLabel(case_id, text(row["question"], 400, trimmed=True),
                               row["include_context"], row["label"], expected,
                               text(row["note"], 300, empty=True)))
    return tuple(output)


def emit_labels(
    plan: dict, decision_raw: bytes, target: Corpus, seeds: tuple[Seed, ...],
    parse_page: PageParser, label_policy: str,
) -> tuple[bytes | None, dict]:
    """Emit fresh labels only from explicit decisions against a recomputed plan.

    Never accept an arbitrary saved plan directly at a public boundary. The
    adapter recomputes it from the original labels and both exact snapshots.
    A human-confirmation checkbox is a claim, not proof of independence.
    """
    plan_sha = digest(canonical_json(plan))
    decisions = parse_decisions(decision_raw, plan_sha)
    if plan["right_snapshot_sha256"] != target.sha256:
        fail()
    documents, fragments = index_corpus(target)
    seed_by_id = {seed.case_id: seed for seed in seeds}
    case_by_id = {case["case_id"]: case for case in plan["cases"]}
    if set(seed_by_id) != set(case_by_id):
        fail()
    chosen = {decision.case_id: decision for decision in decisions}
    if not chosen.keys() <= case_by_id.keys():
        fail()
    rows = []
    summaries = []
    seen_new = set()
    for seed in seeds:
        case = case_by_id[seed.case_id]
        decision = chosen.get(seed.case_id)
        if decision is None or isinstance(decision, Skip):
            summaries.append({"case_id": seed.case_id, "state": "undecided" if decision is
                None else "skipped"})
            continue
        document = case["target_document_id"]
        if document is None or document not in documents:
            fail()
        page = page_for(decision.question, parse_page)
        validate_expected(decision.expected, document, decision.label, page, fragments)
        key = (document, decision.question, decision.include_context)
        if key in seen_new:
            fail()
        seen_new.add(key)
        rows.append({
            "document_id": document,
            "question": decision.question,
            "include_context": decision.include_context,
            "label": decision.label,
            "note": decision.note,
            "expected": [{"page": coordinate.page, "ordinal": coordinate.ordinal,
                          "text_sha256": fragments[coordinate].text_sha256} for coordinate \
                              in decision.expected],
        })
        summaries.append({
            "case_id": seed.case_id,
            "state": "relabeled",
            "document_id": document,
            "question_changed": decision.question != seed.question,
            "context_changed": decision.include_context != seed.include_context,
            "label_changed": decision.label != seed.label,
            "new_label": decision.label,
            "new_expected_count": len(decision.expected),
            "target_coverage_unlimited": documents[document].unlimited,
            "physical_page": page,
            "review_confirmation_claim": True,
        })
    output = None
    if rows:
        output = (json.dumps({
            "format": "noticebridge-collection-retrieval-labels",
            "version": 1,
            "policy": label_policy,
            "authority_verified": False,
            "source_ids": sorted(documents),
            "cases": rows,
        }, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if len(output) > MAX_LABEL_BYTES:
            fail()
    counts = Counter(row["state"] for row in summaries)
    return output, {
        "format": "noticebridge-collection-relabel-audit",
        "version": 1,
        "policy": "Fresh target labels only; no prior score or independent-review claim.",
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "target_label_independence_verified": False,
        "previous_labels_reused": False,
        "previous_evaluation_reused": False,
        "retrieval_replayed": False,
        "plan_sha256": plan_sha,
        "decisions_sha256": digest(decision_raw),
        "old_labels_sha256": plan["old_labels_sha256"],
        "target_snapshot_sha256": target.sha256,
        "new_labels_sha256": None if output is None else digest(output),
        "old_cases": len(seeds),
        "relabeled": counts["relabeled"],
        "skipped": counts["skipped"],
        "undecided": counts["undecided"],
        "new_positive_labels": sum(row["label"] == "evidence" for row in rows),
        "new_negative_labels": sum(row["label"] == "no_expected_match" for row in rows),
        "new_labels_with_limited_native_coverage": sum(
            row["state"] == "relabeled" and not row["target_coverage_unlimited"] for row \
                in summaries
        ),
        "cases": summaries,
    }
