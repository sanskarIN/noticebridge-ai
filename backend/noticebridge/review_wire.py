"""Strict local wire protocol and private-file operations for human evidence review.

No parser in this module runs a PDF worker or sends network requests.  Review
payloads can include source quotations and therefore must not appear in logs.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Iterable

MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_JSON_DEPTH = 32
MAX_STRING_CHARS = 8192
MAX_REVIEW_CASES = 4000
MAX_REVIEW_DECISIONS = 4000
MAX_EVENTS = 16000
MAX_FILENAME_CHARS = 200
SCHEMA_VERSION = 1
HEX64 = re.compile(r"^[a-f0-9]{64}$", re.ASCII)
TOKEN = re.compile(r"^[a-z][a-z0-9_-]{0,63}$", re.ASCII)
CASE_ID = re.compile(r"^case-[0-9a-f]{24}$", re.ASCII)
REVIEWER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$", re.ASCII)
BIDI = frozenset(chr(i) for i in [0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)])


class ReviewWireError(ValueError):
    """Malformed or unsafe review material.  Never includes attacker-controlled text."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ReviewWireError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_bytes(value: object) -> bytes:
    """Deterministic JSON representation used for references, not signatures.

    JSON hashing detects accidental substitution, but does NOT authenticate a
    person, a reviewer, an organization or a notice issuer.
    """
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def canonical_digest(value: object) -> str:
    return digest(canonical_bytes(value))


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON field in review material")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ReviewWireError("Nonfinite number in review material")


def _finite_float(token: str) -> float:
    value = float(token)
    require(math.isfinite(value), "Nonfinite number in review material")
    return value


def _check_depth(raw: bytes) -> None:
    """Bound JSON nesting before allocating a parsed recursive object."""
    depth = 0
    quoted = False
    escaped = False
    for char in raw:
        if quoted:
            if escaped:
                escaped = False
            elif char == 92:  # backslash
                escaped = True
            elif char == 34:
                quoted = False
        elif char == 34:
            quoted = True
        elif char in (91, 123):
            depth += 1
            require(depth <= MAX_JSON_DEPTH, "Review JSON nesting limit exceeded")
        elif char in (93, 125):
            depth -= 1
            require(depth >= 0, "Invalid review JSON closing delimiter")
    require(depth == 0 and not quoted, "Malformed review JSON nesting")


def _check_shape(value: object, *, budget: list[int]) -> None:
    """Do not allow an excessive number of tiny JSON members or large strings."""
    budget[0] -= 1
    require(budget[0] >= 0, "Review JSON contains too many elements")
    if isinstance(value, dict):
        require(len(value) <= MAX_EVENTS, "Too many review object properties")
        for key, child in value.items():
            require(
                isinstance(key, str) and len(key) <= MAX_STRING_CHARS,
                "Invalid review JSON property name",
            )
            _check_shape(child, budget=budget)
    elif isinstance(value, list):
        require(len(value) <= MAX_EVENTS, "Too many review list members")
        for child in value:
            _check_shape(child, budget=budget)
    elif isinstance(value, str):
        require(len(value) <= MAX_STRING_CHARS, "Review string length limit exceeded")


def strict_json(raw: bytes, *, limit: int = MAX_JSON_BYTES) -> object:
    require(
        type(raw) is bytes and 0 < len(raw) <= limit,
        "Review JSON must be nonempty and within the size limit",
    )
    _check_depth(raw)
    try:
        result = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except ReviewWireError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ReviewWireError("Review material is not valid UTF-8 JSON") from exc
    _check_shape(result, budget=[80000])
    return result


def shape(value: object, required: Iterable[str], *, label: str) -> dict[str, Any]:
    required_keys = set(required)
    require(type(value) is dict and value.keys() == required_keys, f"Invalid {label} fields")
    return value


def text_field(value: object, *, label: str, limit: int = 500, allow_empty: bool = False) -> str:
    require(
        type(value) is str and len(value) <= limit and (allow_empty or bool(value.strip())),
        f"Invalid {label}",
    )
    # Normalize for display without altering evidence quotations: only reject
    # format controls in reviewer names, tags and notes, not source PDF quotes.
    require("\x00" not in value, f"Invalid {label}")
    return value


def clean_note(value: object, *, limit: int = 1000) -> str:
    note = text_field(value, label="review note", limit=limit, allow_empty=True)
    require(not any(char in BIDI for char in note), "Review note has unsafe display controls")
    require(
        not any(unicodedata.category(char) == "Cc" and char not in "\n\t" for char in note),
        "Review note has invalid control characters",
    )
    return note.strip()


def sha256_field(value: object, *, label: str) -> str:
    require(type(value) is str and HEX64.fullmatch(value) is not None, f"Invalid {label}")
    return value


def case_id_field(value: object) -> str:
    require(type(value) is str and CASE_ID.fullmatch(value) is not None, "Invalid review case ID")
    return value


def reviewer_id_field(value: object) -> str:
    require(
        type(value) is str and REVIEWER_ID.fullmatch(value) is not None,
        "Invalid reviewer pseudonym",
    )
    return value


def token_field(value: object, *, label: str) -> str:
    require(type(value) is str and TOKEN.fullmatch(value) is not None, f"Invalid {label}")
    return value


