"""Private, source-bound continuity checks across multiple notice revisions.

Reports are ordered original→revised comparisons, and adjacent report PDF
fingerprints must agree. A cross-revision requirement identity is NEVER
inferred by the engine. A person must explicitly map finding/value references
into scopes. Even a valid scope map and a repeated date cannot prove the PDF
series is official, complete, correctly ordered, or legally controlling.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .change_timeline import TimelineError, timeline_from_report
from .review_wire import ReviewWireError, canonical_digest, sha256_field

MAX_STAGES = 80
MAX_SCOPES = 2000
MAX_OCCURRENCES = 8000
MAX_PAGE_COUNTS = 80
SCOPE_NAME = re.compile(r"^[a-z][a-z0-9_.:-]{2,95}$", re.ASCII)
FINDING_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,79}$", re.ASCII)
SOURCE_KINDS = frozenset(
    {
        "date",
        "time",
        "amount",
        "percentage",
        "age",
        "count",
        "qualification",
        "experience",
        "modality",
    }
)
FIELD_CATEGORIES = {
    "date": frozenset({"deadline", "exam_date", "correction_window"}),
    "time": frozenset({"deadline", "exam_date", "correction_window", "time"}),
    "amount": frozenset({"fee"}),
    "percentage": frozenset({"eligibility"}),
    "age": frozenset({"eligibility"}),
    "count": frozenset({"vacancy"}),
    "qualification": frozenset({"eligibility"}),
    "experience": frozenset({"eligibility"}),
    "modality": frozenset({"instruction"}),
}


class RevisionChainError(ValueError):
    """Cannot establish an unambiguous source-bound review chain."""


@dataclass(frozen=True)
class Stage:
    index: int
    original_sha256: str
    revised_sha256: str
    original_pages: int
    revised_pages: int
    finding_count: int
    timeline_event_count: int
    timeline_sha256: str

    def as_wire(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class Occurrence:
    stage: int
    finding_id: str
    value_index: int
    value_kind: str

    def as_wire(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class Scope:
    scope_id: str
    occurrences: tuple[Occurrence, ...]
    manually_mapped: bool
    note: str

    def as_wire(self) -> dict[str, Any]:
        return {
            "scope_id": self.scope_id,
            "occurrences": [item.as_wire() for item in self.occurrences],
            "manually_mapped": self.manually_mapped,
            "note": self.note,
        }


def _sha(value: Any, *, label: str) -> str:
    try:
        return sha256_field(value, label=label)
    except ReviewWireError as exc:
        raise RevisionChainError(f"Invalid {label}") from exc


def _documents(report: Any):
    docs = getattr(report, "documents", None)
    if type(docs) is not list or len(docs) != 2:
        raise RevisionChainError("Every stage needs exactly two PDF summaries")
    if [getattr(doc, "id", None) for doc in docs] != ["original", "revised"]:
        raise RevisionChainError("Stage source roles are reversed or incomplete")
    for doc in docs:
        _sha(getattr(doc, "sha256", None), label="stage source fingerprint")
        pages = getattr(doc, "page_count", None)
        if type(pages) is not int or not 1 <= pages <= MAX_PAGE_COUNTS:
            raise RevisionChainError("Stage source page count is invalid")
    return docs


def _build_stages(reports: list[Any]) -> tuple[list[Stage], list[dict[str, Any]]]:
    if type(reports) is not list or not 1 <= len(reports) <= MAX_STAGES:
        raise RevisionChainError("A revision chain must contain 1–80 ordered comparisons")
    stages = []
    projections = []
    for index, report in enumerate(reports):
        first, second = _documents(report)
        if stages and stages[-1].revised_sha256 != first.sha256:
            raise RevisionChainError(
                "Revision chain PDF hashes do not connect between adjacent stages"
            )
        if stages and stages[-1].revised_pages != first.page_count:
            raise RevisionChainError("An adjacent PDF page count changed without changing bytes")
        try:
            timeline = timeline_from_report(report, include_same_value=True)
        except TimelineError as exc:
            raise RevisionChainError("A revision stage contains unsafe field evidence") from exc
        rows = timeline["events"]
        timeline_payload = [
            {
                "id": event["event_id"],
                "finding": event["finding_id"],
                "value": event["value"],
                "source": event["original_source"],
                "revised": event["revised_source"],
            }
            for event in rows
        ]
        stages.append(
            Stage(
                index=index,
                original_sha256=first.sha256,
                revised_sha256=second.sha256,
                original_pages=first.page_count,
                revised_pages=second.page_count,
                finding_count=len(getattr(report, "findings", [])),
                timeline_event_count=len(rows),
                timeline_sha256=canonical_digest(timeline_payload),
            )
        )
        projections.append(timeline)
    return stages, projections


def prepare_chain(reports: list[Any]) -> dict[str, Any]:
    """Create a chain index with no inferred cross-revision requirements."""
    stages, _ = _build_stages(reports)
    digest = canonical_digest([item.as_wire() for item in stages])
    return {
        "kind": "noticebridge-private-revision-chain-index",
        "schema_version": 1,
        "chain_sha256": digest,
        "stage_count": len(stages),
        "stages": [stage.as_wire() for stage in stages],
        "manual_scope_mapping_required": True,
        "authority_verified": False,
        "series_completeness_verified": False,
        "last_notice_is_current": False,
        "limitations": [
            "Consecutive identical PDF fingerprints establish byte "
            "continuity only, not official issuer authority.",
            "No requirement identity is inferred across separate comparison reports.",
            "A manually mapped field still requires direct review of all cited source pages.",
        ],
    }


def blank_scope_map(chain: dict[str, Any]) -> dict[str, Any]:
    """An empty template: explicit human mapping is necessary to infer any trend."""
    if (
        type(chain) is not dict
        or chain.get("kind") != ("noticebridge-private-revision-chain-index")
        or type(chain.get("chain_sha256")) is not str
    ):
        raise RevisionChainError("Source chain index is missing or invalid")
    return {
        "kind": "noticebridge-explicit-revision-scope-map",
        "schema_version": 1,
        "chain_sha256": _sha(chain["chain_sha256"], label="revision chain"),
        "scopes": [],
        "human_mapping_is_authenticated": False,
        "issuer_authority_verified": False,
        "mapping_indicates_official_rule": False,
        "note": (
            "Map the same requirement across consecutive source "
            "comparisons only after PDF inspection."
        ),
    }


def _scope_occurrence(raw: object, *, stages: list[Stage]) -> Occurrence:
    if type(raw) is not dict or raw.keys() != {"stage", "finding_id", "value_index", "value_kind"}:
        raise RevisionChainError("Invalid explicit source-scope occurrence fields")
    stage = raw["stage"]
    finding = raw["finding_id"]
    value = raw["value_index"]
    kind = raw["value_kind"]
    if type(stage) is not int or not 0 <= stage < len(stages):
        raise RevisionChainError("Explicit scope stage index is out of range")
    if type(finding) is not str or FINDING_NAME.fullmatch(finding) is None:
        raise RevisionChainError("Invalid mapped finding identifier")
    if type(value) is not int or not 0 <= value <= 15:
        raise RevisionChainError("Invalid mapped field value index")
    if type(kind) is not str or kind not in SOURCE_KINDS:
        raise RevisionChainError("Invalid mapped field kind")
    return Occurrence(stage=stage, finding_id=finding, value_index=value, value_kind=kind)


def validate_scope_map(raw: object, *, chain: dict[str, Any]) -> tuple[Scope, ...]:
    """Strict mapping schema prevents accidental cross-revision false linkage."""
    if type(raw) is not dict or raw.keys() != {
        "kind",
        "schema_version",
        "chain_sha256",
        "scopes",
        "human_mapping_is_authenticated",
        "issuer_authority_verified",
        "mapping_indicates_official_rule",
        "note",
    }:
        raise RevisionChainError("Invalid explicit revision scope-map fields")
    if raw["kind"] != "noticebridge-explicit-revision-scope-map" or (
        type(raw["schema_version"]) is not int or raw["schema_version"] != 1
    ):
        raise RevisionChainError("Unsupported explicit revision scope-map version")
    if raw["chain_sha256"] != chain["chain_sha256"]:
        raise RevisionChainError("Scope mapping belongs to a different PDF revision chain")
    if any(
        raw[key] is not False
        for key in (
            "human_mapping_is_authenticated",
            "issuer_authority_verified",
            "mapping_indicates_official_rule",
        )
    ):
        raise RevisionChainError("Source mapping cannot assert issuer identity or official status")
    if type(raw["note"]) is not str or len(raw["note"]) > 700:
        raise RevisionChainError("Invalid revision mapping note")
    selected = raw["scopes"]
    if type(selected) is not list or len(selected) > MAX_SCOPES:
        raise RevisionChainError("Too many declared cross-version source scopes")
    stage_data = [Stage(**item) for item in chain["stages"]]
    scopes = []
    seen_scope_ids: set[str] = set()
    globally_mapped: set[tuple[int, str, int, str]] = set()
    total = 0
    for scope in selected:
        if type(scope) is not dict or scope.keys() != {
            "scope_id",
            "occurrences",
            "manually_mapped",
            "note",
        }:
            raise RevisionChainError("Invalid explicit scope member fields")
        name = scope["scope_id"]
        if type(name) is not str or SCOPE_NAME.fullmatch(name) is None or name in seen_scope_ids:
            raise RevisionChainError("Scope labels must be unique, bounded identifiers")
        seen_scope_ids.add(name)
        if scope["manually_mapped"] is not True:
            raise RevisionChainError("Every cross-version scope must be intentionally mapped")
        note = scope["note"]
        if type(note) is not str or not 5 <= len(note) <= 700:
            raise RevisionChainError("Mapped requirement needs a bounded human review note")
        occurrences = scope["occurrences"]
        if type(occurrences) is not list or not 2 <= len(occurrences) <= len(stage_data):
            raise RevisionChainError("A scoped trend needs at least two ordered comparison stages")
        total += len(occurrences)
        if total > MAX_OCCURRENCES:
            raise RevisionChainError("Too many source-scope occurrences")
        items = tuple(_scope_occurrence(item, stages=stage_data) for item in occurrences)
        positions = [item.stage for item in items]
        if positions != sorted(set(positions)):
            raise RevisionChainError("Scope stages must be strictly increasing without duplicates")
        if len({item.value_kind for item in items}) != 1:
            raise RevisionChainError(
                "Cannot combine different structured value kinds into one scope"
            )
        for item in items:
            key = (item.stage, item.finding_id, item.value_index, item.value_kind)
            if key in globally_mapped:
                raise RevisionChainError("The same source field is mapped to multiple scopes")
            globally_mapped.add(key)
        scopes.append(Scope(scope_id=name, occurrences=items, manually_mapped=True, note=note))
    return tuple(scopes)


def _find_event(report: Any, timeline: dict[str, Any], occurrence: Occurrence) -> dict[str, Any]:
    findings = getattr(report, "findings", [])
    selected = [item for item in findings if getattr(item, "id", None) == occurrence.finding_id]
    if len(selected) != 1:
        raise RevisionChainError("Mapped finding ID does not uniquely exist in its stage")
    finding = selected[0]
    values = getattr(finding, "field_changes", [])
    if occurrence.value_index >= len(values):
        raise RevisionChainError("Mapped value index exceeds source field_changes")
    value = values[occurrence.value_index]
    if getattr(value, "kind", None) != occurrence.value_kind:
        raise RevisionChainError("Mapped field kind differs from actual source value")
    if finding.category not in FIELD_CATEGORIES[occurrence.value_kind]:
        raise RevisionChainError("Mapped value does not belong to the expected category")
    # A stage can have multiple fields of the same kind. Timeline event hashes
    # are linked by the ordered index in the original finding; do not guess.
    from .change_timeline import _event, _manifest, _value_change

    try:
        expected = _event(
            finding, _value_change(value), _manifest(report), occurrence.value_index
        ).to_dict()
    except TimelineError as exc:
        raise RevisionChainError("Mapped finding failed source-consistency checks") from exc
    candidates = [row for row in timeline["events"] if row["event_id"] == expected["event_id"]]
    if len(candidates) != 1:
        raise RevisionChainError(
            "Mapped source value does not resolve uniquely to a timeline event"
        )
    return candidates[0]


def _continuity(rows: list[dict[str, Any]], stages: list[int]) -> list[str]:
    warnings = []
    for index in range(1, len(rows)):
        prior = rows[index - 1]["value"]
        later = rows[index]["value"]
        if stages[index] != stages[index - 1] + 1:
            warnings.append("At least one intermediate comparison stage is unmapped.")
        elif prior["revised_canonical"] is None or later["original_canonical"] is None:
            warnings.append(
                "The printed value transition cannot be checked across this stage boundary."
            )
        elif prior["revised_canonical"] != later["original_canonical"]:
            warnings.append("The printed revised value conflicts with the next original value.")
    return warnings


def _net_change(rows: list[dict[str, Any]], stages: list[int]) -> dict[str, Any] | None:
    """Only compute net deltas if every mapped stage is contiguous and parsed."""
    if not rows or any(stages[i] != stages[i - 1] + 1 for i in range(1, len(stages))):
        return None
    values = [row["value"] for row in rows]
    if not all(row["syntactically_parsed"] for row in values):
        return None
    if any(
        values[i - 1]["revised_canonical"] != values[i]["original_canonical"]
        for i in range(1, len(values))
    ):
        return None
    kind = values[0]["value_kind"]
    old = values[0]["original_canonical"]
    new = values[-1]["revised_canonical"]
    if old is None or new is None:
        return None
    result: dict[str, Any] = {
        "kind": kind,
        "first_printed": old,
        "last_printed": new,
        "same_syntactic_value": old == new,
        "manually_mapped_and_verified": False,
    }
    if kind == "date":
        result["calendar_day_delta"] = (date.fromisoformat(new) - date.fromisoformat(old)).days
    elif kind == "amount":
        try:
            first = Decimal(old.removeprefix("INR "))
            latest = Decimal(new.removeprefix("INR "))
            result["printed_inr_delta"] = f"{latest - first:.2f}"
        except InvalidOperation as exc:
            raise RevisionChainError("A scoped amount is not a valid canonical number") from exc
    elif kind == "time":
        result["calendar_day_delta"] = None
        result["clock_time_zone_known"] = False
    elif kind == "percentage":
        try:
            result["printed_percentage_point_delta"] = format(
                (Decimal(new) - Decimal(old)).normalize(),
                "f",
            )
        except InvalidOperation as exc:
            raise RevisionChainError(
                "A scoped percentage is not a valid canonical number"
            ) from exc
    elif kind == "age":
        try:
            result["printed_age_year_delta"] = int(new) - int(old)
        except ValueError as exc:
            raise RevisionChainError("A scoped age is not a valid canonical number") from exc
    elif kind == "count":
        try:
            result["printed_position_delta"] = int(new) - int(old)
        except ValueError as exc:
            raise RevisionChainError(
                "A scoped vacancy count is not a valid canonical number"
            ) from exc
    elif kind == "experience":
        try:
            result["printed_experience_month_delta"] = int(new) - int(old)
        except ValueError as exc:
            raise RevisionChainError(
                "A scoped experience duration is not a valid canonical number"
            ) from exc
    elif kind == "qualification":
        result["qualification_equivalence_inferred"] = False
    elif kind == "modality":
        result["policy_effect_inferred"] = False
    return result


def _reversion(rows: list[dict[str, Any]], net: dict[str, Any] | None) -> str:
    if net is None:
        return "unresolved"
    old = net["first_printed"]
    last = net["last_printed"]
    if old == last and len(rows) > 1:
        if any(row["value"]["revised_canonical"] != old for row in rows[:-1]):
            return "printed_value_reversion_candidate"
        return "unchanged_printed_value"
    seen = {old}
    repeated = False
    for row in rows:
        value = row["value"]["revised_canonical"]
        if value in seen:
            repeated = True
        seen.add(value)
    return "oscillating_printed_value_candidate" if repeated else "changed_printed_value"


def analyze_revision_chain(reports: list[Any], scope_map: dict[str, Any]) -> dict[str, Any]:
    """Report only explicitly linked field changes, with uncertainty attached."""
    stages, timelines = _build_stages(reports)
    chain = prepare_chain(reports)
    scopes = validate_scope_map(scope_map, chain=chain)
    records = []
    counter: Counter[str] = Counter()
    used: set[tuple[int, str, int, str]] = set()
    for scope in scopes:
        rows = []
        stage_indices = []
        for occurrence in scope.occurrences:
            used.add(
                (
                    occurrence.stage,
                    occurrence.finding_id,
                    occurrence.value_index,
                    occurrence.value_kind,
                )
            )
            row = _find_event(reports[occurrence.stage], timelines[occurrence.stage], occurrence)
            rows.append(row)
            stage_indices.append(occurrence.stage)
        issues = _continuity(rows, stage_indices)
        if any(row["value"]["outcome"] == "uncertain" for row in rows):
            issues.append("At least one mapped field change remains syntactically uncertain.")
        if any(row["match_method"] != "deterministic" for row in rows):
            issues.append(
                "A mapped stage uses semantic or explicit-amendment "
                "pairing and needs source review."
            )
        if any(
            row["original_source"]
            and row["original_source"]["extraction"] == "ocr"
            or row["revised_source"]
            and row["revised_source"]["extraction"] == "ocr"
            for row in rows
        ):
            issues.append("A mapped stage relies on machine OCR and needs visual review.")
        net = _net_change(rows, stage_indices) if not issues else None
        flag = _reversion(rows, net)
        counter[flag] += 1
        records.append(
            {
                "scope_id": scope.scope_id,
                "scope_note_sha256": hashlib.sha256(scope.note.encode("utf-8")).hexdigest(),
                "source_occurrences": [item.as_wire() for item in scope.occurrences],
                "timeline_event_ids": [row["event_id"] for row in rows],
                "source_hashes": [
                    {
                        "original": stages[index].original_sha256,
                        "revised": stages[index].revised_sha256,
                    }
                    for index in stage_indices
                ],
                "value_kind": scope.occurrences[0].value_kind,
                "printed_transitions": [
                    {
                        "original_canonical": row["value"]["original_canonical"],
                        "revised_canonical": row["value"]["revised_canonical"],
                        "syntactically_parsed": row["value"]["syntactically_parsed"],
                        "outcome": row["value"]["outcome"],
                    }
                    for row in rows
                ],
                "net_printed_delta": net,
                "pattern": flag,
                "uncertainty_reasons": list(dict.fromkeys(issues)),
                "human_source_review_required": True,
                "issuer_verified": False,
                "source_series_complete": False,
            }
        )
    total_values = sum(stage.timeline_event_count for stage in stages)
    return {
        "kind": "noticebridge-non-authoritative-revision-chain-audit",
        "schema_version": 1,
        "chain_sha256": chain["chain_sha256"],
        "stage_count": len(stages),
        "scope_count": len(scopes),
        "mapped_source_fields": len(used),
        "unmapped_source_fields": total_values - len(used),
        "pattern_counts": {
            key: counter[key]
            for key in (
                "printed_value_reversion_candidate",
                "oscillating_printed_value_candidate",
                "changed_printed_value",
                "unchanged_printed_value",
                "unresolved",
            )
        },
        "scopes": records,
        "authority_verified": False,
        "fully_independent_source_review_completed": False,
        "latest_pdf_is_current": False,
        "notice_sequence_complete": False,
        "limitations": [
            "A hash-linked sequence does not demonstrate that all official notices were collected.",
            "Manual mapping of requirements does not authenticate the mapped sources.",
            "Repeated printed dates or fees do not establish policy reversal or legal effect.",
            "The listed source roles reflect only how local comparison files were supplied.",
        ],
    }
