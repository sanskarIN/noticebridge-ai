"""Deterministic evaluation helpers for the notice-intelligence benchmark corpus.

The benchmark is synthetic engineering evidence.  Passing it never establishes
real-world accuracy, issuer authenticity, legal effect, or release readiness.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from .extract import ExtractedDocument
from .notice_lifecycle import LifecycleEvent, extract_lifecycle_events
from .policy_rules import PolicyRule, extract_policy_rules

MAX_CASES = 2000


class EvaluationError(ValueError):
    """Invalid synthetic benchmark data or unsupported expected label."""


@dataclass(frozen=True)
class Metric:
    correct: int
    predicted: int
    expected: int
    precision: float | None
    recall: float | None


@dataclass(frozen=True)
class EvaluationResult:
    cases: int
    lifecycle: Metric
    policy: Metric
    exact_cases: int
    ambiguous_cases: int
    authority_verified: bool = False
    real_world_accuracy_established: bool = False

    def to_dict(self) -> dict:
        value = asdict(self)
        value["lifecycle"] = asdict(self.lifecycle)
        value["policy"] = asdict(self.policy)
        return value


def _rate(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else round(numerator / denominator, 6)


def _metric(correct: int, predicted: int, expected: int) -> Metric:
    return Metric(
        correct=correct,
        predicted=predicted,
        expected=expected,
        precision=_rate(correct, predicted),
        recall=_rate(correct, expected),
    )


def load_cases(path: Path) -> list[dict]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EvaluationError("Unable to read synthetic intelligence benchmark") from exc
    if type(raw) is not list or not 1 <= len(raw) <= MAX_CASES:
        raise EvaluationError("Synthetic intelligence benchmark has invalid case count")
    required = {
        "id",
        "domain",
        "original",
        "revised",
        "expected_kind",
        "expected_change",
        "expected_review_only",
    }
    seen: set[str] = set()
    for case in raw:
        if type(case) is not dict or case.keys() != required:
            raise EvaluationError("Synthetic intelligence case has invalid schema")
        if type(case["id"]) is not str or not case["id"] or case["id"] in seen:
            raise EvaluationError("Synthetic intelligence case has invalid identifier")
        seen.add(case["id"])
        if case["domain"] not in {"lifecycle", "policy"}:
            raise EvaluationError("Synthetic intelligence case has unsupported domain")
        if not isinstance(case["original"], list) or not isinstance(case["revised"], list):
            raise EvaluationError("Synthetic intelligence case source must be a line list")
        if not all(
            type(line) is str and 1 <= len(line) <= 1200
            for line in [*case["original"], *case["revised"]]
        ):
            raise EvaluationError("Synthetic intelligence case contains invalid source line")
        if type(case["expected_review_only"]) is not bool:
            raise EvaluationError("Synthetic intelligence case has invalid review flag")
    return raw


def _events(document: ExtractedDocument, domain: str) -> list[LifecycleEvent | PolicyRule]:
    if domain == "lifecycle":
        return list(extract_lifecycle_events(document))
    return list(extract_policy_rules(document))


def _signature(item: LifecycleEvent | PolicyRule) -> tuple[str, str]:
    value = item.date if isinstance(item, LifecycleEvent) else item.value
    canonical = value.canonical if value is not None else ""
    return item.kind, canonical or ""


def _expected_signature(case: dict) -> tuple[str, str]:
    return case["expected_kind"], case["expected_change"]


def evaluate_documents(cases: Iterable[dict], factory) -> EvaluationResult:
    """Evaluate extraction with a caller-provided synthetic document factory.

    ``factory(role, lines)`` must return an ``ExtractedDocument``.  Keeping the
    factory external lets tests use the repository's real PDF fixture builder
    while lightweight tools can construct line-level documents.
    """
    life_correct = life_predicted = life_expected = 0
    policy_correct = policy_predicted = policy_expected = 0
    exact = ambiguous = total = 0

    for case in cases:
        total += 1
        original = factory("original", case["original"])
        revised = factory("revised", case["revised"])
        original_items = _events(original, case["domain"])
        revised_items = _events(revised, case["domain"])
        predicted_items = [*original_items, *revised_items]
        predicted = len(predicted_items)
        expected = 2 if case["expected_kind"] else 0
        matches = sum(item.kind == case["expected_kind"] for item in predicted_items)
        review_only = any(item.status != "parsed" for item in predicted_items)
        case_exact = matches == expected and review_only == case["expected_review_only"]
        exact += int(case_exact)
        ambiguous += int(review_only)
        if case["domain"] == "lifecycle":
            life_correct += min(matches, expected)
            life_predicted += predicted
            life_expected += expected
        else:
            policy_correct += min(matches, expected)
            policy_predicted += predicted
            policy_expected += expected

    return EvaluationResult(
        cases=total,
        lifecycle=_metric(life_correct, life_predicted, life_expected),
        policy=_metric(policy_correct, policy_predicted, policy_expected),
        exact_cases=exact,
        ambiguous_cases=ambiguous,
    )
