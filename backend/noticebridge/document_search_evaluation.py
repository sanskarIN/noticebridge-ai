"""Frozen label evaluation for offline full-PDF source excerpt retrieval.

Use *only* a predeclared synthetic or independently annotated evaluation set.
The evaluator measures exact PDF role/page citations, abstentions and cases;
it does not attest a notice's legal meaning, issuer authority, or real-world
accuracy. A green gate describes a finite label set, never a deployed system.

Usage:
  python -m noticebridge.document_search_evaluation report.json old.pdf new.pdf \\
      --suite frozen-source-evaluation.json --summary-json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .document_search import SearchAnswer

MAX_SUITE_BYTES = 128 * 1024
MAX_CASES = 20
MAX_CASE_ID_LENGTH = 80
MAX_LABELS_PER_CASE = 16
MAX_EVALUATION_PRECISION = 6


class SearchEvaluationError(ValueError):
    """Do not include PDF quotations, question content or private filesystem paths."""


@dataclass(frozen=True)
class LabeledPage:
    document_id: str
    page: int


@dataclass(frozen=True)
class FrozenSourceCase:
    id: str
    question: str
    expected_pages: tuple[LabeledPage, ...]
    expected_status: str


@dataclass(frozen=True)
class FrozenSourceSuite:
    suite_id: str
    source_kind: str
    source_sha256: tuple[str, str]
    cases: tuple[FrozenSourceCase, ...]
    minimum_precision: float
    minimum_recall: float
    minimum_status_accuracy: float
    maximum_wrong_page_citations: int


@dataclass(frozen=True)
class CaseScore:
    id: str
    status_correct: bool
    expected_status: str
    actual_status: str
    expected_pages: int
    retrieved_pages: int
    true_positive_pages: int
    false_positive_pages: int
    missing_pages: int
    exactly_matched: bool


def _unique_pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in items:
        if key in result:
            raise SearchEvaluationError("Evaluation suite contains duplicate JSON keys.")
        result[key] = value
    return result


def _nonfinite(_: str) -> None:
    raise SearchEvaluationError("Evaluation suite contains an invalid number.")


def _finite_float(token: str) -> float:
    number = float(token)
    if not math.isfinite(number):
        raise SearchEvaluationError("Evaluation suite contains an invalid number.")
    return number


def _required_object(value: object, keys: set[str], error: str) -> dict:
    if type(value) is not dict or value.keys() != keys:
        raise SearchEvaluationError(error)
    return value


def _rate(value: object, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise SearchEvaluationError(f"The {label} threshold must be between 0 and 1.")
    return float(value)


def load_frozen_suite(path: Path, report) -> FrozenSourceSuite:
    """Validate complete JSON and source identity *before* running the engine."""
    if path.suffix.casefold() != ".json":
        raise SearchEvaluationError("Evaluation suite must be a .json file.")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_SUITE_BYTES + 1)
    except OSError as exc:
        raise SearchEvaluationError("Could not read the frozen evaluation suite.") from exc
    if not 0 < len(raw) <= MAX_SUITE_BYTES:
        raise SearchEvaluationError("Frozen evaluation suite must be under 128 KiB.")
    try:
        data = json.loads(
            raw,
            object_pairs_hook=_unique_pairs,
            parse_constant=_nonfinite,
            parse_float=_finite_float,
        )
    except SearchEvaluationError:
        raise
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise SearchEvaluationError("Evaluation suite is not valid JSON.") from exc
    document = _required_object(
        data,
        {
            "schema_version",
            "suite_id",
            "source_kind",
            "source_sha256",
            "acceptance",
            "cases",
        },
        "Invalid evaluation suite envelope.",
    )
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise SearchEvaluationError("Unsupported evaluation suite version.")
    name = document["suite_id"]
    if type(name) is not str or not 1 <= len(name.strip()) <= 80:
        raise SearchEvaluationError("Evaluation suite identifier is invalid.")
    kind = document["source_kind"]
    if type(kind) is not str or kind not in ("synthetic", "manually_labeled"):
        raise SearchEvaluationError("Evaluation source kind must be declared.")
    fingerprints = _required_object(
        document["source_sha256"],
        {"original", "revised"},
        "Evaluation suite source hashes are invalid.",
    )
    if len(report.documents) != 2 or [d.id for d in report.documents] != ["original", "revised"]:
        raise SearchEvaluationError("The saved comparison source order is invalid.")
    for source in report.documents:
        if fingerprints[source.id] != source.sha256:
            raise SearchEvaluationError("Frozen evaluation suite uses different source PDF bytes.")
    acceptance = _required_object(
        document["acceptance"],
        {
            "minimum_precision",
            "minimum_recall",
            "minimum_status_accuracy",
            "maximum_wrong_page_citations",
        },
        "Evaluation acceptance thresholds must be declared before running.",
    )
    maximum_wrong = acceptance["maximum_wrong_page_citations"]
    if type(maximum_wrong) is not int or not 0 <= maximum_wrong <= 20 * 16:
        raise SearchEvaluationError("Wrong-page citation budget must be between 0 and 320.")
    rows = document["cases"]
    if type(rows) is not list or not 1 <= len(rows) <= MAX_CASES:
        raise SearchEvaluationError("Frozen evaluation suite must have 1 to 20 cases.")
    cases = []
    seen_case_ids = set()
    pages = {source.id: source.page_count for source in report.documents}
    for row in rows:
        case = _required_object(
            row,
            {
                "id",
                "question",
                "expected_status",
                "expected_pages",
            },
            "Invalid evaluation case envelope.",
        )
        case_id = case["id"]
        question = case["question"]
        expected_status = case["expected_status"]
        if (
            type(case_id) is not str
            or not 0 < len(case_id) <= MAX_CASE_ID_LENGTH
            or case_id in seen_case_ids
        ):
            raise SearchEvaluationError("Evaluation case ID is invalid or repeated.")
        if type(question) is not str or not question.strip() or len(question) > 500:
            raise SearchEvaluationError("Evaluation question must be 1 to 500 characters.")
        if type(expected_status) is not str or expected_status not in ("matches", "no_evidence"):
            raise SearchEvaluationError("Evaluation status label is invalid.")
        raw_labels = case["expected_pages"]
        if type(raw_labels) is not list or len(raw_labels) > MAX_LABELS_PER_CASE:
            raise SearchEvaluationError("A case can label at most 16 source pages.")
        labels = []
        seen_pages = set()
        for raw_label in raw_labels:
            label = _required_object(
                raw_label, {"document_id", "page"}, "Invalid source page label."
            )
            role, page = label["document_id"], label["page"]
            if (
                type(role) is not str
                or role not in pages
                or type(page) is not int
                or not 1 <= page <= pages[role]
                or (role, page) in seen_pages
            ):
                raise SearchEvaluationError("Source page label is duplicated or out of range.")
            seen_pages.add((role, page))
            labels.append(LabeledPage(document_id=role, page=page))
        if (expected_status == "matches") != bool(labels):
            raise SearchEvaluationError("A match label must identify at least one source page.")
        cases.append(
            FrozenSourceCase(
                id=case_id,
                question=question,
                expected_pages=tuple(labels),
                expected_status=expected_status,
            )
        )
        seen_case_ids.add(case_id)
    return FrozenSourceSuite(
        suite_id=name,
        source_kind=kind,
        source_sha256=(fingerprints["original"], fingerprints["revised"]),
        cases=tuple(cases),
        minimum_precision=_rate(acceptance["minimum_precision"], "precision"),
        minimum_recall=_rate(acceptance["minimum_recall"], "recall"),
        minimum_status_accuracy=_rate(acceptance["minimum_status_accuracy"], "status accuracy"),
        maximum_wrong_page_citations=maximum_wrong,
    )


def _page_keys(answer: SearchAnswer) -> set[tuple[str, int]]:
    return {(hit.document_id, hit.page) for hit in answer.hits}


def _rate_score(numerator: int, denominator: int) -> float:
    return 1.0 if denominator == 0 else round(numerator / denominator, MAX_EVALUATION_PRECISION)


def score_frozen_suite(
    suite: FrozenSourceSuite,
    results: list[SearchAnswer],
) -> dict[str, Any]:
    """Micro-role/page precision and recall with explicit abstention accounting."""
    if len(results) != len(suite.cases):
        raise SearchEvaluationError("Evaluation produced the wrong number of results.")
    cases = []
    tp = fp = fn = correct_status = false_abstain = unsupported_citation = 0
    for expected, answer in zip(suite.cases, results, strict=True):
        if answer.question != expected.question.strip():
            raise SearchEvaluationError("Evaluation engine changed the frozen question.")
        if answer.authority_verified or answer.comparison_verified:
            raise SearchEvaluationError("Evaluation output claimed unsupported verification.")
        predicted = _page_keys(answer)
        expected_pages = {(item.document_id, item.page) for item in expected.expected_pages}
        true_positive = len(predicted & expected_pages)
        false_positive = len(predicted - expected_pages)
        missed = len(expected_pages - predicted)
        status_is_right = (
            answer.status == expected.expected_status
            or answer.status == "limited"
            and expected.expected_status == "matches"
        )
        if not predicted and expected_pages:
            false_abstain += 1
        if predicted and not expected_pages:
            unsupported_citation += len(predicted)
        correct_status += int(status_is_right)
        tp += true_positive
        fp += false_positive
        fn += missed
        cases.append(
            CaseScore(
                id=expected.id,
                status_correct=status_is_right,
                expected_status=expected.expected_status,
                actual_status=answer.status,
                expected_pages=len(expected_pages),
                retrieved_pages=len(predicted),
                true_positive_pages=true_positive,
                false_positive_pages=false_positive,
                missing_pages=missed,
                exactly_matched=predicted == expected_pages and status_is_right,
            )
        )
    precision = _rate_score(tp, tp + fp)
    recall = _rate_score(tp, tp + fn)
    accuracy = _rate_score(correct_status, len(suite.cases))
    passed = (
        precision >= suite.minimum_precision
        and recall >= suite.minimum_recall
        and accuracy >= suite.minimum_status_accuracy
        and fp <= suite.maximum_wrong_page_citations
    )
    return {
        "schema_version": 1,
        "type": "noticebridge-source-text-synthetic-or-manual-evaluation",
        "suite_id": suite.suite_id,
        "source_kind": suite.source_kind,
        "source_sha256": {
            "original": suite.source_sha256[0],
            "revised": suite.source_sha256[1],
        },
        "case_count": len(suite.cases),
        "matched_page_labels": tp,
        "wrong_page_citations": fp,
        "missed_page_labels": fn,
        "false_abstentions": false_abstain,
        "citations_without_expected_labels": unsupported_citation,
        "precision": precision,
        "recall": recall,
        "status_accuracy": accuracy,
        "exact_case_matches": sum(item.exactly_matched for item in cases),
        "thresholds": {
            "minimum_precision": suite.minimum_precision,
            "minimum_recall": suite.minimum_recall,
            "minimum_status_accuracy": suite.minimum_status_accuracy,
            "maximum_wrong_page_citations": suite.maximum_wrong_page_citations,
        },
        "passed_predeclared_gates": passed,
        "authority_verified": False,
        "real_world_accuracy_claimed": False,
        "notes": (
            "Scores reflect only declared source-role/page labels in this suite. "
            "They are not evidence of real-world accuracy, official issuer authority, "
            "or whether a policy interpretation is correct."
        ),
        "cases": [
            {
                "id": item.id,
                "status_correct": item.status_correct,
                "expected_status": item.expected_status,
                "actual_status": item.actual_status,
                "expected_pages": item.expected_pages,
                "retrieved_pages": item.retrieved_pages,
                "true_positive_pages": item.true_positive_pages,
                "false_positive_pages": item.false_positive_pages,
                "missing_pages": item.missing_pages,
                "exactly_matched": item.exactly_matched,
            }
            for item in cases
        ],
    }


def evaluate(report, original: bytes, revised: bytes, suite: FrozenSourceSuite) -> dict:
    from .document_search_process import run_isolated_document_search

    first, second = report.documents
    answers = run_isolated_document_search(
        original,
        revised,
        original_sha256=first.sha256,
        revised_sha256=second.sha256,
        original_filename=first.filename,
        revised_filename=second.filename,
        original_pages=first.page_count,
        revised_pages=second.page_count,
        questions=[item.question for item in suite.cases],
    )
    return score_frozen_suite(suite, answers)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Source-matched saved comparison JSON")
    parser.add_argument("original", type=Path, help="Original PDF bytes")
    parser.add_argument("revised", type=Path, help="Revised PDF bytes")
    parser.add_argument("--suite", required=True, type=Path, help="Predeclared labeled JSON suite")
    parser.add_argument("--summary-json", action="store_true", help="Quote-free JSON evaluation")
    args = parser.parse_args(argv)
    try:
        from .document_search_cli import _read_report, _read_source
        from .document_search_process import SearchWorkerError

        report = _read_report(args.report)
        suite = load_frozen_suite(args.suite, report)
        original = _read_source(args.original, "original")
        revised = _read_source(args.revised, "revised")
        result = evaluate(report, original, revised, suite)
    except (SearchEvaluationError, SearchWorkerError, ValueError) as exc:
        # Do not print an underlying PyMuPDF exception, PDF quotation or question.
        message = (
            str(exc)
            if isinstance(exc, SearchEvaluationError)
            else "Source PDFs, saved report, or evaluation worker could not be verified."
        )
        print(f"Evaluation failed: {message}", file=sys.stderr)
        return 2
    if args.summary_json:
        print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    else:
        print(
            f"Frozen source-text evaluation ({suite.source_kind}): "
            f"{result['case_count']} cases, {result['matched_page_labels']} exact page hits, "
            f"{result['wrong_page_citations']} wrong page citations; "
            f"gate: {'PASS' if result['passed_predeclared_gates'] else 'FAIL'}."
        )
        print("These finite-suite scores do not establish official or real-world accuracy.")
    return 0 if result["passed_predeclared_gates"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
