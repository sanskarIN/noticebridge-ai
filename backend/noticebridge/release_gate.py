"""Conservative, deterministic acceptance audit for NoticeBridge candidates.

This module does NOT grant release permission. It evaluates declared threshold
and evidence metadata against a frozen local registry and independently recorded
reviewer judgments. The evidence may be self-attested, synthetic, incomplete or
supplied by a different program version. Every exported report explicitly states
that authenticity, human identity, real-world accuracy, and deployment security
are NOT established by the automated gate.

The same acceptance plan is an immutable input to repeated assessments. A
minimum may be set only in that plan, not supplied dynamically from the test
results. Changing the plan changes its digest and must be disclosed.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any

from .corpus_registry import CorpusRegistry, audit_registry, corpus_digest, validate_registry
from .review_wire import (
    canonical_digest,
    sha256_field,
    text_field,
)

PLAN_KIND = "noticebridge-release-gate-plan"
REPORT_KIND = "noticebridge-release-gate-assessment"
CANDIDATE_KIND = "noticebridge-local-candidate-evidence"
REQUIRED_CI_JOBS = (
    "linux_backend",
    "windows_backend",
    "frontend_build",
    "chromium_browser",
)
CI_STATES = frozenset({"passed", "failed", "not_run"})
RELEASE_GATES = (
    "frozen_source_registry",
    "independent_heldout_cohort",
    "distinct_source_issuers",
    "explicit_source_permissions",
    "cross_cohort_near_duplicates",
    "minimum_reviewed_cases",
    "review_disagreement_limit",
    "independent_review_pairing",
    "minimum_confirmed_pair_precision",
    "minimum_material_change_recall",
    "unsupported_confirmed_changes",
    "question_answering_precision",
    "question_answering_recall",
    "question_source_citations",
    "local_source_search_precision",
    "local_source_search_recall",
    "local_source_search_wrong_pages",
    "required_ci_jobs",
    "manual_windows_smoke_test",
    "threat_model_review",
    "demo_permissions",
)
MAX_REVIEW_REPORTS = 500
MAX_CASES = 200000
MAX_GATE_NOTE = 800


class ReleaseGateError(ValueError):
    """Redacted validation or consistency failure, safe for CLI display."""


@dataclass(frozen=True)
class Thresholds:
    min_heldout_event_families: int
    min_heldout_issuers: int
    min_independently_reviewed_cases: int
    max_unresolved_human_cases: int
    max_cross_cohort_near_duplicate_pairs: int
    min_confirmed_pair_precision: float
    min_material_change_recall: float
    max_unsupported_confirmed_changes: int
    min_question_precision: float
    min_question_recall: float
    min_question_citation_precision: float
    min_source_search_precision: float
    min_source_search_recall: float
    max_wrong_source_pages: int
    require_manual_windows_smoke: bool
    require_threat_model_review: bool
    require_demo_permissions: bool
    require_four_ci_jobs: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReleasePlan:
    kind: str
    schema_version: int
    corpus_sha256: str
    candidate_reference: str
    thresholds: Thresholds
    operator_predeclared: bool
    note: str
    approved_for_release: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "schema_version": self.schema_version,
            "corpus_sha256": self.corpus_sha256,
            "candidate_reference": self.candidate_reference,
            "thresholds": self.thresholds.to_dict(),
            "operator_predeclared": self.operator_predeclared,
            "note": self.note,
            "approved_for_release": False,
        }


@dataclass(frozen=True)
class PairMetrics:
    evaluated: int
    human_material_changes: int
    machine_confirmed_changes: int
    true_positive: int
    false_positive: int
    false_negative: int
    true_negative: int
    machine_abstentions: int
    ambiguous_excluded: int
    precision: float | None
    recall: float | None
    reviewer_identity_verified: bool = False
    official_source_authenticated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GateResult:
    gate: str
    passed: bool
    observed: int | float | bool | None
    required: int | float | bool
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _rate(value: object, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ReleaseGateError(f"Invalid {label} threshold")
    return float(value)


def _whole(value: object, label: str, maximum: int) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise ReleaseGateError(f"Invalid {label} threshold")
    return value


def _bool(value: object, label: str) -> bool:
    if type(value) is not bool:
        raise ReleaseGateError(f"Invalid {label} flag")
    return value


def thresholds_from_wire(raw: object) -> Thresholds:
    keys = set(Thresholds.__dataclass_fields__)
    if type(raw) is not dict or raw.keys() != keys:
        raise ReleaseGateError("Release threshold plan has missing or extra fields")
    whole = (
        ("min_heldout_event_families", 1200),
        ("min_heldout_issuers", 200),
        ("min_independently_reviewed_cases", MAX_CASES),
        ("max_unresolved_human_cases", MAX_CASES),
        ("max_cross_cohort_near_duplicate_pairs", 1000),
        ("max_unsupported_confirmed_changes", MAX_CASES),
        ("max_wrong_source_pages", MAX_CASES),
    )
    rate = (
        "min_confirmed_pair_precision",
        "min_material_change_recall",
        "min_question_precision",
        "min_question_recall",
        "min_question_citation_precision",
        "min_source_search_precision",
        "min_source_search_recall",
    )
    flags = (
        "require_manual_windows_smoke",
        "require_threat_model_review",
        "require_demo_permissions",
        "require_four_ci_jobs",
    )
    normalized = {key: _whole(raw[key], key, max_value) for key, max_value in whole}
    normalized.update({key: _rate(raw[key], key) for key in rate})
    normalized.update({key: _bool(raw[key], key) for key in flags})
    return Thresholds(**normalized)


def default_thresholds() -> Thresholds:
    """Illustrative conservative gates; not a claim of validated performance."""
    return Thresholds(
        min_heldout_event_families=5,
        min_heldout_issuers=2,
        min_independently_reviewed_cases=30,
        max_unresolved_human_cases=0,
        max_cross_cohort_near_duplicate_pairs=0,
        min_confirmed_pair_precision=0.95,
        min_material_change_recall=0.80,
        max_unsupported_confirmed_changes=0,
        min_question_precision=0.95,
        min_question_recall=0.80,
        min_question_citation_precision=0.98,
        min_source_search_precision=0.95,
        min_source_search_recall=0.80,
        max_wrong_source_pages=0,
        require_manual_windows_smoke=True,
        require_threat_model_review=True,
        require_demo_permissions=True,
        require_four_ci_jobs=True,
    )


def make_plan(
    registry: CorpusRegistry,
    *,
    candidate_reference: str,
    note: str = "",
    thresholds: Thresholds | None = None,
) -> ReleasePlan:
    validate_registry(registry)
    if registry.state != "frozen":
        raise ReleaseGateError("Acceptance plan requires a frozen source registry")
    reference = text_field(candidate_reference, label="candidate reference", limit=150)
    note = text_field(note, label="assessment rationale", limit=MAX_GATE_NOTE, allow_empty=True)
    required = thresholds or default_thresholds()
    normalized = thresholds_from_wire(required.to_dict())
    return ReleasePlan(
        kind=PLAN_KIND,
        schema_version=1,
        corpus_sha256=corpus_digest(registry),
        candidate_reference=reference,
        thresholds=normalized,
        operator_predeclared=True,
        note=note,
    )


def load_plan(raw: object) -> ReleasePlan:
    fields = {
        "kind",
        "schema_version",
        "corpus_sha256",
        "candidate_reference",
        "thresholds",
        "operator_predeclared",
        "note",
        "approved_for_release",
    }
    if type(raw) is not dict or raw.keys() != fields:
        raise ReleaseGateError("Invalid acceptance plan envelope")
    if (
        raw["kind"] != PLAN_KIND
        or type(raw["schema_version"]) is not int
        or raw["schema_version"] != 1
    ):
        raise ReleaseGateError("Unsupported acceptance plan version")
    if raw["operator_predeclared"] is not True or raw["approved_for_release"] is not False:
        raise ReleaseGateError("Acceptance plan cannot authorize a release")
    sha = sha256_field(raw["corpus_sha256"], label="source corpus fingerprint")
    reference = text_field(raw["candidate_reference"], label="candidate reference", limit=150)
    note = text_field(
        raw["note"], label="assessment rationale", limit=MAX_GATE_NOTE, allow_empty=True
    )
    thresholds = thresholds_from_wire(raw["thresholds"])
    return ReleasePlan(PLAN_KIND, 1, sha, reference, thresholds, True, note)


def plan_digest(plan: ReleasePlan) -> str:
    load_plan(plan.to_dict())
    return canonical_digest(plan.to_dict())


def blank_candidate(*, plan: ReleasePlan, registry: CorpusRegistry) -> dict[str, Any]:
    """Provide empty evidence fields; no check is automatically marked passed."""
    if plan.corpus_sha256 != corpus_digest(registry):
        raise ReleaseGateError("Plan is bound to a different source registry")
    return {
        "kind": CANDIDATE_KIND,
        "schema_version": 1,
        "plan_sha256": plan_digest(plan),
        "corpus_sha256": plan.corpus_sha256,
        "candidate_reference": plan.candidate_reference,
        "ci_jobs": {job: "not_run" for job in REQUIRED_CI_JOBS},
        "manual_windows_smoke": False,
        "threat_model_manually_reviewed": False,
        "demo_reuse_permissions_checked": False,
        "question_evaluation": {
            "measured": False,
            "exact_id_precision": None,
            "exact_id_recall": None,
            "citation_precision": None,
            "authority_violation_count": 0,
        },
        "source_search_evaluation": {
            "measured": False,
            "exact_page_precision": None,
            "exact_page_recall": None,
            "wrong_page_citations": 0,
        },
        "evidence_self_attested": True,
        "engineer_release_approved": False,
    }


def validate_candidate(raw: object, *, plan: ReleasePlan) -> dict[str, Any]:
    expected = {
        "kind",
        "schema_version",
        "plan_sha256",
        "corpus_sha256",
        "candidate_reference",
        "ci_jobs",
        "manual_windows_smoke",
        "threat_model_manually_reviewed",
        "demo_reuse_permissions_checked",
        "question_evaluation",
        "source_search_evaluation",
        "evidence_self_attested",
        "engineer_release_approved",
    }
    if type(raw) is not dict or raw.keys() != expected:
        raise ReleaseGateError("Invalid candidate evidence envelope")
    if (
        raw["kind"] != CANDIDATE_KIND
        or type(raw["schema_version"]) is not int
        or raw["schema_version"] != 1
    ):
        raise ReleaseGateError("Unsupported candidate evidence version")
    if (
        raw["plan_sha256"] != plan_digest(plan)
        or raw["corpus_sha256"] != plan.corpus_sha256
        or raw["candidate_reference"] != plan.candidate_reference
    ):
        raise ReleaseGateError("Candidate evidence does not match the predeclared plan")
    if raw["evidence_self_attested"] is not True or raw["engineer_release_approved"] is not False:
        raise ReleaseGateError(
            "Candidate cannot claim validated identity or automatic release approval"
        )
    jobs = raw["ci_jobs"]
    if (
        type(jobs) is not dict
        or jobs.keys() != set(REQUIRED_CI_JOBS)
        or any(type(item) is not str or item not in CI_STATES for item in jobs.values())
    ):
        raise ReleaseGateError("Invalid candidate CI job status claims")
    for key in (
        "manual_windows_smoke",
        "threat_model_manually_reviewed",
        "demo_reuse_permissions_checked",
    ):
        _bool(raw[key], key)
    qa = raw["question_evaluation"]
    if type(qa) is not dict or qa.keys() != {
        "measured",
        "exact_id_precision",
        "exact_id_recall",
        "citation_precision",
        "authority_violation_count",
    }:
        raise ReleaseGateError("Invalid question evaluation evidence schema")
    _bool(qa["measured"], "question evaluation measured")
    for key in ("exact_id_precision", "exact_id_recall", "citation_precision"):
        if qa["measured"]:
            _rate(qa[key], key)
        elif qa[key] is not None:
            raise ReleaseGateError("Unmeasured question evaluation cannot declare a score")
    _whole(qa["authority_violation_count"], "authority violations", MAX_CASES)
    search = raw["source_search_evaluation"]
    if type(search) is not dict or search.keys() != {
        "measured",
        "exact_page_precision",
        "exact_page_recall",
        "wrong_page_citations",
    }:
        raise ReleaseGateError("Invalid source-search evaluation evidence schema")
    _bool(search["measured"], "source search measured")
    for key in ("exact_page_precision", "exact_page_recall"):
        if search["measured"]:
            _rate(search[key], key)
        elif search[key] is not None:
            raise ReleaseGateError("Unmeasured source search cannot declare a score")
    _whole(search["wrong_page_citations"], "wrong page citations", MAX_CASES)
    return raw


def _source_hashes(reconciliation: dict[str, Any]) -> tuple[str, str]:
    fingerprints = reconciliation.get("source_fingerprints")
    if type(fingerprints) is not dict or fingerprints.keys() != {"original", "revised"}:
        raise ReleaseGateError("Review source identity metadata is missing")
    return (
        sha256_field(fingerprints["original"], label="review source"),
        sha256_field(fingerprints["revised"], label="review source"),
    )


def score_pair_labels(
    reconciliations: list[dict[str, Any]], registry: CorpusRegistry
) -> PairMetrics:
    """Score only resolved manual labels against recorded machine statuses.

    An abstention counts against recall, not false-positive precision. Missing
    coordinator keys are excluded and counted as ambiguous, never as correct.
    Human labels are self-attested; they are not verified official ground truth.
    """
    if type(reconciliations) is not list or len(reconciliations) > MAX_REVIEW_REPORTS:
        raise ReleaseGateError("Too many review reconciliation reports")
    eligible: dict[str, set[str]] = {}
    for source in registry.sources:
        eligible.setdefault(source.cohort, set()).add(source.sha256)
    heldout = eligible.get("holdout", set())
    seen_pair_keys: set[tuple[str, str, str]] = set()
    counts: Counter[str] = Counter()
    for report in reconciliations:
        from .release_validation import ReconciliationError, validate_reconciliation

        try:
            validate_reconciliation(report, registry)
        except (ReconciliationError, ValueError) as exc:
            raise ReleaseGateError("Imported human review reconciliation is invalid") from exc
        first, second = _source_hashes(report)
        if first not in heldout or second not in heldout:
            raise ReleaseGateError("Human review sources are outside the held-out registry")
        if type(report.get("packet_sha256")) is not str:
            raise ReleaseGateError("Review packet fingerprint is missing")
        sha256_field(report["packet_sha256"], label="review packet fingerprint")
        for field in ("case_count", "unresolved_cases", "adjudicated_cases"):
            _whole(report.get(field), field, MAX_CASES)
        if (
            report.get("independent_human_identity_verified") is not False
            or report.get("source_notices_authenticated") is not False
        ):
            raise ReleaseGateError("Review report claims unsupported authentication")
        if report.get("coordinator_key_included") is not True:
            raise ReleaseGateError(
                "Review labels cannot be scored without private coordinator mapping"
            )
        rows = report.get("cases")
        if type(rows) is not list or len(rows) != report["case_count"]:
            raise ReleaseGateError("Review report case count is inconsistent")
        for case in rows:
            if type(case) is not dict:
                raise ReleaseGateError("Invalid reviewed case")
            key = case.get("case_id")
            if type(key) is not str or len(key) != 29 or not key.startswith("case-"):
                raise ReleaseGateError("Invalid reviewed case identifier")
            unique = (first, second, key)
            if unique in seen_pair_keys:
                raise ReleaseGateError("Same human review case appears in multiple reports")
            seen_pair_keys.add(unique)
            resolution = case.get("resolution")
            relation = case.get("agreed_relation")
            machine = case.get("machine_status")
            if resolution not in ("recorded_consensus", "recorded_adjudication"):
                counts["ambiguous"] += 1
                continue
            if relation not in ("material_change", "same_requirement", "unrelated_passages"):
                counts["ambiguous"] += 1
                continue
            if machine not in (
                "confirmed_change",
                "possible_change",
                "contradiction",
                "missing_information",
            ):
                counts["ambiguous"] += 1
                continue
            counts["evaluated"] += 1
            actual_positive = relation == "material_change"
            predicted_positive = machine == "confirmed_change"
            counts["human_positive"] += actual_positive
            counts["machine_positive"] += predicted_positive
            if actual_positive and predicted_positive:
                counts["tp"] += 1
            elif predicted_positive:
                counts["fp"] += 1
            elif actual_positive:
                counts["fn"] += 1
            else:
                counts["tn"] += 1
            if machine in ("possible_change", "contradiction"):
                counts["abstentions"] += 1
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return PairMetrics(
        evaluated=counts["evaluated"],
        human_material_changes=counts["human_positive"],
        machine_confirmed_changes=counts["machine_positive"],
        true_positive=tp,
        false_positive=fp,
        false_negative=fn,
        true_negative=counts["tn"],
        machine_abstentions=counts["abstentions"],
        ambiguous_excluded=counts["ambiguous"],
        precision=round(tp / (tp + fp), 6) if tp + fp else None,
        recall=round(tp / (tp + fn), 6) if tp + fn else None,
    )


def _result(gate: str, passed: bool, observed: Any, required: Any, explanation: str) -> GateResult:
    if gate not in RELEASE_GATES:
        raise ReleaseGateError("Unknown release acceptance gate")
    return GateResult(gate, passed, observed, required, explanation)


def assess(
    plan: ReleasePlan,
    registry: CorpusRegistry,
    candidate: dict[str, Any],
    reconciliations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Produce reproducible evidence-only gate decisions and exact failures."""
    if corpus_digest(registry) != plan.corpus_sha256:
        raise ReleaseGateError("Acceptance plan references different corpus version")
    if registry.state != "frozen":
        raise ReleaseGateError("Release assessment requires the frozen corpus snapshot")
    load_plan(plan.to_dict())
    validate_candidate(candidate, plan=plan)
    audit = audit_registry(registry)
    pair = score_pair_labels(reconciliations, registry)
    thresholds = plan.thresholds
    total_cases = sum(report["case_count"] for report in reconciliations)
    unresolved = sum(report["unresolved_cases"] for report in reconciliations)
    assert total_cases >= pair.evaluated
    qa = candidate["question_evaluation"]
    search = candidate["source_search_evaluation"]
    pairs = {
        "frozen_source_registry": (
            registry.state == "frozen",
            registry.state == "frozen",
            True,
            "Frozen data selection prevents automatic cohort edits",
        ),
        "independent_heldout_cohort": (
            audit.heldout_event_count >= thresholds.min_heldout_event_families,
            audit.heldout_event_count,
            thresholds.min_heldout_event_families,
            "Declared held-out event families are disjoint from development",
        ),
        "distinct_source_issuers": (
            len({s.issuer_id for s in registry.sources if s.cohort == "holdout"})
            >= thresholds.min_heldout_issuers,
            len({s.issuer_id for s in registry.sources if s.cohort == "holdout"}),
            thresholds.min_heldout_issuers,
            "Distinct issuer labels require independent authenticity review",
        ),
        "explicit_source_permissions": (
            audit.unknown_rights == 0,
            audit.unknown_rights,
            0,
            "Unknown source reuse permissions block export-ready evidence",
        ),
        "cross_cohort_near_duplicates": (
            audit.near_duplicate_warnings <= thresholds.max_cross_cohort_near_duplicate_pairs,
            audit.near_duplicate_warnings,
            thresholds.max_cross_cohort_near_duplicate_pairs,
            "Native-text duplicate indicators require manual inspection",
        ),
        "minimum_reviewed_cases": (
            pair.evaluated >= thresholds.min_independently_reviewed_cases,
            pair.evaluated,
            thresholds.min_independently_reviewed_cases,
            "Only resolved adjudicated or consensus labels with coordinator keys count",
        ),
        "review_disagreement_limit": (
            unresolved <= thresholds.max_unresolved_human_cases,
            unresolved,
            thresholds.max_unresolved_human_cases,
            "Unresolved labels are not silently treated as valid ground truth",
        ),
        "independent_review_pairing": (
            bool(reconciliations)
            and all(r.get("coordinator_key_included") is True for r in reconciliations),
            bool(reconciliations)
            and all(r.get("coordinator_key_included") is True for r in reconciliations),
            True,
            "Coordinator mappings are needed for match-vs-human-label evaluation",
        ),
        "minimum_confirmed_pair_precision": (
            pair.precision is not None
            and pair.precision >= thresholds.min_confirmed_pair_precision,
            pair.precision,
            thresholds.min_confirmed_pair_precision,
            "Precision of machine-confirmed changes against resolved human labels",
        ),
        "minimum_material_change_recall": (
            pair.recall is not None and pair.recall >= thresholds.min_material_change_recall,
            pair.recall,
            thresholds.min_material_change_recall,
            "Recall on material changes; nonconfirmed proposals count as misses",
        ),
        "unsupported_confirmed_changes": (
            pair.false_positive <= thresholds.max_unsupported_confirmed_changes,
            pair.false_positive,
            thresholds.max_unsupported_confirmed_changes,
            "Machine-confirmed claims contradicted by resolved human labels",
        ),
        "question_answering_precision": (
            qa["measured"] and qa["exact_id_precision"] >= thresholds.min_question_precision,
            qa["exact_id_precision"],
            thresholds.min_question_precision,
            "Predeclared exact finding ID precision on a labeled Q&A test set",
        ),
        "question_answering_recall": (
            qa["measured"] and qa["exact_id_recall"] >= thresholds.min_question_recall,
            qa["exact_id_recall"],
            thresholds.min_question_recall,
            "Predeclared exact finding ID recall on a labeled Q&A test set",
        ),
        "question_source_citations": (
            qa["measured"]
            and qa["citation_precision"] >= thresholds.min_question_citation_precision
            and qa["authority_violation_count"] == 0,
            qa["citation_precision"],
            thresholds.min_question_citation_precision,
            "Q&A citations must be source-bound with zero authority-claim violations",
        ),
        "local_source_search_precision": (
            search["measured"]
            and search["exact_page_precision"] >= thresholds.min_source_search_precision,
            search["exact_page_precision"],
            thresholds.min_source_search_precision,
            "Page-level exact-source retrieval precision",
        ),
        "local_source_search_recall": (
            search["measured"]
            and search["exact_page_recall"] >= thresholds.min_source_search_recall,
            search["exact_page_recall"],
            thresholds.min_source_search_recall,
            "Page-level exact-source retrieval recall",
        ),
        "local_source_search_wrong_pages": (
            search["wrong_page_citations"] <= thresholds.max_wrong_source_pages,
            search["wrong_page_citations"],
            thresholds.max_wrong_source_pages,
            "Unsupported or wrong-source page citations",
        ),
        "required_ci_jobs": (
            all(candidate["ci_jobs"][job] == "passed" for job in REQUIRED_CI_JOBS)
            if thresholds.require_four_ci_jobs
            else True,
            sum(candidate["ci_jobs"][job] == "passed" for job in REQUIRED_CI_JOBS),
            4 if thresholds.require_four_ci_jobs else 0,
            "Self-recorded CI job statuses require independent CI-run verification",
        ),
        "manual_windows_smoke_test": (
            candidate["manual_windows_smoke"] if thresholds.require_manual_windows_smoke else True,
            candidate["manual_windows_smoke"],
            thresholds.require_manual_windows_smoke,
            "Windows desktop PDF upload/view/export must be inspected manually",
        ),
        "threat_model_review": (
            candidate["threat_model_manually_reviewed"]
            if thresholds.require_threat_model_review
            else True,
            candidate["threat_model_manually_reviewed"],
            thresholds.require_threat_model_review,
            "Verify operational sandbox, access controls, limits, and storage policies",
        ),
        "demo_permissions": (
            candidate["demo_reuse_permissions_checked"]
            if thresholds.require_demo_permissions
            else True,
            candidate["demo_reuse_permissions_checked"],
            thresholds.require_demo_permissions,
            "Publication must respect each source document's permitted reuse",
        ),
    }
    if pairs.keys() != set(RELEASE_GATES):
        raise ReleaseGateError("Acceptance gate manifest is incomplete")
    gates = [
        _result(key, passed, observed, required, explanation)
        for key, (passed, observed, required, explanation) in pairs.items()
    ]
    failures = [gate.gate for gate in gates if not gate.passed]
    return {
        "kind": REPORT_KIND,
        "schema_version": 1,
        "plan_sha256": plan_digest(plan),
        "corpus_sha256": plan.corpus_sha256,
        "candidate_reference": plan.candidate_reference,
        "evaluated_review_batches": len(reconciliations),
        "human_review_cases": total_cases,
        "pair_metrics": pair.to_dict(),
        "gates": [item.to_dict() for item in gates],
        "passed_engineering_gates": not failures,
        "failed_gates": failures,
        "release_approved": False,
        "issuer_authority_verified": False,
        "independent_human_identity_verified": False,
        "real_world_accuracy_established": False,
        "ci_results_independently_verified": False,
        "restrictions": [
            "Acceptance results are limited to the specified source corpus and labels.",
            "Human reviewers and issuer URLs have not been authenticated automatically.",
            "Passing engineering checks is not permission to publish or submit.",
            "Inspect genuine held-out sources and verify permission to use them.",
            "Actual stable release, deployment, and competition submission require owner action.",
        ],
    }
