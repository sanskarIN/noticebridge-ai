"""Frozen, inspectable question-to-evidence evaluation for NoticeBridge Q&A.

This is a deterministic *synthetic or manually labeled* evaluation harness. It
cannot establish real-world accuracy without independent source collection and
human adjudication. It never trains on test cases, fetches source documents,
or supplies an expected answer to the question engine.

Evaluate only immutable saved reports that pass the project's schema validator.
Every test case is read before execution, and score thresholds are fixed by
CLI flags or suite metadata (never selected after looking at test outcomes).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .chat_queries import MAX_QUESTION_CHARS, ask_report, index_report

MAX_CASES = 1000
MAX_SUITE_BYTES = 2 * 1024 * 1024
MAX_EXPECTED_IDS = 20
MAX_EXPECTED_CITATIONS = 30
MAX_CASE_ID_CHARS = 80
STATUS_VALUES = frozenset({"report_match", "summary", "review", "no_evidence"})


class EvaluationError(ValueError):
    """A sanitized test-suite or gating failure."""


@dataclass(frozen=True)
class CitationLabel:
    finding_id: str
    document_id: str
    page: int


@dataclass(frozen=True)
class EvaluationCase:
    id: str
    question: str
    expected_finding_ids: tuple[str, ...]
    expected_status: str
    expected_citations: tuple[CitationLabel, ...] = ()
    preceding_question: str | None = None
    note: str = ""


@dataclass(frozen=True)
class EvaluationSuite:
    suite_id: str
    source_kind: str
    source_fingerprints: tuple[str, str]
    cases: tuple[EvaluationCase, ...]
    minimum_exact_id_precision: float
    minimum_exact_id_recall: float
    maximum_false_assertions: int
    minimum_status_accuracy: float


@dataclass
class CaseResult:
    id: str
    expected_status: str
    actual_status: str
    status_correct: bool
    expected_count: int
    found_count: int
    matched_ids: int
    incorrect_ids: int
    missed_ids: int
    expected_citation_count: int
    citation_matches: int
    unsupported_citations: int
    missing_citations: int
    false_assertion: bool
    no_unauthorized_authority: bool
    elapsed_ms: float

    def to_json(self) -> dict[str, object]:
        return {
            "case_id": self.id,
            "expected_status": self.expected_status,
            "actual_status": self.actual_status,
            "status_correct": self.status_correct,
            "expected_ids": self.expected_count,
            "found_ids": self.found_count,
            "matched_ids": self.matched_ids,
            "incorrect_ids": self.incorrect_ids,
            "missed_ids": self.missed_ids,
            "expected_citations": self.expected_citation_count,
            "matched_citations": self.citation_matches,
            "unsupported_citations": self.unsupported_citations,
            "missing_citations": self.missing_citations,
            "false_assertion": self.false_assertion,
            "no_unauthorized_authority": self.no_unauthorized_authority,
            "elapsed_ms": round(self.elapsed_ms, 3),
        }


@dataclass
class EvaluationResult:
    suite_id: str
    source_kind: str
    total_cases: int
    status_accuracy: float
    exact_id_precision: float
    exact_id_recall: float
    citation_precision: float | None
    citation_recall: float | None
    false_assertion_count: int
    authority_violation_count: int
    abstained_cases: int
    passed: bool
    failures: list[str] = field(default_factory=list)
    cases: list[CaseResult] = field(default_factory=list)

    def to_json(self, *, include_cases: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "schema_version": 1,
            "type": "noticebridge-qa-evaluation-summary",
            "suite_id": self.suite_id,
            "source_kind": self.source_kind,
            "case_count": self.total_cases,
            "status_accuracy": round(self.status_accuracy, 6),
            "exact_id_precision": round(self.exact_id_precision, 6),
            "exact_id_recall": round(self.exact_id_recall, 6),
            "citation_precision": (
                None if self.citation_precision is None else round(self.citation_precision, 6)
            ),
            "citation_recall": (
                None if self.citation_recall is None else round(self.citation_recall, 6)
            ),
            "false_assertion_count": self.false_assertion_count,
            "authority_violation_count": self.authority_violation_count,
            "abstained_cases": self.abstained_cases,
            "passed": self.passed,
            "gate_failures": list(self.failures),
            "limitations": (
                "These results describe a specified test set and its annotations, not "
                "independent real-world policy accuracy or issuer authentication."
            ),
        }
        if include_cases:
            result["cases"] = [case.to_json() for case in self.cases]
        return result


def _pairs_no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise EvaluationError("Evaluation suite contains a duplicate JSON field.")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise EvaluationError("Evaluation suite contains non-finite numbers.")


def _float_within(value: object, *, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise EvaluationError(f"{label} must be a finite number between zero and one.")
    return float(value)


def _nonnegative_integer(value: object, label: str, maximum: int) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise EvaluationError(f"{label} must be a nonnegative integer at most {maximum}.")
    return value


def _safe_string(value: object, label: str, maximum: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise EvaluationError(f"{label} must contain 1 to {maximum} characters.")
    if any(ord(char) < 32 and char not in "\t\n" for char in value):
        raise EvaluationError(f"{label} contains unsupported control characters.")
    return value.strip()


def _expected_ids(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > MAX_EXPECTED_IDS:
        raise EvaluationError("expected_finding_ids must be a short list.")
    ids = tuple(_safe_string(item, "finding ID", 40) for item in value)
    if len(set(ids)) != len(ids):
        raise EvaluationError("Expected finding IDs may not be duplicated.")
    return ids


def _citations(value: object) -> tuple[CitationLabel, ...]:
    if not isinstance(value, list) or len(value) > MAX_EXPECTED_CITATIONS:
        raise EvaluationError("expected_citations must be a short list.")
    labels = []
    seen = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"finding_id", "document_id", "page"}:
            raise EvaluationError(
                "Expected citation must contain exact source ID, role and page keys."
            )
        finding_id = _safe_string(item["finding_id"], "citation finding ID", 40)
        role = item["document_id"]
        page = item["page"]
        if role not in ("original", "revised") or type(page) is not int or page < 1 or page > 80:
            raise EvaluationError("Expected citation has an unsupported document role or page.")
        label = CitationLabel(finding_id, role, page)
        if label in seen:
            raise EvaluationError("Expected citation labels may not be duplicated.")
        seen.add(label)
        labels.append(label)
    return tuple(labels)


def parse_suite(payload: object) -> EvaluationSuite:
    """Parse a fixed rubric; never adjust thresholds after observing answers."""
    if not isinstance(payload, dict):
        raise EvaluationError("Evaluation suite root must be an object.")
    allowed = {"suite_id", "source_kind", "source_fingerprints", "cases", "thresholds"}
    if set(payload) != allowed:
        raise EvaluationError("Evaluation suite has missing or unexpected root fields.")
    source_kind = payload["source_kind"]
    if source_kind not in ("fictional", "independently_labeled"):
        raise EvaluationError("Source kind must be fictional or independently_labeled.")
    fingerprints = payload["source_fingerprints"]
    if not isinstance(fingerprints, dict) or set(fingerprints) != {"original", "revised"}:
        raise EvaluationError("Suite fingerprints must include both PDF roles.")
    original_hash = fingerprints["original"]
    revised_hash = fingerprints["revised"]
    for fingerprint in (original_hash, revised_hash):
        if (
            not isinstance(fingerprint, str)
            or len(fingerprint) != 64
            or not all(char in "0123456789abcdef" for char in fingerprint)
        ):
            raise EvaluationError("Suite source fingerprints must be lowercase SHA-256 hashes.")
    thresholds = payload["thresholds"]
    if not isinstance(thresholds, dict) or set(thresholds) != {
        "minimum_exact_id_precision",
        "minimum_exact_id_recall",
        "maximum_false_assertions",
        "minimum_status_accuracy",
    }:
        raise EvaluationError("Suite thresholds are missing or contain unsupported keys.")
    cases = payload["cases"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise EvaluationError(f"Evaluation suite requires 1 to {MAX_CASES} cases.")
    normalized_cases = []
    case_ids = set()
    for data in cases:
        if not isinstance(data, dict):
            raise EvaluationError("Each evaluation case must be a JSON object.")
        allowed_case = {
            "id",
            "question",
            "expected_finding_ids",
            "expected_status",
            "expected_citations",
            "preceding_question",
            "note",
        }
        required_case = {"id", "question", "expected_finding_ids", "expected_status"}
        if not required_case.issubset(data) or not set(data).issubset(allowed_case):
            raise EvaluationError("Evaluation case contains missing or unsupported keys.")
        case_id = _safe_string(data["id"], "case ID", MAX_CASE_ID_CHARS)
        if case_id in case_ids:
            raise EvaluationError("Evaluation case IDs must be unique.")
        case_ids.add(case_id)
        question = _safe_string(data["question"], "question", MAX_QUESTION_CHARS)
        expected_status = data["expected_status"]
        if expected_status not in STATUS_VALUES:
            raise EvaluationError("Evaluation case has an unsupported expected status.")
        expected_ids = _expected_ids(data["expected_finding_ids"])
        expected_citations = _citations(data.get("expected_citations", []))
        if expected_status == "no_evidence" and (expected_ids or expected_citations):
            raise EvaluationError("An abstention cannot have expected factual citations.")
        if expected_status != "report_match" and expected_ids and expected_status != "review":
            raise EvaluationError("Non-evidence summary cases cannot require finding IDs.")
        if any(item.finding_id not in expected_ids for item in expected_citations):
            raise EvaluationError("Expected citations must refer to expected finding IDs.")
        preceding = data.get("preceding_question")
        if preceding is not None:
            preceding = _safe_string(preceding, "preceding question", MAX_QUESTION_CHARS)
        note = data.get("note", "")
        if not isinstance(note, str) or len(note) > 500:
            raise EvaluationError("Evaluation note is invalid or too long.")
        normalized_cases.append(
            EvaluationCase(
                case_id,
                question,
                expected_ids,
                expected_status,
                expected_citations,
                preceding,
                note,
            )
        )
    return EvaluationSuite(
        _safe_string(payload["suite_id"], "suite ID", 80),
        source_kind,
        (original_hash, revised_hash),
        tuple(normalized_cases),
        _float_within(thresholds["minimum_exact_id_precision"], label="minimum_exact_id_precision"),
        _float_within(thresholds["minimum_exact_id_recall"], label="minimum_exact_id_recall"),
        _nonnegative_integer(
            thresholds["maximum_false_assertions"], "maximum_false_assertions", MAX_CASES
        ),
        _float_within(thresholds["minimum_status_accuracy"], label="minimum_status_accuracy"),
    )


def load_suite(path: Path) -> EvaluationSuite:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_SUITE_BYTES + 1)
    except OSError as exc:
        raise EvaluationError("Could not read the evaluation suite.") from exc
    if not 0 < len(data) <= MAX_SUITE_BYTES:
        raise EvaluationError("Evaluation suite must be nonempty and at most 2 MiB.")
    try:
        payload = json.loads(
            data, object_pairs_hook=_pairs_no_duplicates, parse_constant=_reject_constant
        )
    except EvaluationError:
        raise
    except (ValueError, RecursionError, UnicodeDecodeError) as exc:
        raise EvaluationError("Evaluation suite is not valid JSON.") from exc
    return parse_suite(payload)


def _matches_report(report, suite: EvaluationSuite) -> bool:
    by_role = {item.id: item.sha256 for item in report.documents}
    return (
        by_role.get("original") == suite.source_fingerprints[0]
        and by_role.get("revised") == suite.source_fingerprints[1]
    )


def _case_evaluation(case: EvaluationCase, result, elapsed_ms: float) -> CaseResult:
    actual = set(result.finding_ids)
    expected = set(case.expected_finding_ids)
    expected_citations = set(case.expected_citations)
    actual_citations = set(
        CitationLabel(item.finding_id, item.role, item.page) for item in result.citations
    )
    match_count = len(actual & expected)
    citation_match = len(actual_citations & expected_citations)
    # For an expected abstention, any sourced answer counts as unsupported.
    false_assertion = case.expected_status == "no_evidence" and bool(
        actual or actual_citations or result.status == "report_match"
    )
    serialized = result.to_json()
    return CaseResult(
        case.id,
        case.expected_status,
        result.status,
        result.status == case.expected_status,
        len(expected),
        len(actual),
        match_count,
        len(actual - expected),
        len(expected - actual),
        len(expected_citations),
        citation_match,
        len(actual_citations - expected_citations),
        len(expected_citations - actual_citations),
        false_assertion,
        serialized["authority_verified"] is False,
        elapsed_ms,
    )


def _ratio(numerator: int, denominator: int, *, empty: float = 1.0) -> float:
    return numerator / denominator if denominator else empty


def evaluate(report, suite: EvaluationSuite) -> EvaluationResult:
    """Run questions without ever passing labels or notes to the Q&A engine."""
    if not _matches_report(report, suite):
        raise EvaluationError("Evaluation suite fingerprints do not match the saved source report.")
    index = index_report(report)
    cases = []
    for case in suite.cases:
        started = time.perf_counter()
        answer = ask_report(
            report, case.question, previous_question=case.preceding_question, search_index=index
        )
        elapsed = (time.perf_counter() - started) * 1000
        cases.append(_case_evaluation(case, answer, elapsed))
    statuses_correct = sum(case.status_correct for case in cases)
    found_ids = sum(case.found_count for case in cases)
    expected_ids = sum(case.expected_count for case in cases)
    id_matches = sum(case.matched_ids for case in cases)
    expected_citations = sum(case.expected_citation_count for case in cases)
    # Cases without citation labels are excluded from citation scoring; a suite
    # must explicitly annotate citations to claim a citation metric.
    cited_cases = {case.id for case in suite.cases if case.expected_citations}
    citation_matches = sum(case.citation_matches for case in cases if case.id in cited_cases)
    cited_found = sum(
        case.citation_matches + case.unsupported_citations
        for case in cases
        if case.id in cited_cases
    )
    false_assertions = sum(case.false_assertion for case in cases)
    authority_violations = sum(not case.no_unauthorized_authority for case in cases)
    precision = _ratio(id_matches, found_ids)
    recall = _ratio(id_matches, expected_ids)
    citation_precision = None if not cited_cases else _ratio(citation_matches, cited_found)
    citation_recall = None if not cited_cases else _ratio(citation_matches, expected_citations)
    status_accuracy = _ratio(statuses_correct, len(cases))
    failures = []
    if precision < suite.minimum_exact_id_precision:
        failures.append("Finding-ID precision below the predeclared minimum")
    if recall < suite.minimum_exact_id_recall:
        failures.append("Finding-ID recall below the predeclared minimum")
    if false_assertions > suite.maximum_false_assertions:
        failures.append("Unsupported answers exceeded the predeclared limit")
    if status_accuracy < suite.minimum_status_accuracy:
        failures.append("Answer-status accuracy below the predeclared minimum")
    if authority_violations:
        failures.append("Answer payload asserted official authority")
    return EvaluationResult(
        suite.suite_id,
        suite.source_kind,
        len(cases),
        status_accuracy,
        precision,
        recall,
        citation_precision,
        citation_recall,
        false_assertions,
        authority_violations,
        sum(case.actual_status == "no_evidence" for case in cases),
        not failures,
        failures,
        cases,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Validated saved NoticeBridge report JSON")
    parser.add_argument("suite", type=Path, help="Frozen JSON evaluation cases + thresholds")
    parser.add_argument(
        "--include-case-metrics",
        action="store_true",
        help="Include case-level IDs and counts, never source quotations",
    )
    args = parser.parse_args(argv)
    try:
        from .chat_cli import QueryCliError, _load_validated_report

        report = _load_validated_report(args.report)
        suite = load_suite(args.suite)
        result = evaluate(report, suite)
    except (EvaluationError, QueryCliError) as exc:
        print(f"Evaluation failed: {str(exc)[:240]}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            result.to_json(include_cases=args.include_case_metrics),
            ensure_ascii=True,
            sort_keys=True,
        )
    )
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
