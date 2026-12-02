"""Descriptive comparison of two recorded retrieval runs across relabeling.

The caller supplies independently audited observations and an explicit mapping
from old to new cases. Changing a question, target label or corpus makes a
controlled comparison impossible. Even identical inputs do not authenticate
an actual ranking execution. No answer-accuracy or improvement claim is made.
"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction

from .chat_collection_bundle import canonical_json, fail, validate_digest
from .chat_collection_relabel import LABELS, MAX_CASES, MAX_EXPECTED, Seed, text
from .chat_collection_relocation import Coordinate, validate_coordinate

MAX_REPORT_BYTES = 2 * 1024 * 1024
FORMAT = "noticebridge-collection-relabel-evaluation-comparison"
POLICY = "Descriptive paired recorded retrieval observations only; no controlled improvement claim."
COVERAGE = ("some_text", "partial", "no_indexed_text", "not_present", "not_indexed")
OUTCOMES = ("all_expected", "some_expected", "no_expected_retrieved",
            "expected_abstention", "unexpected_match")
DIRECTIONS = ("higher", "lower", "equal", "undefined")
METRICS = ("precision", "recall", "reciprocal_rank")
DRIFT = ("snapshot", "document", "question", "context", "page", "label_kind",
         "expected_coordinates", "expected_text_hashes", "coverage")


@dataclass(frozen=True)
class EvidencePin:
    coordinate: Coordinate
    text_sha256: str


@dataclass(frozen=True)
class RecordedCase:
    seed: Seed
    expected: tuple[EvidencePin, ...]
    page: int | None
    coverage: str
    retrieved_count: int
    correct_count: int
    first_hit_rank: int | None

    @property
    def case_id(self) -> str:
        return self.seed.case_id

    @property
    def expected_count(self) -> int:
        return len(self.expected)

    @property
    def outcome(self) -> str:
        if not self.expected_count:
            return "unexpected_match" if self.retrieved_count else "expected_abstention"
        if self.correct_count == self.expected_count:
            return "all_expected"
        return "some_expected" if self.correct_count else "no_expected_retrieved"

    def metric(self, name: str) -> Fraction | None:
        if name == "precision":
            return fraction(self.correct_count, self.retrieved_count)
        if name == "recall":
            return fraction(self.correct_count, self.expected_count)
        if name == "reciprocal_rank":
            if not self.expected_count:
                return None
            return Fraction(1, self.first_hit_rank) if self.first_hit_rank else Fraction(0)
        fail()

    def wire(self) -> dict:
        return {
            "case_id": self.case_id,
            "coverage": self.coverage,
            "outcome": self.outcome,
            "expected_count": self.expected_count,
            "retrieved_count": self.retrieved_count,
            "correct_count": self.correct_count,
            "first_hit_rank": self.first_hit_rank,
            **{metric: number(self.metric(metric)) for metric in METRICS},
        }


@dataclass(frozen=True)
class RecordedRun:
    snapshot_sha256: str
    labels_sha256: str
    report_sha256: str
    cases: tuple[RecordedCase, ...]


@dataclass(frozen=True)
class CasePair:
    old_case_id: str
    new_case_id: str


def integer(value, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        fail()
    return value


def fraction(numerator: int, denominator: int) -> Fraction | None:
    return Fraction(numerator, denominator) if denominator else None


def number(value: Fraction | None) -> int | float | None:
    if value is None:
        return None
    return value.numerator if value.denominator == 1 else float(value)


def validate_case(case: RecordedCase) -> None:
    if not isinstance(case, RecordedCase) or not isinstance(case.seed, Seed):
        fail()
    seed = case.seed
    validate_digest(seed.document_id)
    text(seed.question, 400, trimmed=True)
    if type(seed.include_context) is not bool or seed.label not in LABELS:
        fail()
    if case.page is not None:
        integer(case.page, 1, 80)
    if case.coverage not in COVERAGE:
        fail()
    if type(case.expected) is not tuple or len(case.expected) > MAX_EXPECTED:
        fail()
    if bool(case.expected) != (seed.label == "evidence"):
        fail()
    previous = None
    coordinates = []
    for pin in case.expected:
        if not isinstance(pin, EvidencePin):
            fail()
        coordinate = pin.coordinate
        validate_coordinate(coordinate)
        validate_digest(pin.text_sha256)
        if (coordinate.document_id != seed.document_id
                or case.page is not None and coordinate.page != case.page
                or previous is not None and coordinate <= previous):
            fail()
        coordinates.append(coordinate)
        previous = coordinate
    if tuple(coordinates) != seed.expected:
        fail()
    retrieved = integer(case.retrieved_count, 0, 6 if seed.include_context else 4)
    correct = integer(case.correct_count, 0, min(len(case.expected), retrieved))
    if correct:
        rank = integer(case.first_hit_rank, 1, retrieved)
        # At least `correct` hit positions must fit from the first hit onward.
        if rank > retrieved - correct + 1:
            fail()
    elif case.first_hit_rank is not None:
        fail()


def validate_run(run: RecordedRun) -> dict[str, RecordedCase]:
    if not isinstance(run, RecordedRun):
        fail()
    for value in (run.snapshot_sha256, run.labels_sha256, run.report_sha256):
        validate_digest(value)
    if type(run.cases) is not tuple or not 1 <= len(run.cases) <= MAX_CASES:
        fail()
    cases = {}
    for case in run.cases:
        validate_case(case)
        if case.case_id in cases:
            fail()
        cases[case.case_id] = case
    return cases


def validate_pairing(
    pairing: tuple[CasePair, ...], old: dict[str, RecordedCase], new: dict[str, RecordedCase],
) -> dict[str, str]:
    if type(pairing) is not tuple or len(pairing) != len(new):
        fail()
    used = set()
    result = {}
    for pair in pairing:
        if not isinstance(pair, CasePair):
            fail()
        a, b = validate_digest(pair.old_case_id), validate_digest(pair.new_case_id)
        if a not in old or b not in new or a in result or b in used:
            fail()
        result[a] = b
        used.add(b)
    if used != set(new):
        fail()
    return result


def direction(left: Fraction | None, right: Fraction | None) -> str:
    if left is None or right is None:
        return "undefined"
    return "higher" if right > left else "lower" if right < left else "equal"


def metric_delta(left: Fraction | None, right: Fraction | None) -> int | float | None:
    return None if left is None or right is None else number(right - left)


def drift_flags(left: RecordedCase, right: RecordedCase, same_snapshot: bool) -> dict[str, bool]:
    a, b = left.seed, right.seed
    # Coordinates compare separately from document identity. This distinguishes
    # a changed PDF fingerprint from a changed physical fragment location.
    def positions(case):
        return [(pin.coordinate.page, pin.coordinate.ordinal) for pin in case.expected]

    def hashes(case):
        return [pin.text_sha256 for pin in case.expected]

    return {
        "snapshot": not same_snapshot,
        "document": a.document_id != b.document_id,
        "question": a.question != b.question,
        "context": a.include_context != b.include_context,
        "page": left.page != right.page,
        "label_kind": a.label != b.label,
        "expected_coordinates": positions(left) != positions(right),
        "expected_text_hashes": hashes(left) != hashes(right),
        "coverage": left.coverage != right.coverage,
    }


def pair_row(left: RecordedCase, right: RecordedCase, same_snapshot: bool) -> dict:
    flags = drift_flags(left, right, same_snapshot)
    same_query = not any(flags[name] for name in ("question", "context", "page"))
    same_label = same_query and not any(flags[name] for name in (
        "document", "label_kind", "expected_coordinates", "expected_text_hashes",
    ))
    identical = same_label and not flags["snapshot"] and not flags["coverage"]
    metrics = {}
    for name in METRICS:
        a, b = left.metric(name), right.metric(name)
        metrics[name] = {"direction": direction(a, b), "delta": metric_delta(a, b)}
    return {
        "old_case_id": left.case_id,
        "new_case_id": right.case_id,
        "input_drift": flags,
        "same_query_definition": same_query,
        "same_pinned_label_definition": same_label,
        "same_snapshot_and_label_definition": identical,
        "old": left.wire(),
        "new": right.wire(),
        "recorded_metric_changes": metrics,
        "outcome_changed": left.outcome != right.outcome,
        "controlled_improvement_verified": False,
    }


def aggregate(cases: list[RecordedCase]) -> dict:
    expected = sum(case.expected_count for case in cases)
    retrieved = sum(case.retrieved_count for case in cases)
    correct = sum(case.correct_count for case in cases)
    evidence = [case for case in cases if case.expected_count]
    ranks = sum((case.metric("reciprocal_rank") for case in evidence), Fraction(0))
    outcomes = Counter(case.outcome for case in cases)
    return {
        "cases": len(cases),
        "evidence_cases": len(evidence),
        "negative_cases": len(cases) - len(evidence),
        "expected_fragments": expected,
        "retrieved_fragments": retrieved,
        "correct_fragments": correct,
        "micro_precision": number(fraction(correct, retrieved)),
        "micro_recall": number(fraction(correct, expected)),
        "mean_reciprocal_rank": number(ranks / len(evidence)) if evidence else None,
        "outcomes": dict.fromkeys(OUTCOMES, 0) | dict(outcomes),
        "incomplete_coverage_cases": sum(case.coverage != "some_text" for case in cases),
    }


def cohort(rows: list[tuple[RecordedCase, RecordedCase, dict]]) -> dict:
    old = [a for a, _, _ in rows]
    new = [b for _, b, _ in rows]
    directions = {}
    for name in METRICS:
        counts = Counter(row["recorded_metric_changes"][name]["direction"] for _, _, row in rows)
        directions[name] = dict.fromkeys(DIRECTIONS, 0) | dict(counts)
    transitions = Counter((a.outcome, b.outcome) for a, b, _ in rows)
    return {
        "pairs": len(rows),
        "old": aggregate(old),
        "new": aggregate(new),
        "recorded_metric_directions": directions,
        "outcome_transitions": [
            {"old": a, "new": b, "cases": count} for (a, b), count in sorted(transitions.items())
        ],
        "controlled_improvement_verified": False,
    }


def compare_recorded_runs(
    old_run: RecordedRun, new_run: RecordedRun, pairing: tuple[CasePair, ...], *,
    relabel_audit_sha256: str,
) -> dict:
    validate_digest(relabel_audit_sha256)
    old, new = validate_run(old_run), validate_run(new_run)
    mapping = validate_pairing(pairing, old, new)
    same_snapshot = old_run.snapshot_sha256 == new_run.snapshot_sha256
    rows = [(a, new[mapping[key]], pair_row(a, new[mapping[key]], same_snapshot))
            for key, a in old.items() if key in mapping]
    unchanged_query = [item for item in rows if item[2]["same_query_definition"]]
    unchanged_label = [item for item in rows if item[2]["same_pinned_label_definition"]]
    unchanged_snapshot = [item for item in rows if item[2]["same_snapshot_and_label_definition"]]
    result = {
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "retrieval_replayed": False,
        "reviewer_independence_verified": False,
        "controlled_improvement_verified": False,
        "previous_evaluation_reused": False,
        "relabel_audit_sha256": relabel_audit_sha256,
        "old_snapshot_sha256": old_run.snapshot_sha256,
        "new_snapshot_sha256": new_run.snapshot_sha256,
        "old_labels_sha256": old_run.labels_sha256,
        "new_labels_sha256": new_run.labels_sha256,
        "old_report_sha256": old_run.report_sha256,
        "new_report_sha256": new_run.report_sha256,
        "old_case_count": len(old),
        "new_case_count": len(new),
        "paired_case_count": len(rows),
        "unpaired_old_cases": [key for key in old if key not in mapping],
        "drift_counts": {name: sum(row["input_drift"][name] for _, _, row in rows) for
            name in DRIFT},
        "all_old_observations": aggregate(list(old.values())),
        "all_new_observations": aggregate(list(new.values())),
        "cohorts": {
            "all_pairs": cohort(rows),
            "same_query_definition": cohort(unchanged_query),
            "same_pinned_label_definition": cohort(unchanged_label),
            "same_snapshot_and_label_definition": cohort(unchanged_snapshot),
        },
        "cases": [row for _, _, row in rows],
    }
    if len(canonical_json(result)) > MAX_REPORT_BYTES:
        fail()
    return result
