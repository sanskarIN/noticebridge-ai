"""Predeclared lexical baseline selection on disjoint development and held-out sources.

The held-out set is never used to choose among profiles in this invocation.
Distinct claimed PDF fingerprints do not establish independent event families,
absence of near duplicates, genuine human labeling, or real-world accuracy.
Repeated experiments may contaminate a holdout; no external registry is assumed.
"""

from dataclasses import dataclass
from fractions import Fraction

from .chat_collection_bundle import canonical_json, digest, fail
from .chat_collection_relabel import PageParser, Seed, validate_seeds
from .chat_collection_relocation import Corpus, index_corpus
from .chat_collection_retrieval_baseline import Config, Retrieval, config_sha256, run_baseline

MAX_PROFILES = 6
MAX_REPORT_BYTES = 2 * 1024 * 1024
FORMAT = "noticebridge-collection-lexical-development-holdout"
POLICY = ("Predeclared lexical profile selection on development "
    "labels only; held-out source identity is not independent truth.")
PROFILE_CONFIGS = {
    "default": Config(),
    "majority": Config(match_mode="majority"),
    "all-terms": Config(match_mode="all"),
    "compact": Config(strict_top_k=2, context_top_k=3),
    "flat-length": Config(b=0),
    "high-saturation": Config(k1=2),
}
OBJECTIVE = ("macro_recall", "correct_abstention_rate", "micro_precision", "mean_reciprocal_rank")


@dataclass(frozen=True)
class Metrics:
    cases: int
    evidence_cases: int
    negative_cases: int
    expected: int
    retrieved: int
    correct: int
    correct_abstentions: int
    macro_recall: Fraction
    correct_abstention_rate: Fraction
    micro_precision: Fraction | None
    mean_reciprocal_rank: Fraction

    def selection_key(self) -> tuple[Fraction, ...]:
        # Undefined precision cannot win a tie against positive precision.
        # It remains null in the report instead of being presented as zero.
        return (self.macro_recall, self.correct_abstention_rate,
                self.micro_precision if self.micro_precision is not None else Fraction(0),
                self.mean_reciprocal_rank)

    def wire(self) -> dict:
        return {
            "cases": self.cases,
            "evidence_cases": self.evidence_cases,
            "negative_cases": self.negative_cases,
            "expected_fragments": self.expected,
            "retrieved_fragments": self.retrieved,
            "correct_fragments": self.correct,
            "correct_abstentions": self.correct_abstentions,
            "macro_recall": rate(self.macro_recall),
            "correct_abstention_rate": rate(self.correct_abstention_rate),
            "micro_precision": rate(self.micro_precision),
            "micro_recall": rate(Fraction(self.correct, self.expected)),
            "mean_reciprocal_rank": rate(self.mean_reciprocal_rank),
        }


@dataclass(frozen=True)
class Experiment:
    chosen_profile: str
    heldout_retrieval: tuple[Retrieval, ...]
    report: dict


def rate(value: Fraction | None) -> int | float | None:
    if value is None:
        return None
    return value.numerator if value.denominator == 1 else float(value)


def validate_profiles(profiles: tuple[str, ...]) -> None:
    if type(profiles) is not tuple or not 1 <= len(profiles) <= MAX_PROFILES:
        fail()
    if any(type(name) is not str or name not in PROFILE_CONFIGS for name in profiles):
        fail()
    if len(set(profiles)) != len(profiles):
        fail()


def validate_cohort(corpus: Corpus, labels: tuple[Seed, ...], parse_page: PageParser) -> dict:
    validate_seeds(labels, corpus, parse_page)
    positives = sum(seed.label == "evidence" for seed in labels)
    negatives = len(labels) - positives
    # Both objective components must be meaningful. A one-sided cohort may
    # still be evaluated with the single-profile baseline command instead.
    if not positives or not negatives:
        fail()
    documents, _ = index_corpus(corpus)
    return {
        "snapshot_sha256": corpus.sha256,
        "documents": sorted(documents),
        "labeled_documents": sorted({seed.document_id for seed in labels}),
        "cases": len(labels),
        "evidence_cases": positives,
        "negative_cases": negatives,
        "limited_native_coverage_cases": sum(not documents[seed.document_id].unlimited for
            seed in labels),
    }


