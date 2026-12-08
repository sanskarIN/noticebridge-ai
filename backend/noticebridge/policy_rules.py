"""Bounded policy-rule extraction for official notice comparison.

The parser recognizes a deliberately narrow set of printed policy statements:
age relaxations, fee exemptions, reservation/category references, attempt limits,
domicile/nationality restrictions, disability criteria and certificate/document
requirements.  The output represents source wording only.  It never decides
whether a person qualifies, whether a category is legally valid, or whether an
issuer has authority.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Iterable, Literal, Sequence

from pydantic import BaseModel, Field

from .classification import normalize
from .extract import ExtractedDocument
from .facts import amount_tokens, percentage_tokens
from .models import Evidence

PolicyKind = Literal[
    "age_relaxation",
    "fee_exemption",
    "reservation",
    "attempt_limit",
    "domicile",
    "nationality",
    "disability",
    "certificate_requirement",
    "category_requirement",
]

PolicyStatus = Literal["parsed", "ambiguous", "review_only", "negated"]
PolicyChangeKind = Literal[
    "added",
    "removed",
    "value_changed",
    "scope_changed",
    "same_value",
    "wording_changed",
    "ambiguous",
]
PolicyRisk = Literal["critical", "high", "medium", "low", "review"]

MAX_RULES_PER_DOCUMENT = 1000
MAX_SCOPE_LENGTH = 220


@dataclass(frozen=True)
class PolicyPattern:
    kind: PolicyKind
    phrases: tuple[str, ...]
    priority: int
    risk: PolicyRisk


POLICY_PATTERNS: tuple[PolicyPattern, ...] = (
    PolicyPattern(
        "age_relaxation",
        (
            "age relaxation",
            "relaxation in upper age",
            "upper age relaxation",
            "relaxation of age",
            "relaxation in age",
            "age concession",
            "relaxation of upper age limit",
        ),
        3,
        "critical",
    ),
    PolicyPattern(
        "fee_exemption",
        (
            "fee exemption",
            "exempted from fee",
            "exempt from payment of fee",
            "no application fee",
            "application fee exempted",
            "fee is exempted",
            "fee waiver",
            "exemption from examination fee",
        ),
        6,
        "high",
    ),
    PolicyPattern(
        "reservation",
        (
            "reservation",
            "reserved category",
            "reserved vacancies",
            "reservation policy",
            "reservation roster",
            "horizontal reservation",
            "vertical reservation",
        ),
        7,
        "high",
    ),
    PolicyPattern(
        "attempt_limit",
        (
            "number of attempts",
            "attempt limit",
            "maximum attempts",
            "maximum number of attempts",
            "attempts allowed",
            "number of chances",
            "maximum chances",
        ),
        8,
        "high",
    ),
    PolicyPattern(
        "domicile",
        (
            "domicile",
            "domiciled in",
            "resident of",
            "residence requirement",
            "state residency",
            "local resident",
        ),
        11,
        "medium",
    ),
    PolicyPattern(
        "nationality",
        (
            "nationality",
            "citizen of india",
            "indian citizen",
            "citizenship",
            "subject of nepal",
            "subject of bhutan",
        ),
        10,
        "high",
    ),
    PolicyPattern(
        "disability",
        (
            "persons with benchmark disabilities",
            "person with benchmark disability",
            "pwbd",
            "pwd category",
            "benchmark disability",
            "disability certificate",
        ),
        9,
        "high",
    ),
    PolicyPattern(
        "certificate_requirement",
        (
            "caste certificate",
            "category certificate",
            "ews certificate",
            "obc certificate",
            "non creamy layer certificate",
            "non-creamy layer certificate",
            "disability certificate",
            "domicile certificate",
            "income certificate",
        ),
        13,
        "medium",
    ),
    PolicyPattern(
        "category_requirement",
        (
            "category eligibility",
            "category requirement",
            "category criteria",
            "only candidates belonging to",
            "candidates belonging to",
            "eligible categories",
        ),
        12,
        "high",
    ),
)

_PATTERN_BY_KIND = {item.kind: item for item in POLICY_PATTERNS}

CATEGORY_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sc", ("sc", "scheduled caste", "scheduled castes")),
    ("st", ("st", "scheduled tribe", "scheduled tribes")),
    ("obc", ("obc", "other backward class", "other backward classes")),
    ("obc_ncl", ("obc-ncl", "obc ncl", "non creamy layer", "non-creamy layer")),
    ("ews", ("ews", "economically weaker section", "economically weaker sections")),
    ("pwbd", ("pwbd", "persons with benchmark disabilities", "person with benchmark disability")),
    ("pwd", ("pwd", "person with disability", "persons with disabilities")),
    ("ex_servicemen", ("ex-servicemen", "ex servicemen", "ex-serviceman", "ex serviceman")),
    ("women", ("women", "female candidates", "woman candidate")),
    ("minority", ("minority", "minority candidates")),
    ("general", ("general category", "unreserved", "ur category")),
)

CATEGORY_TOKEN = re.compile(
    r"(?<![\w])(?:SC|ST|OBC(?:[- ]?NCL)?|EWS|PwBD|PWD|UR)(?![\w])|"
    r"\b(?:scheduled\s+castes?|scheduled\s+tribes?|other\s+backward\s+classes?|"
    r"economically\s+weaker\s+sections?|persons?\s+with\s+benchmark\s+disabilit(?:y|ies)|"
    r"ex[- ]servicemen|female\s+candidates?|women|general\s+category|unreserved)\b",
    re.IGNORECASE,
)

AGE_RELAXATION = re.compile(
    r"(?:(?P<before>\d{1,2})\s*(?:years?|yrs?)\s*(?:of\s+)?(?:age\s+)?relaxation|"
    r"(?:age\s+relaxation|upper\s+age\s+relaxation|relaxation\s+in\s+(?:upper\s+)?age)"
    r"\s*(?:of|is|:|[-–—])?\s*(?P<after>\d{1,2})\s*(?:years?|yrs?))",
    re.IGNORECASE,
)
RELAXATION_YEARS = re.compile(r"(?<!\d)(?P<years>\d{1,2})\s*(?:years?|yrs?)(?![\w])", re.IGNORECASE)

ATTEMPT_LIMIT = re.compile(
    r"(?:(?:maximum|max(?:imum)?\s+number\s+of|number\s+of)?\s*attempts?"
    r"\s*(?:allowed|permitted|is|are|:|[-–—])?\s*(?P<after>\d{1,2})|"
    r"(?P<before>\d{1,2})\s*(?:attempts?|chances?)\s*(?:only|maximum|max)?)",
    re.IGNORECASE,
)

NEGATED = re.compile(
    r"\b(?:no\s+reservation|reservation\s+not\s+applicable|no\s+age\s+relaxation|"
    r"age\s+relaxation\s+not\s+applicable|no\s+fee\s+exemption|fee\s+exemption\s+not\s+applicable|"
    r"not\s+eligible\s+for\s+reservation)\b",
    re.IGNORECASE,
)

EXEMPTION_WORD = re.compile(
    r"\b(?:exempt(?:ed|ion)?|waiv(?:e|ed|er)|no\s+(?:application\s+|examination\s+)?fee)\b",
    re.IGNORECASE,
)
PERCENT_CONTEXT = re.compile(r"\b(?:reservation|reserved|disability|benchmark)\b", re.IGNORECASE)


class PolicyValue(BaseModel):
    kind: Literal["years", "attempts", "percentage", "amount", "boolean", "text"]
    raw: str
    canonical: str | None
    confidence: Literal["parsed", "ambiguous", "invalid"]


class PolicyRule(BaseModel):
    id: str
    kind: PolicyKind
    risk: PolicyRisk
    priority: int = Field(ge=0, le=100)
    scope: list[str] = Field(default_factory=list)
    evidence: Evidence
    value: PolicyValue | None = None
    status: PolicyStatus
    review_reasons: list[str] = Field(default_factory=list)
    authority_verified: bool = False
    eligibility_determined: bool = False


class PolicyChange(BaseModel):
    id: str
    kind: PolicyKind
    risk: PolicyRisk
    priority: int = Field(ge=0, le=100)
    change: PolicyChangeKind
    original: PolicyRule | None = None
    revised: PolicyRule | None = None
    numeric_delta: str | None = None
    summary: str
    review_required: bool = True
    authority_verified: bool = False
    eligibility_determined: bool = False


class PolicyReport(BaseModel):
    original_rules: list[PolicyRule]
    revised_rules: list[PolicyRule]
    changes: list[PolicyChange]
    warnings: list[str]
    authority_verified: bool = False
    eligibility_determined: bool = False


def _bounded_phrase(text: str, phrase: str) -> bool:
    value = normalize(text)
    target = normalize(phrase)
    cursor = 0
    while True:
        index = value.find(target, cursor)
        if index < 0:
            return False
        before = value[index - 1] if index else " "
        after_index = index + len(target)
        after = value[after_index] if after_index < len(value) else " "
        if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
            return True
        cursor = index + 1


def _pattern(text: str) -> PolicyPattern | None:
    matches: list[PolicyPattern] = []

    for item in POLICY_PATTERNS:
        matched_phrases = [phrase for phrase in item.phrases if _bounded_phrase(text, phrase)]
        if not matched_phrases:
            continue

        # The bare word "reservation" is too broad: ordinary wording such as
        # "The reservation desk is open" is not an official reservation rule.
        # Require either an explicit category/beneficiary scope, a printed
        # percentage, or one of the more specific reservation phrases.
        if item.kind == "reservation":
            specific_phrase = any(phrase != "reservation" for phrase in matched_phrases)
            if not specific_phrase and not policy_scopes(text) and not percentage_tokens(text):
                continue

        matches.append(item)

    return min(matches, key=lambda item: item.priority) if matches else None


def _canonical_category(raw: str) -> str | None:
    value = normalize(raw)
    for canonical, aliases in CATEGORY_ALIASES:
        if any(value == normalize(alias) for alias in aliases):
            return canonical
    upper = value.upper().replace(" ", "-")
    return {
        "SC": "sc",
        "ST": "st",
        "OBC": "obc",
        "OBC-NCL": "obc_ncl",
        "EWS": "ews",
        "PWBD": "pwbd",
        "PWD": "pwd",
        "UR": "general",
    }.get(upper)


def policy_scopes(text: str) -> list[str]:
    result: list[str] = []
    for match in CATEGORY_TOKEN.finditer(text):
        canonical = _canonical_category(match.group(0))
        if canonical and canonical not in result:
            result.append(canonical)
    return result


def _age_relaxation_value(text: str) -> PolicyValue | None:
    matches = list(AGE_RELAXATION.finditer(text))
    if len(matches) == 1:
        match = matches[0]
        raw = match.group(0)
        value = int(match["before"] or match["after"])
    elif len(matches) > 1:
        return PolicyValue(
            kind="years",
            raw=" | ".join(match.group(0) for match in matches[:4]),
            canonical=None,
            confidence="ambiguous",
        )
    else:
        # Category-scoped wording often places the scope between the label and
        # value: "Age relaxation for SC: 5 years".  Because the surrounding
        # PolicyPattern has already established explicit age-relaxation context,
        # accept one and only one bounded year duration from the full passage.
        durations = list(RELAXATION_YEARS.finditer(text))
        if not durations:
            return None
        if len(durations) != 1:
            return PolicyValue(
                kind="years",
                raw=" | ".join(item.group(0) for item in durations[:4]),
                canonical=None,
                confidence="ambiguous",
            )
        match = durations[0]
        raw = match.group(0)
        value = int(match["years"])
    canonical = str(value) if 0 <= value <= 30 else None
    return PolicyValue(
        kind="years",
        raw=raw,
        canonical=canonical,
        confidence="parsed" if canonical is not None else "invalid",
    )


def _attempt_value(text: str) -> PolicyValue | None:
    matches = list(ATTEMPT_LIMIT.finditer(text))
    if not matches:
        return None
    if len(matches) != 1:
        return PolicyValue(
            kind="attempts",
            raw=" | ".join(match.group(0) for match in matches[:4]),
            canonical=None,
            confidence="ambiguous",
        )
    match = matches[0]
    value = int(match["after"] or match["before"])
    canonical = str(value) if 0 <= value <= 50 else None
    return PolicyValue(
        kind="attempts",
        raw=match.group(0),
        canonical=canonical,
        confidence="parsed" if canonical is not None else "invalid",
    )


def _reservation_value(text: str) -> PolicyValue | None:
    percentages = percentage_tokens(text)
    if not percentages:
        return None
    if len(percentages) != 1 or not PERCENT_CONTEXT.search(text):
        return PolicyValue(
            kind="percentage",
            raw=" | ".join(item.raw for item in percentages[:4]),
            canonical=None,
            confidence="ambiguous",
        )
    item = percentages[0]
    return PolicyValue(
        kind="percentage",
        raw=item.raw,
        canonical=item.canonical,
        confidence=item.confidence,
    )


def _fee_value(text: str) -> PolicyValue | None:
    amounts = amount_tokens(text)
    if amounts:
        if len(amounts) != 1:
            return PolicyValue(
                kind="amount",
                raw=" | ".join(item.raw for item in amounts[:4]),
                canonical=None,
                confidence="ambiguous",
            )
        item = amounts[0]
        return PolicyValue(
            kind="amount",
            raw=item.raw,
            canonical=item.canonical,
            confidence=item.confidence,
        )
    if EXEMPTION_WORD.search(text):
        return PolicyValue(kind="boolean", raw="exempt", canonical="true", confidence="parsed")
    return None


def _text_value(text: str) -> PolicyValue:
    value = normalize(text)
    return PolicyValue(
        kind="text",
        raw=text[:MAX_SCOPE_LENGTH],
        canonical=hashlib.sha256(value.encode("utf-8")).hexdigest()[:24],
        confidence="parsed",
    )


def _value_for(kind: PolicyKind, text: str) -> PolicyValue | None:
    if kind == "age_relaxation":
        return _age_relaxation_value(text)
    if kind == "attempt_limit":
        return _attempt_value(text)
    if kind == "reservation":
        return _reservation_value(text)
    if kind == "fee_exemption":
        return _fee_value(text)
    if kind in {
        "domicile",
        "nationality",
        "disability",
        "certificate_requirement",
        "category_requirement",
    }:
        return _text_value(text)
    return None


def _rule_status(
    evidence: Evidence, text: str, value: PolicyValue | None
) -> tuple[PolicyStatus, list[str]]:
    reasons: list[str] = []
    if NEGATED.search(text):
        reasons.append("The passage explicitly negates or limits the policy statement.")
        return "negated", reasons
    if evidence.extraction_method == "ocr":
        reasons.append("OCR transcription must be checked against the source PDF page.")
    if value is None:
        reasons.append("No bounded structured value was parsed from the policy statement.")
        return "review_only", reasons
    if value.confidence != "parsed":
        reasons.append("The printed policy value is ambiguous or outside supported bounds.")
        return "ambiguous", reasons
    if reasons:
        return "review_only", reasons
    return "parsed", reasons


def _rule_id(evidence: Evidence, kind: PolicyKind, scopes: Sequence[str]) -> str:
    digest = hashlib.sha256(
        f"{evidence.document_id}|{evidence.page}|{kind}|{','.join(scopes)}|{evidence.text}".encode(
            "utf-8"
        )
    ).hexdigest()[:20]
    return f"policy-{digest}"


def extract_policy_rules(document: ExtractedDocument) -> list[PolicyRule]:
    rules: list[PolicyRule] = []
    for line in document.lines:
        pattern = _pattern(line.text)
        if pattern is None:
            continue
        scopes = policy_scopes(line.text)
        value = _value_for(pattern.kind, line.text)
        status, reasons = _rule_status(line.evidence, line.text, value)
        if pattern.kind in {"reservation", "age_relaxation", "fee_exemption"} and not scopes:
            reasons.append(
                "No explicit category scope was parsed; applicability remains uncertain."
            )
            if status == "parsed":
                status = "review_only"
        rules.append(
            PolicyRule(
                id=_rule_id(line.evidence, pattern.kind, scopes),
                kind=pattern.kind,
                risk=pattern.risk,
                priority=pattern.priority,
                scope=scopes,
                evidence=line.evidence,
                value=value,
                status=status,
                review_reasons=reasons,
            )
        )
        if len(rules) >= MAX_RULES_PER_DOCUMENT:
            break
    return rules


def _scope_key(rule: PolicyRule) -> tuple[str, ...]:
    return tuple(sorted(rule.scope))


def _pair_score(original: PolicyRule, revised: PolicyRule) -> tuple[int, int, int]:
    if original.kind != revised.kind:
        return (999, 999, 999)
    scopes_a = _scope_key(original)
    scopes_b = _scope_key(revised)
    scope_penalty = 0 if scopes_a == scopes_b else 1 if not scopes_a or not scopes_b else 4
    page_penalty = abs(original.evidence.page - revised.evidence.page)
    value_penalty = 0
    if original.value and revised.value and original.value.canonical == revised.value.canonical:
        value_penalty -= 2
    return (scope_penalty, page_penalty, value_penalty)


def _pair_rules(
    original: Sequence[PolicyRule], revised: Sequence[PolicyRule]
) -> tuple[list[tuple[PolicyRule, PolicyRule]], list[PolicyRule], list[PolicyRule]]:
    remaining = list(revised)
    pairs: list[tuple[PolicyRule, PolicyRule]] = []
    removed: list[PolicyRule] = []
    for first in original:
        candidates = [item for item in remaining if item.kind == first.kind]
        if not candidates:
            removed.append(first)
            continue
        best = min(candidates, key=lambda item: _pair_score(first, item))
        if _pair_score(first, best)[0] >= 4:
            removed.append(first)
            continue
        pairs.append((first, best))
        remaining.remove(best)
    return pairs, removed, remaining


def _decimal_delta(original: PolicyRule, revised: PolicyRule) -> str | None:
    if not original.value or not revised.value:
        return None
    if original.value.kind not in {"years", "attempts", "percentage", "amount"}:
        return None
    if original.value.kind != revised.value.kind:
        return None
    if original.value.canonical is None or revised.value.canonical is None:
        return None
    try:
        delta = Decimal(revised.value.canonical) - Decimal(original.value.canonical)
    except (InvalidOperation, ValueError):
        return None
    normalized = delta.normalize()
    return format(normalized, "f")


def _classify_pair(
    original: PolicyRule, revised: PolicyRule
) -> tuple[PolicyChangeKind, str | None]:
    if original.status != "parsed" or revised.status != "parsed":
        return "ambiguous", None
    scopes_a = _scope_key(original)
    scopes_b = _scope_key(revised)
    if scopes_a != scopes_b:
        return "scope_changed", _decimal_delta(original, revised)
    first = original.value.canonical if original.value else None
    second = revised.value.canonical if revised.value else None
    if first != second:
        if (
            original.value
            and revised.value
            and (original.value.kind == "text" or revised.value.kind == "text")
        ):
            return "wording_changed", None
        return "value_changed", _decimal_delta(original, revised)
    if normalize(original.evidence.text) != normalize(revised.evidence.text):
        return "same_value", _decimal_delta(original, revised)
    return "same_value", _decimal_delta(original, revised)


def _change_id(kind: PolicyKind, original: PolicyRule | None, revised: PolicyRule | None) -> str:
    digest = hashlib.sha256(
        f"{kind}|{original.id if original else '-'}|{revised.id if revised else '-'}".encode(
            "utf-8"
        )
    ).hexdigest()[:20]
    return f"policy-change-{digest}"


def _summary(
    kind: PolicyKind,
    change: PolicyChangeKind,
    original: PolicyRule | None,
    revised: PolicyRule | None,
    delta: str | None,
) -> str:
    label = kind.replace("_", " ")
    if change == "added":
        return (
            f"A {label} statement appears only in the revised notice; "
            "applicability is not inferred."
        )
    if change == "removed":
        return (
            f"A {label} statement appears only in the original notice; withdrawal is not inferred."
        )
    if change == "scope_changed":
        return f"The printed category scope changed for the matched {label} statement."
    if change == "value_changed":
        suffix = f" Printed numeric delta: {delta}." if delta is not None else ""
        return f"The printed structured value changed for the matched {label} statement.{suffix}"
    if change == "ambiguous":
        return f"The matched {label} statement contains review-only or ambiguous policy evidence."
    if change == "same_value":
        return f"The matched {label} statement preserves the same supported structured value."
    return f"The matched {label} wording changed; inspect both source passages."


def compare_policy_rules(
    original_rules: Sequence[PolicyRule], revised_rules: Sequence[PolicyRule]
) -> list[PolicyChange]:
    pairs, removed, added = _pair_rules(original_rules, revised_rules)
    changes: list[PolicyChange] = []
    for first, second in pairs:
        change, delta = _classify_pair(first, second)
        pattern = _PATTERN_BY_KIND[first.kind]
        changes.append(
            PolicyChange(
                id=_change_id(first.kind, first, second),
                kind=first.kind,
                risk=pattern.risk,
                priority=pattern.priority,
                change=change,
                original=first,
                revised=second,
                numeric_delta=delta,
                summary=_summary(first.kind, change, first, second, delta),
                review_required=change != "same_value",
            )
        )
    for rule in removed:
        pattern = _PATTERN_BY_KIND[rule.kind]
        changes.append(
            PolicyChange(
                id=_change_id(rule.kind, rule, None),
                kind=rule.kind,
                risk=pattern.risk,
                priority=pattern.priority,
                change="removed",
                original=rule,
                summary=_summary(rule.kind, "removed", rule, None, None),
            )
        )
    for rule in added:
        pattern = _PATTERN_BY_KIND[rule.kind]
        changes.append(
            PolicyChange(
                id=_change_id(rule.kind, None, rule),
                kind=rule.kind,
                risk=pattern.risk,
                priority=pattern.priority,
                change="added",
                revised=rule,
                summary=_summary(rule.kind, "added", None, rule, None),
            )
        )
    return sorted(changes, key=lambda item: (item.priority, item.kind, item.id))


def build_policy_report(original: ExtractedDocument, revised: ExtractedDocument) -> PolicyReport:
    first = extract_policy_rules(original)
    second = extract_policy_rules(revised)
    warnings = list(dict.fromkeys([*original.warnings, *revised.warnings]))
    if len(first) >= MAX_RULES_PER_DOCUMENT or len(second) >= MAX_RULES_PER_DOCUMENT:
        warnings.append("Policy extraction reached the per-document rule safety limit.")
    return PolicyReport(
        original_rules=first,
        revised_rules=second,
        changes=compare_policy_rules(first, second),
        warnings=warnings,
    )


def policy_counts(rules: Iterable[PolicyRule]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for rule in rules:
        counts[rule.kind] += 1
    return dict(sorted(counts.items()))
