"""Combined lifecycle and policy intelligence for evidence-linked notice review."""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Literal

from pydantic import BaseModel, Field

from .extract import ExtractedDocument
from .notice_lifecycle import LifecycleChange, LifecycleReport, build_lifecycle_report
from .policy_rules import PolicyChange, PolicyReport, build_policy_report

PriorityKind = Literal["lifecycle", "policy"]
PriorityLevel = Literal["critical", "high", "medium", "low", "review"]


class IntelligencePriority(BaseModel):
    id: str
    source: PriorityKind
    level: PriorityLevel
    rank: int = Field(ge=0, le=100)
    title: str
    detail: str
    original_filename: str | None = None
    original_page: int | None = Field(default=None, ge=1)
    revised_filename: str | None = None
    revised_page: int | None = Field(default=None, ge=1)
    authority_verified: bool = False
    action_determined: bool = False


class IntelligenceSummary(BaseModel):
    original_lifecycle_events: int
    revised_lifecycle_events: int
    lifecycle_changes: int
    original_policy_rules: int
    revised_policy_rules: int
    policy_changes: int
    critical_review_items: int
    high_review_items: int
    ambiguous_items: int
    unchanged_structured_items: int


class NoticeIntelligenceReport(BaseModel):
    kind: Literal["noticebridge-notice-intelligence"] = "noticebridge-notice-intelligence"
    schema_version: Literal[1] = 1
    source_fingerprints: dict[str, str]
    lifecycle: LifecycleReport
    policy: PolicyReport
    priorities: list[IntelligencePriority]
    summary: IntelligenceSummary
    warnings: list[str]
    authority_verified: bool = False
    legal_effect_determined: bool = False
    eligibility_determined: bool = False
    release_approved: bool = False


def _priority_id(source: PriorityKind, item_id: str) -> str:
    digest = hashlib.sha256(f"{source}|{item_id}".encode("utf-8")).hexdigest()[:20]
    return f"intel-{digest}"


def _event_title(change: LifecycleChange) -> str:
    label = change.kind.replace("_", " ").title()
    return {
        "added": f"New {label} statement",
        "removed": f"Unmatched prior {label} statement",
        "date_changed": f"{label} date changed",
        "time_changed": f"{label} time changed",
        "date_time_changed": f"{label} date and time changed",
        "wording_changed": f"{label} wording changed",
        "ambiguous": f"{label} requires review",
        "same_value": f"{label} structured value unchanged",
    }[change.change]


def _policy_title(change: PolicyChange) -> str:
    label = change.kind.replace("_", " ").title()
    return {
        "added": f"New {label} statement",
        "removed": f"Unmatched prior {label} statement",
        "value_changed": f"{label} value changed",
        "scope_changed": f"{label} category scope changed",
        "same_value": f"{label} structured value unchanged",
        "wording_changed": f"{label} wording changed",
        "ambiguous": f"{label} requires review",
    }[change.change]


def _lifecycle_priority(change: LifecycleChange) -> IntelligencePriority | None:
    if change.change == "same_value":
        return None
    original = change.original.evidence if change.original else None
    revised = change.revised.evidence if change.revised else None
    rank = change.priority
    if change.change in {"removed", "added", "ambiguous"}:
        rank += 3
    return IntelligencePriority(
        id=_priority_id("lifecycle", change.id),
        source="lifecycle",
        level=change.risk,
        rank=min(rank, 100),
        title=_event_title(change),
        detail=change.summary,
        original_filename=original.filename if original else None,
        original_page=original.page if original else None,
        revised_filename=revised.filename if revised else None,
        revised_page=revised.page if revised else None,
    )


def _policy_priority(change: PolicyChange) -> IntelligencePriority | None:
    if change.change == "same_value":
        return None
    original = change.original.evidence if change.original else None
    revised = change.revised.evidence if change.revised else None
    rank = change.priority
    if change.change in {"removed", "added", "ambiguous"}:
        rank += 3
    return IntelligencePriority(
        id=_priority_id("policy", change.id),
        source="policy",
        level=change.risk,
        rank=min(rank, 100),
        title=_policy_title(change),
        detail=change.summary,
        original_filename=original.filename if original else None,
        original_page=original.page if original else None,
        revised_filename=revised.filename if revised else None,
        revised_page=revised.page if revised else None,
    )


def build_priorities(
    lifecycle: LifecycleReport,
    policy: PolicyReport,
) -> list[IntelligencePriority]:
    priorities: list[IntelligencePriority] = []
    for change in lifecycle.changes:
        item = _lifecycle_priority(change)
        if item is not None:
            priorities.append(item)
    for change in policy.changes:
        item = _policy_priority(change)
        if item is not None:
            priorities.append(item)
    severity = {"critical": 0, "high": 1, "medium": 2, "low": 3, "review": 4}
    return sorted(priorities, key=lambda item: (severity[item.level], item.rank, item.id))


def _summary(lifecycle: LifecycleReport, policy: PolicyReport) -> IntelligenceSummary:
    levels = Counter(item.level for item in build_priorities(lifecycle, policy))
    ambiguous = sum(change.change == "ambiguous" for change in lifecycle.changes)
    ambiguous += sum(change.change == "ambiguous" for change in policy.changes)
    same = sum(change.change == "same_value" for change in lifecycle.changes)
    same += sum(change.change == "same_value" for change in policy.changes)
    return IntelligenceSummary(
        original_lifecycle_events=len(lifecycle.original_events),
        revised_lifecycle_events=len(lifecycle.revised_events),
        lifecycle_changes=len(lifecycle.changes),
        original_policy_rules=len(policy.original_rules),
        revised_policy_rules=len(policy.revised_rules),
        policy_changes=len(policy.changes),
        critical_review_items=levels["critical"],
        high_review_items=levels["high"],
        ambiguous_items=ambiguous,
        unchanged_structured_items=same,
    )


def build_notice_intelligence_report(
    original: ExtractedDocument,
    revised: ExtractedDocument,
) -> NoticeIntelligenceReport:
    lifecycle = build_lifecycle_report(original, revised)
    policy = build_policy_report(original, revised)
    warnings = list(dict.fromkeys([*lifecycle.warnings, *policy.warnings]))
    warnings.extend(
        [
            "Lifecycle and policy records describe printed source wording only.",
            "The report does not establish issuer authority, legal effect "
            "or applicant eligibility.",
        ]
    )
    return NoticeIntelligenceReport(
        source_fingerprints={
            "original": original.summary.sha256,
            "revised": revised.summary.sha256,
        },
        lifecycle=lifecycle,
        policy=policy,
        priorities=build_priorities(lifecycle, policy),
        summary=_summary(lifecycle, policy),
        warnings=list(dict.fromkeys(warnings)),
    )


def quote_free_summary(report: NoticeIntelligenceReport) -> dict:
    """Return a console-safe summary that contains no PDF quotations."""
    return {
        "kind": report.kind,
        "schema_version": report.schema_version,
        "source_fingerprints": report.source_fingerprints,
        "summary": report.summary.model_dump(),
        "priority_count": len(report.priorities),
        "warning_count": len(report.warnings),
        "authority_verified": False,
        "legal_effect_determined": False,
        "eligibility_determined": False,
        "release_approved": False,
    }