def metrics_for(labels: tuple[Seed, ...], results: tuple[Retrieval, ...]) -> Metrics:
    if len(labels) != len(results):
        fail()
    expected = retrieved = correct = positive = negative = abstentions = 0
    macro_recall = reciprocal_rank = Fraction(0)
    for label, result in zip(labels, results, strict=True):
        if result.document_id != label.document_id:
            fail()
        target = set(label.expected)
        returned = tuple(row.coordinate for row in result.rows)
        if len(set(returned)) != len(returned) or any(row.document_id != label.document_id
            for row in returned):
            fail()
        hits = target.intersection(returned)
        expected += len(target)
        retrieved += len(returned)
        correct += len(hits)
        if target:
            positive += 1
            macro_recall += Fraction(len(hits), len(target))
            first = next((rank for rank, row in enumerate(returned, 1) if row in target), None)
            if first is not None:
                reciprocal_rank += Fraction(1, first)
        else:
            negative += 1
            abstentions += not returned
    if not positive or not negative:
        fail()
    return Metrics(len(labels), positive, negative, expected, retrieved, correct, abstentions,
                   macro_recall / positive, Fraction(abstentions, negative),
                   Fraction(correct, retrieved) if retrieved else None, reciprocal_rank / positive)


def run_experiment(
    development: Corpus, development_labels: tuple[Seed, ...],
    heldout: Corpus, heldout_labels: tuple[Seed, ...], profiles: tuple[str,
        ...], parse_page: PageParser,
) -> Experiment:
    """Admit both disjoint source sets before selection; run only winner on holdout."""
    validate_profiles(profiles)
    dev = validate_cohort(development, development_labels, parse_page)
    hold = validate_cohort(heldout, heldout_labels, parse_page)
    if set(dev["documents"]) & set(hold["documents"]):
        fail()
    results = []
    scores = []
    for name in profiles:
        config = PROFILE_CONFIGS[name]
        retrieved, diagnostics = run_baseline(development, development_labels, parse_page, config)
        metrics = metrics_for(development_labels, retrieved)
        scores.append(metrics.selection_key())
        results.append({
            "profile": name,
            "config": config.wire(),
            "config_sha256": config_sha256(config),
            "metrics": metrics.wire(),
            "retrieval_diagnostics_sha256": digest(canonical_json(diagnostics)),
            "candidate_limit_cases": diagnostics["candidate_limit_cases"],
            "empty_query_cases": diagnostics["empty_query_cases"],
        })
    # max preserves earliest input occurrence in a tie. The declared order
    # is included in the report; no hidden sorting changes the selection rule.
    winner = max(range(len(profiles)), key=lambda index: scores[index])
    chosen = profiles[winner]
    config = PROFILE_CONFIGS[chosen]
    retrieved, diagnostics = run_baseline(heldout, heldout_labels, parse_page, config)
    metrics = metrics_for(heldout_labels, retrieved)
    report = {
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "human_label_independence_verified": False,
        "event_family_disjointness_verified": False,
        "near_duplicate_exclusion_verified": False,
        "prior_holdout_exposure_checked": False,
        "controlled_improvement_verified": False,
        "native_extraction_replayed": False,
        "browser_ranker_replayed": False,
        "claimed_source_fingerprints_disjoint": True,
        "profile_selected_on_development_only": True,
        "objective_order": list(OBJECTIVE),
        "tie_break": "first-declared-profile",
        "undefined_precision_selection_value": 0,
        "declared_profiles": list(profiles),
        "selected_profile": chosen,
        "selected_config_sha256": config_sha256(config),
        "development": dev,
        "heldout": hold,
        "development_runs": results,
        "heldout_profiles_executed": [chosen],
        "heldout_result": {
            "profile": chosen,
            "metrics": metrics.wire(),
            "retrieval_diagnostics_sha256": digest(canonical_json(diagnostics)),
            "candidate_limit_cases": diagnostics["candidate_limit_cases"],
            "empty_query_cases": diagnostics["empty_query_cases"],
        },
    }
    if len(canonical_json(report)) > MAX_REPORT_BYTES:
        fail()
    return Experiment(chosen, retrieved, report)
