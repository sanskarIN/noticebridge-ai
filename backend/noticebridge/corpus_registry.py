"""Offline, privacy-aware source corpus registry for notice evaluation.

This registry tracks immutable PDF fingerprints, issuer/event families, review
permissions, and development-vs-held-out cohorts.  It does *not* download URLs,
verify publisher authenticity, adjudicate facts, or publish source documents.

The split is enforced on declared event families and bytes.  Metadata alone
cannot prove two differently named PDFs are not near duplicates; the separate
local fingerprint analyzer provides review-only similarity warnings.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import re
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

from .review_wire import (
    ReviewWireError,
    canonical_digest,
    require,
    sha256_field,
    text_field,
)

Cohort = Literal["development", "holdout", "fictional_demo"]
Rights = Literal["permission_safe", "link_only", "unknown"]
NoticeRole = Literal["original", "revised", "standalone"]
State = Literal["collecting", "frozen"]

CORPUS_SCHEMA = "noticebridge-source-corpus"
MAX_CORPUS_ENTRIES = 2000
MAX_EVENT_FAMILIES = 1200
MAX_ISSUERS = 200
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PAGES = 80
MAX_NOTE_LENGTH = 700
MAX_URL_LENGTH = 1600
MAX_ORIGIN_HOST = 253
ISSUER = re.compile(r"^[a-z][a-z0-9_-]{1,63}$", re.ASCII)
EVENT = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,95}$", re.ASCII)
SOURCE_ID = re.compile(r"^src-[0-9a-f]{24}$", re.ASCII)
VALID_COHORTS = frozenset({"development", "holdout", "fictional_demo"})
VALID_RIGHTS = frozenset({"permission_safe", "link_only", "unknown"})
VALID_ROLES = frozenset({"original", "revised", "standalone"})
BIDI_CONTROLS = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")


@dataclass(frozen=True)
class SourceRecord:
    source_id: str
    issuer_id: str
    event_family: str
    notice_role: NoticeRole
    cohort: Cohort
    source_url: str | None
    retrieved_on: str
    published_on: str | None
    sha256: str
    pdf_bytes: int
    page_count: int
    rights: Rights
    permission_note: str
    source_filename: str
    text_signature: dict[str, Any] | None = None


@dataclass(frozen=True)
class CorpusRegistry:
    kind: str
    schema_version: int
    state: State
    sources: tuple[SourceRecord, ...] = ()
    authority_verified: bool = False
    accuracy_established: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "schema_version": self.schema_version,
            "state": self.state,
            "sources": [asdict(item) for item in self.sources],
            "authority_verified": False,
            "accuracy_established": False,
        }


@dataclass(frozen=True)
class CorpusAudit:
    valid: bool
    source_count: int
    cohort_counts: dict[str, int]
    issuer_count: int
    event_family_count: int
    heldout_event_count: int
    cross_cohort_byte_collisions: int
    cross_cohort_family_collisions: int
    no_source_url: int
    unknown_rights: int
    private_only_sources: int
    repeated_notice_roles: int
    near_duplicate_warnings: int
    warnings: tuple[str, ...]

    def summary(self) -> dict[str, Any]:
        return asdict(self)


def new_registry() -> CorpusRegistry:
    return CorpusRegistry(kind=CORPUS_SCHEMA, schema_version=1, state="collecting")


def _identifier(value: object, *, pattern: re.Pattern, name: str) -> str:
    require(type(value) is str and pattern.fullmatch(value) is not None, f"Invalid {name}")
    return value


def _date(value: object, *, optional: bool = False, name: str = "date") -> str | None:
    if optional and value is None:
        return None
    require(
        type(value) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value), f"Invalid {name}"
    )
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ReviewWireError(f"Invalid {name}") from exc
    require(1900 <= parsed.year <= 2200, f"Invalid {name} year")
    return value


def _host_is_public(host: str) -> bool:
    """URL metadata must not encode local/private network targets.

    This is a string allowlist, NOT a redirect/DNS policy: this project never
    fetches the URL. A future downloader must implement SSRF protection anew.
    """
    if len(host) > MAX_ORIGIN_HOST or host.endswith("."):
        return False
    host = host.lower()
    if not re.fullmatch(r"[a-z0-9.-]+", host, flags=re.ASCII):
        return False
    if host in {"localhost", "localhost.localdomain"} or host.endswith(
        (
            ".localhost",
            ".local",
            ".internal",
            ".test",
            ".invalid",
            ".example",
        )
    ):
        return False
    if host.startswith(".") or ".." in host or "." not in host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return all(
            len(label) <= 63 and label and not label.startswith("-") and not label.endswith("-")
            for label in host.split(".")
        )
    return address.is_global


def safe_source_url(value: object, *, fictional: bool = False) -> str | None:
    if value is None:
        require(fictional, "Real notice sources require a recorded issuer URL")
        return None
    url = text_field(value, label="source URL", limit=MAX_URL_LENGTH)
    require(not BIDI_CONTROLS.search(url), "Source URL has unsafe display controls")
    require(not any(char.isspace() for char in url), "Source URL contains whitespace")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise ReviewWireError("Invalid source URL encoding or port") from exc
    require(parsed.scheme == "https" and parsed.hostname is not None, "Source URL must use HTTPS")
    require(
        parsed.username is None and parsed.password is None,
        "Source URL cannot embed user credentials",
    )
    require(
        parsed.fragment == "" and port in (None, 443),
        "Source URL cannot contain fragments or nonstandard ports",
    )
    require(_host_is_public(parsed.hostname), "Source URL must name a public issuer host")
    return url


def _filename(value: object) -> str:
    name = text_field(value, label="PDF display filename", limit=200)
    require(
        name.casefold().endswith(".pdf")
        and not name.startswith(".")
        and "/" not in name
        and "\\" not in name
        and not BIDI_CONTROLS.search(name),
        "Invalid PDF display filename",
    )
    return name


def _permission_note(value: object) -> str:
    note = text_field(
        value, label="permission note", limit=MAX_NOTE_LENGTH, allow_empty=True
    ).strip()
    require(not BIDI_CONTROLS.search(note), "Permission note contains bidi controls")
    require("\x00" not in note, "Invalid permission note")
    return note


def _source_id(*, issuer: str, event: str, role: str, sha256: str) -> str:
    return (
        "src-"
        + hashlib.sha256(f"{issuer}\0{event}\0{role}\0{sha256}".encode("ascii")).hexdigest()[:24]
    )


def make_source(
    *,
    issuer_id: str,
    event_family: str,
    notice_role: str,
    cohort: str,
    sha256: str,
    pdf_bytes: int,
    page_count: int,
    source_filename: str,
    source_url: str | None,
    retrieved_on: str,
    published_on: str | None = None,
    rights: str = "unknown",
    permission_note: str = "",
    text_signature: dict[str, Any] | None = None,
) -> SourceRecord:
    issuer = _identifier(issuer_id, pattern=ISSUER, name="issuer identifier")
    event = _identifier(event_family, pattern=EVENT, name="event family")
    require(cohort in VALID_COHORTS, "Invalid development or held-out cohort")
    require(notice_role in VALID_ROLES, "Invalid notice revision role")
    require(rights in VALID_RIGHTS, "Invalid source permission state")
    fingerprint = sha256_field(sha256, label="source PDF hash")
    require(type(pdf_bytes) is int and 0 < pdf_bytes <= MAX_PDF_BYTES, "Invalid source PDF size")
    require(
        type(page_count) is int and 1 <= page_count <= MAX_PAGES, "Invalid source PDF page count"
    )
    source_url = safe_source_url(source_url, fictional=(cohort == "fictional_demo"))
    retrieved = _date(retrieved_on, name="retrieval date")
    published = _date(published_on, optional=True, name="publication date")
    require(
        published is None or published <= retrieved,
        "Publication date cannot follow the recorded retrieval date",
    )
    name = _filename(source_filename)
    note = _permission_note(permission_note)
    if rights == "permission_safe":
        require(len(note) >= 10, "Permission-safe sources need a recorded reuse rationale")
    if text_signature is not None:
        from .corpus_similarity import validate_signature

        validate_signature(text_signature, sha256=fingerprint, page_count=page_count)
    return SourceRecord(
        source_id=_source_id(issuer=issuer, event=event, role=notice_role, sha256=fingerprint),
        issuer_id=issuer,
        event_family=event,
        notice_role=notice_role,
        cohort=cohort,
        source_url=source_url,
        retrieved_on=retrieved,
        published_on=published,
        sha256=fingerprint,
        pdf_bytes=pdf_bytes,
        page_count=page_count,
        rights=rights,
        permission_note=note,
        source_filename=name,
        text_signature=text_signature,
    )


def _source_from_wire(item: object) -> SourceRecord:
    require(
        type(item) is dict and item.keys() == set(SourceRecord.__dataclass_fields__),
        "Invalid corpus source record schema",
    )
    candidate = make_source(**{key: val for key, val in item.items() if key != "source_id"})
    require(
        candidate.source_id == item["source_id"],
        "Corpus record identifier differs from source metadata",
    )
    return candidate


def load_registry(raw: object) -> CorpusRegistry:
    require(
        type(raw) is dict
        and raw.keys()
        == {
            "kind",
            "schema_version",
            "state",
            "sources",
            "authority_verified",
            "accuracy_established",
        },
        "Invalid source corpus schema",
    )
    require(
        raw["kind"] == CORPUS_SCHEMA
        and type(raw["schema_version"]) is int
        and raw["schema_version"] == 1,
        "Unsupported source corpus version",
    )
    require(
        raw["state"] in ("collecting", "frozen")
        and raw["authority_verified"] is False
        and raw["accuracy_established"] is False,
        "Invalid source corpus state or authority claim",
    )
    require(
        type(raw["sources"]) is list and len(raw["sources"]) <= MAX_CORPUS_ENTRIES,
        "Source corpus exceeds record limit",
    )
    sources = tuple(_source_from_wire(item) for item in raw["sources"])
    registry = CorpusRegistry(
        kind=CORPUS_SCHEMA, schema_version=1, state=raw["state"], sources=sources
    )
    # A tampered import is never repaired by dropping duplicate records.
    validate_registry(registry)
    return registry


def _family(source: SourceRecord) -> str:
    return f"{source.issuer_id}/{source.event_family}"


def validate_registry(registry: CorpusRegistry) -> None:
    require(
        registry.kind == CORPUS_SCHEMA
        and registry.schema_version == 1
        and registry.state in ("collecting", "frozen")
        and registry.authority_verified is False
        and registry.accuracy_established is False,
        "Invalid source corpus protocol",
    )
    require(len(registry.sources) <= MAX_CORPUS_ENTRIES, "Too many sources in corpus")
    seen_ids: set[str] = set()
    bytes_seen: dict[str, str] = {}
    families: dict[str, str] = {}
    issuer_ids = set()
    for source in registry.sources:
        recomputed = make_source(
            **{key: value for key, value in asdict(source).items() if key != "source_id"}
        )
        require(recomputed == source, "Corpus source record was modified")
        require(source.source_id not in seen_ids, "Duplicate corpus source record")
        seen_ids.add(source.source_id)
        issuer_ids.add(source.issuer_id)
        # A PDF cannot be independently held out if the exact same bytes are
        # also in development, even under a different event label.
        old = bytes_seen.get(source.sha256)
        require(
            old is None or old == source.cohort,
            "Identical PDF bytes cross the development/held-out split",
        )
        bytes_seen[source.sha256] = source.cohort
        family = _family(source)
        old_family = families.get(family)
        require(
            old_family is None or old_family == source.cohort,
            "Declared event family crosses evaluation cohorts",
        )
        families[family] = source.cohort
    require(
        len(families) <= MAX_EVENT_FAMILIES and len(issuer_ids) <= MAX_ISSUERS,
        "Corpus issuer or event-family budget exceeded",
    )


def append_source(registry: CorpusRegistry, source: SourceRecord) -> CorpusRegistry:
    require(registry.state == "collecting", "Frozen corpus cannot accept new sources")
    updated = CorpusRegistry(
        kind=registry.kind,
        schema_version=registry.schema_version,
        state=registry.state,
        sources=(*registry.sources, source),
    )
    validate_registry(updated)
    return updated


def freeze_registry(registry: CorpusRegistry) -> CorpusRegistry:
    validate_registry(registry)
    require(len(registry.sources) > 0, "Cannot freeze an empty source corpus")
    return CorpusRegistry(
        kind=registry.kind,
        schema_version=registry.schema_version,
        state="frozen",
        sources=registry.sources,
    )


def corpus_digest(registry: CorpusRegistry) -> str:
    validate_registry(registry)
    return canonical_digest(registry.to_dict())


def audit_registry(registry: CorpusRegistry) -> CorpusAudit:
    validate_registry(registry)
    counts = Counter(source.cohort for source in registry.sources)
    cohorts = {name: counts[name] for name in sorted(VALID_COHORTS)}
    families = {_family(source) for source in registry.sources}
    heldout = {_family(source) for source in registry.sources if source.cohort == "holdout"}
    repetitions = Counter(
        (source.issuer_id, source.event_family, source.notice_role, source.cohort)
        for source in registry.sources
    )
    repeated = sum(count - 1 for count in repetitions.values() if count > 1)
    unknown = sum(source.rights == "unknown" for source in registry.sources)
    no_url = sum(source.source_url is None for source in registry.sources)
    private_only = sum(source.rights != "permission_safe" for source in registry.sources)
    warnings = []
    if not heldout:
        warnings.append("No independent held-out event families have been collected")
    if len({source.issuer_id for source in registry.sources if source.cohort == "holdout"}) < 2:
        warnings.append("Held-out sources do not span at least two recorded issuers")
    if unknown:
        warnings.append("Some source reuse permissions remain unknown")
    if repeated:
        warnings.append("Multiple same-role revisions in an event family require manual pairing")
    warnings.append("Recorded issuer URLs and PDF hashes are not proof of issuer authenticity")
    from .corpus_similarity import near_duplicate_pairs

    near = near_duplicate_pairs(registry.sources)
    if near:
        warnings.append(
            "Potential near-duplicate PDF text crosses declared event families; review manually"
        )
    return CorpusAudit(
        valid=True,
        source_count=len(registry.sources),
        cohort_counts=cohorts,
        issuer_count=len({source.issuer_id for source in registry.sources}),
        event_family_count=len(families),
        heldout_event_count=len(heldout),
        cross_cohort_byte_collisions=0,
        cross_cohort_family_collisions=0,
        no_source_url=no_url,
        unknown_rights=unknown,
        private_only_sources=private_only,
        repeated_notice_roles=repeated,
        near_duplicate_warnings=len(near),
        warnings=tuple(warnings),
    )