def source_filename(value: object) -> str:
    filename = text_field(value, label="source display filename", limit=MAX_FILENAME_CHARS)
    require(
        "/" not in filename and "\\" not in filename and not any(c in BIDI for c in filename),
        "Invalid source display filename",
    )
    require(
        not filename.startswith(".") and filename.casefold().endswith(".pdf"),
        "Source display filename must end in PDF",
    )
    return filename


def safe_json_path(path: Path) -> None:
    require(path.suffix.casefold() == ".json", "Private review output must end in .json")
    require(path.parent.is_dir(), "Private review output directory does not exist")
    require(not path.is_symlink() and not path.exists(), "Private review output already exists")


def private_write(path: Path, value: object, *, limit: int = MAX_JSON_BYTES) -> str:
    """Atomically create a no-clobber, restrictive JSON file on the same volume.

    ``os.link`` fails on existing destinations, including symlinks, even if
    someone creates the destination after preflight.  On filesystems lacking
    hard-link support we fail closed rather than overwrite somebody's record.
    """
    content = canonical_bytes(value) + b"\n"
    require(0 < len(content) <= limit, "Private review export exceeds size limit")
    safe_json_path(path)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b", prefix=".noticebridge-review-", suffix=".tmp", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            os.fchmod(stream.fileno(), 0o600) if hasattr(os, "fchmod") else None
            count = stream.write(content)
            require(count == len(content), "Private review export was not fully written")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    except FileExistsError as exc:
        raise ReviewWireError("Private review output already exists") from exc
    except OSError as exc:
        raise ReviewWireError("Private review export could not be created") from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return digest(content)


def private_read(path: Path, *, limit: int = MAX_JSON_BYTES) -> object:
    """Read an explicit, bounded regular file without following path symlinks.

    Checking a file extension alone is not enough: a local attacker could
    replace a path with a symlink, pipe or device before an operator imports a
    supposedly private PDF-review JSON file. Verify both its directory entry
    and its opened handle without exposing its contents through errors.
    """
    require(path.suffix.casefold() == ".json", "Review input must be a JSON file")
    try:
        entry = path.lstat()
        require(stat.S_ISREG(entry.st_mode), "Private review input is not a regular file")
        require(0 < entry.st_size <= limit, "Private review input exceeds the size budget")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as source:
            opened = os.fstat(source.fileno())
            require(stat.S_ISREG(opened.st_mode), "Private input changed into a non-regular file")
            if os.name == "posix":
                require(
                    (entry.st_ino, entry.st_dev) == (opened.st_ino, opened.st_dev),
                    "Private input was substituted while opening",
                )
            content = source.read(limit + 1)
    except ReviewWireError:
        raise
    except (OSError, ValueError) as exc:
        raise ReviewWireError("Unable to read private review JSON") from exc
    return strict_json(content, limit=limit)


def manifest_header(kind: str, fingerprints: tuple[str, str]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": token_field(kind, label="manifest kind"),
        "source_fingerprints": {
            "original": sha256_field(fingerprints[0], label="original source fingerprint"),
            "revised": sha256_field(fingerprints[1], label="revised source fingerprint"),
        },
        "authority_verified": False,
    }


def private_write_bundle(
    entries: Iterable[tuple[Path, object]], *, limit_each: int = MAX_JSON_BYTES
) -> list[str]:
    """Publish multiple related local JSON files with no overwrite.

    Every destination is preflighted before any name is created.  All contents
    are first fully written and synced in destination directories.  Publishing
    by hard link is exclusive, and on an error we remove only output links
    still pointing to our own staged inode.  This is an *all-or-cleanup*
    best-effort operation, not an atomic multi-file transaction on power loss.
    Consumers must verify the packet SHA-256 before trusting a coordinator key.
    """
    planned = list(entries)
    require(1 <= len(planned) <= 8, "Invalid private export file count")
    require(
        len({os.path.abspath(str(path)) for path, _ in planned}) == len(planned),
        "Private export destinations must differ",
    )
    staged: list[tuple[Path, Path, bytes]] = []
    published: list[tuple[Path, Path]] = []
    for destination, _ in planned:
        safe_json_path(destination)
    try:
        for destination, value in planned:
            content = canonical_bytes(value) + b"\n"
            require(0 < len(content) <= limit_each, "Private export item exceeds the size limit")
            with tempfile.NamedTemporaryFile(
                mode="w+b",
                prefix=".noticebridge-review-",
                suffix=".tmp",
                dir=destination.parent,
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                staged.append((temporary, destination, content))
                if hasattr(os, "fchmod"):
                    os.fchmod(stream.fileno(), 0o600)
                written = stream.write(content)
                require(written == len(content), "Incomplete private export staging write")
                stream.flush()
                os.fsync(stream.fileno())
        for temporary, destination, _ in staged:
            os.link(temporary, destination)
            published.append((temporary, destination))
    except (OSError, ReviewWireError) as exc:
        for temporary, destination in published:
            try:
                if (
                    destination.exists()
                    and temporary.exists()
                    and os.path.samefile(temporary, destination)
                ):
                    destination.unlink()
            except OSError:
                pass
        raise ReviewWireError("Unable to publish the complete private review bundle") from exc
    finally:
        for temporary, _, _ in staged:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return [digest(content) for _, _, content in staged]
