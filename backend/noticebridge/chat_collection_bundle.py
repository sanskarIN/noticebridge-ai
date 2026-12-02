"""Pin and verify a local collection audit bundle without exposing notice text.

The manifest is an inventory of exact bytes, not a signature or a proof that
any artifact is accurate. Only independently selected manifest digests can
establish that a particular previously pinned manifest was supplied.
"""

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

MIB = 1024 * 1024
MAX_MANIFEST = 16 * 1024
MAX_TOTAL = 64 * MIB
FORMAT = "noticebridge-collection-bundle-manifest"
RESULT_FORMAT = "noticebridge-collection-bundle-audit"
POLICY = "Exact local artifact inventory; no issuer authentication or answer accuracy claim."
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class BundleError(ValueError):
    """An invalid or inconsistent local bundle."""


@dataclass(frozen=True)
class Artifact:
    filename: str
    maximum: int
    dependencies: tuple[str, ...] = ()


# Explicit filenames prevent paths supplied by an untrusted manifest from
# becoming filesystem instructions. No directory walk is performed.
ARTIFACTS = {
    "snapshot": Artifact("snapshot.json", 20 * MIB),
    "packet": Artifact("packet.json", 12 * MIB, ("snapshot",)),
    "quality": Artifact("quality.json", 6 * MIB, ("snapshot",)),
    "references": Artifact("references.json", 12 * MIB, ("snapshot",)),
    "overlap": Artifact("overlap.json", 4 * MIB, ("snapshot",)),
    "usage": Artifact("usage.json", 2 * MIB, ("snapshot", "packet")),
    "question_brief": Artifact("question-brief.json", MIB // 2, ("snapshot", "packet")),
    "question_difference": Artifact("question-difference.json", MIB // 8, ("snapshot", "packet")),
    "labels": Artifact("labels.json", MIB // 2, ("snapshot",)),
    "evaluation": Artifact("evaluation.json", MIB // 2, ("snapshot", "labels")),
    "variants": Artifact("variants.json", MIB // 2, ("snapshot", "labels")),
}


@dataclass(frozen=True)
class Pin:
    role: str
    size: int
    sha256: str

    def wire(self) -> dict:
        return {"role": self.role, "bytes": self.size, "sha256": self.sha256}


@dataclass(frozen=True)
class Check:
    """Safe outcome from a concrete audit, not its potentially private payload."""

    role: str
    full_scope: bool = True
    review_required: bool = False


@dataclass(frozen=True)
class Inspection:
    documents: int
    native_coverage_limited: bool
    pdf_set_matches: bool | None
    checks: tuple[Check, ...]
    question_turns: int | None = None


class Inspector(Protocol):
    def __call__(self, artifacts: dict[str, bytes], pdfs: list[Path] | None) -> Inspection: ...


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical_json(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=True, indent=2, allow_nan=False) + "\n").encode("ascii")


def fail() -> None:
    # Fixed message: no paths, source text, questions, or raw JSON values.
    raise BundleError("Invalid collection bundle.")


def pairs(items: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in items:
        if key in result:
            fail()
        result[key] = value
    return result


def strict_json(raw: bytes) -> dict:
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_MANIFEST:
        fail()
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                           parse_constant=lambda _: fail())
    except (UnicodeError, ValueError, RecursionError) as error:
        raise BundleError("Invalid collection bundle.") from error
    if type(value) is not dict:
        fail()
    return value


def validate_digest(value: object) -> str:
    if type(value) is not str or SHA256.fullmatch(value) is None:
        fail()
    return value


def validate_roles(roles: set[str]) -> None:
    if "snapshot" not in roles or not roles <= ARTIFACTS.keys():
        fail()
    for role in roles:
        if not set(ARTIFACTS[role].dependencies) <= roles:
            fail()


def parse_manifest(raw: bytes) -> tuple[Pin, ...]:
    value = strict_json(raw)
    if set(value) != {"format", "version", "policy", "authority_verified", "artifacts"}:
        fail()
    if (value["format"] != FORMAT or type(value["version"]) is not int
            or value["version"] != 1 or value["policy"] != POLICY
            or value["authority_verified"] is not False):
        fail()
    rows = value["artifacts"]
    if type(rows) is not list or not 1 <= len(rows) <= len(ARTIFACTS):
        fail()
    pins = []
    seen = set()
    total = 0
    for row in rows:
        if type(row) is not dict or set(row) != {"role", "bytes", "sha256"}:
            fail()
        role = row["role"]
        if type(role) is not str or role not in ARTIFACTS or role in seen:
            fail()
        size = row["bytes"]
        if type(size) is not int or not 1 <= size <= ARTIFACTS[role].maximum:
            fail()
        total += size
        if total > MAX_TOTAL:
            fail()
        pins.append(Pin(role, size, validate_digest(row["sha256"])))
        seen.add(role)
    validate_roles(seen)
    if [pin.role for pin in pins] != sorted(seen):
        fail()
    return tuple(pins)


def manifest_for(pins: tuple[Pin, ...]) -> bytes:
    raw = canonical_json({
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "artifacts": [pin.wire() for pin in sorted(pins, key=lambda pin: pin.role)],
    })
    parse_manifest(raw)
    return raw


def root_directory(root: Path) -> Path:
    # The caller selects the root; reject a symlink at the final component.
    # This is not a sandbox against concurrent replacement of ancestor paths.
    if root.is_symlink() or not root.is_dir():
        fail()
    return root.resolve(strict=True)


def read_regular(path: Path, maximum: int) -> bytes:
    """Bound actual reads, reject special files, and detect ordinary concurrent edits."""
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or not 1 <= before.st_size <= maximum:
            fail()
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode):
                fail()
            # Python's Windows path-stat and handle-stat implementations can
            # disagree on file identifiers and creation-time precision.
            # Compare each source with another reading from the SAME API.
            if os.name != "nt" and not os.path.samestat(before, opened):
                fail()
            if opened.st_size != before.st_size:
                fail()
            raw = stream.read(maximum + 1)
            after = os.fstat(stream.fileno())
        ending = path.lstat()
        if (len(raw) != before.st_size or len(raw) > maximum
                or not stat.S_ISREG(ending.st_mode)
                or not os.path.samestat(before, ending)
                or ending.st_size != before.st_size
                or ending.st_mtime_ns != before.st_mtime_ns
                or ending.st_ctime_ns != before.st_ctime_ns
                or not os.path.samestat(opened, after)
                or after.st_size != opened.st_size
                or after.st_mtime_ns != opened.st_mtime_ns
                or after.st_ctime_ns != opened.st_ctime_ns):
            fail()
        if os.name == "nt":
            # Reopen the path to compare TWO handle-based identities. This
            # retains a file-replacement check without relying on different
            # Windows path-vs-handle stat implementations.
            current_fd = os.open(path, flags)
            try:
                current = os.fstat(current_fd)
                if not stat.S_ISREG(current.st_mode) or not os.path.samestat(opened, current):
                    fail()
            finally:
                os.close(current_fd)
        return raw
    except OSError as error:
        raise BundleError("Invalid collection bundle.") from error


def present_roles(root: Path) -> set[str]:
    roles = set()
    for role, spec in ARTIFACTS.items():
        # A dangling symlink is not treated as absent.
        try:
            (root / spec.filename).lstat()
        except FileNotFoundError:
            continue
        roles.add(role)
    return roles


def create_manifest(root: Path) -> bytes:
    root = root_directory(root)
    roles = present_roles(root)
    validate_roles(roles)
    total = 0
    pins = []
    for role in sorted(roles):
        spec = ARTIFACTS[role]
        raw = read_regular(root / spec.filename, min(spec.maximum, MAX_TOTAL - total))
        total += len(raw)
        pins.append(Pin(role, len(raw), digest(raw)))
    if present_roles(root) != roles:
        fail()
    return manifest_for(tuple(pins))


def load_pinned(root: Path, pins: tuple[Pin, ...]) -> dict[str, bytes]:
    root = root_directory(root)
    if present_roles(root) != {pin.role for pin in pins}:
        fail()
    result = {}
    for pin in pins:
        spec = ARTIFACTS[pin.role]
        raw = read_regular(root / spec.filename, pin.size)
        if len(raw) != pin.size or digest(raw) != pin.sha256:
            fail()
        result[pin.role] = raw
    # Checks operate on these same in-memory bytes, never a second read of
    # the artifact files. Recheck inventory to catch ordinary additions/removals.
    if present_roles(root) != set(result):
        fail()
    return result


def required_roles(documents: int) -> set[str]:
    roles = {"snapshot", "packet", "quality", "references", "usage"}
    if documents > 1:
        roles.add("overlap")
    return roles


def summarize(inspection: Inspection, roles: set[str]) -> dict:
    if type(inspection.documents) is not int or not 1 <= inspection.documents <= 6:
        fail()
    if type(inspection.native_coverage_limited) is not bool:
        fail()
    if inspection.pdf_set_matches is not None and type(inspection.pdf_set_matches) is not bool:
        fail()
    if inspection.question_turns is not None and (
        type(inspection.question_turns) is not int or not 0 <= inspection.question_turns <= 24
    ):
        fail()
    if ("packet" in roles) != (inspection.question_turns is not None):
        fail()
    if "packet" not in roles and inspection.pdf_set_matches is not None:
        fail()
    checks = {}
    for check in inspection.checks:
        if (check.role not in roles or check.role in checks
                or type(check.full_scope) is not bool or type(check.review_required) is not bool):
            fail()
        checks[check.role] = check
    if set(checks) != roles:
        fail()
    missing = sorted(required_roles(inspection.documents) - roles)
    partial = sorted(role for role, check in checks.items() if not check.full_scope)
    review = sorted(role for role, check in checks.items() if check.review_required)
    reasons = []
    if missing:
        reasons.append("required_artifacts_missing")
    if partial:
        reasons.append("audit_scope_limited")
    if inspection.pdf_set_matches is None:
        reasons.append("pdf_bytes_unchecked")
    if inspection.question_turns == 0:
        reasons.append("no_recorded_question_turns")
    if "labels" in roles and not {"evaluation", "variants"} & roles:
        reasons.append("labels_without_recorded_evaluation")
    if inspection.pdf_set_matches is False:
        status = "pdf_set_mismatch"
    elif reasons:
        status = "incomplete"
    elif review or inspection.native_coverage_limited:
        status = "consistent_with_review_flags"
    else:
        status = "structurally_consistent"
    return {
        "status": status,
        "incomplete_reasons": reasons,
        "missing_required_roles": missing,
        "limited_scope_roles": partial,
        "review_required_roles": review,
        "documents": inspection.documents,
        "question_turns": inspection.question_turns,
        "native_coverage_limited": inspection.native_coverage_limited,
        "pdf_byte_set_matches": inspection.pdf_set_matches,
        "checks": [{"role": role, "full_scope": checks[role].full_scope,
                    "review_required": checks[role].review_required} for role in sorted(checks)],
    }


def verify_artifacts(
    artifacts: dict[str, bytes], manifest: bytes, inspect: Inspector, *,
    expected_manifest_sha256: str | None = None, pdfs: list[Path] | None = None,
) -> dict:
    """Recompute audits from exact pinned bytes, including portable archive inputs."""
    pins = parse_manifest(manifest)
    fingerprint = digest(manifest)
    if expected_manifest_sha256 is not None:
        if validate_digest(expected_manifest_sha256) != fingerprint:
            fail()
    roles = {p.role for p in pins}
    if pdfs is not None and (not 1 <= len(pdfs) <= 6 or "packet" not in roles):
        fail()
    if type(artifacts) is not dict or set(artifacts) != roles:
        fail()
    # Copy the mapping, but not immutable byte buffers. Auditors cannot alter
    # the caller's inventory. Each buffer is independently bound to the manifest.
    artifacts = dict(artifacts)
    for pin in pins:
        raw = artifacts[pin.role]
        if type(raw) is not bytes or len(raw) != pin.size or digest(raw) != pin.sha256:
            fail()
    inspection = inspect(artifacts, pdfs)
    if (pdfs is None) != (inspection.pdf_set_matches is None):
        fail()
    result = summarize(inspection, roles)
    # Never copy raw auditor dictionaries into the public result. The typed
    # Inspection contract admits only fixed role names, counts and booleans.
    return {
        "format": RESULT_FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "native_extraction_replayed": False,
        "retrieval_replayed": False,
        "human_label_independence_verified": False,
        "evaluation_adequacy_verified": False,
        "collection_answer_coverage_verified": False,
        "release_readiness_verified": False,
        "manifest_authenticated": False,
        "expected_manifest_digest_matched": expected_manifest_sha256 is not None,
        "manifest_sha256": fingerprint,
        "artifacts": [pin.wire() for pin in pins],
        **result,
    }


def verify_bundle(
    root: Path, manifest: bytes, inspect: Inspector, *,
    expected_manifest_sha256: str | None = None, pdfs: list[Path] | None = None,
) -> dict:
    pins = parse_manifest(manifest)
    if expected_manifest_sha256 is not None:
        if validate_digest(expected_manifest_sha256) != digest(manifest):
            fail()
    if pdfs is not None and (not 1 <= len(pdfs) <= 6 or "packet" not in {p.role for p in pins}):
        fail()
    artifacts = load_pinned(root, pins)
    return verify_artifacts(
        artifacts, manifest, inspect, expected_manifest_sha256=expected_manifest_sha256, pdfs=pdfs,
    )
