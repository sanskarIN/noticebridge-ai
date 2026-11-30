"""Parent-side safety boundary for the disposable local PDF search worker.

The subprocess parses native PDF text without network access or ambient cloud
credentials. This is bounded process separation, *not* an OS security sandbox.
No answer is trusted as official authority and every cited role/page is checked
against the same byte hashes used by the original NoticeBridge comparison.
"""

from __future__ import annotations

import base64
import json
import math
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import asdict
from typing import Any

from .document_search import (
    MAX_DOCUMENT_PAGES,
    MAX_HITS,
    MAX_INDEX_PASSAGES,
    MAX_PASSAGE_CHARS,
    MAX_QUERIES,
    MAX_QUERY_CHARS,
    MAX_SOURCE_BYTES,
    DocumentSearchError,
    SearchAnswer,
    SearchHit,
)
from .document_search_worker import MAX_RESULT_BYTES

SEARCH_TIMEOUT_SECONDS = 45
ENV_ALLOWLIST = (
    "PATH",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "SYSTEMROOT",
    "WINDIR",
    "TMPDIR",
    "TMP",
    "TEMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
)

LIMITATION = (
    "These are extracted PDF text excerpts, not an interpreted comparison or an "
    "issuer-authenticated official notice. Verify against the issuing organization."
)


class SearchWorkerError(RuntimeError):
    """Parser/worker failures never include potentially private source quotations."""


class SearchWorkerTimedOut(SearchWorkerError):
    pass


def _worker_environment() -> dict[str, str]:
    return {key: os.environ[key] for key in ENV_ALLOWLIST if key in os.environ}


def _kill(process: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
            return
        except (ProcessLookupError, OSError):
            pass
    try:
        process.kill()
    except ProcessLookupError:
        pass


def _windows_job(process: subprocess.Popen[bytes]):
    if os.name != "nt":
        return None
    # Use the same per-process Windows Job Object containment helper as the
    # production comparison pipeline. Fail closed if it cannot attach.
    try:
        from .windows_job import WindowsWorkerJob

        return WindowsWorkerJob(process.pid)
    except Exception as exc:
        _kill(process)
        try:
            process.communicate(timeout=2)
        except (subprocess.TimeoutExpired, OSError):
            pass
        raise SearchWorkerError("PDF search process containment failed.") from exc


def _strict_json(payload: bytes) -> dict:
    def unique(pairs: list[tuple[str, object]]) -> dict:
        items: dict[str, object] = {}
        for key, value in pairs:
            if key in items:
                raise SearchWorkerError("PDF search worker response is ambiguous.")
            items[key] = value
        return items

    def reject_nan(_: str) -> None:
        raise SearchWorkerError("PDF search worker response has invalid numbers.")

    def parse_float(raw: str) -> float:
        value = float(raw)
        if not math.isfinite(value):
            raise SearchWorkerError("PDF search worker response has invalid numbers.")
        return value

    try:
        result = json.loads(
            payload,
            object_pairs_hook=unique,
            parse_constant=reject_nan,
            parse_float=parse_float,
        )
    except SearchWorkerError:
        raise
    except (UnicodeError, ValueError, RecursionError, MemoryError) as exc:
        raise SearchWorkerError("PDF search worker did not return valid JSON.") from exc
    if type(result) is not dict:
        raise SearchWorkerError("PDF search worker returned an invalid envelope.")
    return result


def _exact_schema(raw: Any, expected: Any) -> bool:
    """No extra/missing keys and no truthy-bool-as-int coercion at any depth."""
    if type(expected) is dict:
        return (
            type(raw) is dict
            and raw.keys() == expected.keys()
            and all(_exact_schema(raw[key], value) for key, value in expected.items())
        )
    if type(expected) in (list, tuple):
        return (
            type(raw) is list
            and len(raw) == len(expected)
            and all(_exact_schema(item, expect) for item, expect in zip(raw, expected, strict=True))
        )
    if type(expected) is float:
        return type(raw) in (int, float) and math.isfinite(raw) and raw == expected
    return type(raw) is type(expected) and raw == expected


def _bool(value: object, expected: bool) -> bool:
    return type(value) is bool and value is expected


def _validate_answer(
    raw: object,
    question: str,
    *,
    names: dict[str, str],
    pages: dict[str, int],
) -> SearchAnswer:
    """Validate untrusted worker output without re-parsing its PDF bytes.

    This checks structural/provenance consistency, not independent correctness
    of OCR/native text inside the lower-trust parser. Only the actual source
    PDFs and issuer publications can settle a consequential claim.
    """
    if type(raw) is not dict or raw.keys() != {
        "question",
        "status",
        "hits",
        "searched_pages",
        "indexed_passages",
        "uncovered_pages",
        "truncated_pages",
        "matching_roles",
        "authority_verified",
        "comparison_verified",
        "warnings",
        "limitation",
    }:
        raise SearchWorkerError("PDF search worker returned an invalid answer schema.")
    if raw["question"] != question.strip():
        raise SearchWorkerError("PDF search worker changed the question.")
    if type(raw["status"]) is not str or raw["status"] not in ("matches", "no_evidence", "limited"):
        raise SearchWorkerError("PDF search worker returned an invalid search status.")
    if not _bool(raw["authority_verified"], False) or not _bool(raw["comparison_verified"], False):
        raise SearchWorkerError("PDF search worker made an unsupported authority claim.")
    if raw["limitation"] != LIMITATION:
        raise SearchWorkerError("PDF search worker changed the verification policy.")
    if type(raw["searched_pages"]) is not int or raw["searched_pages"] != sum(pages.values()):
        raise SearchWorkerError("PDF search worker returned an inconsistent page count.")
    count = raw["indexed_passages"]
    if type(count) is not int or not 0 <= count <= 2 * MAX_INDEX_PASSAGES:
        raise SearchWorkerError("PDF search worker returned an inconsistent passage count.")
    for key in ("uncovered_pages", "truncated_pages"):
        group = raw[key]
        if type(group) is not dict or group.keys() != names.keys():
            raise SearchWorkerError("PDF search worker returned invalid coverage data.")
        for role, sequence in group.items():
            if (
                type(sequence) is not list
                or len(sequence) > pages[role]
                or any(type(item) is not int for item in sequence)
                or sequence != sorted(set(sequence))
                or any(not 1 <= item <= pages[role] for item in sequence)
            ):
                raise SearchWorkerError("PDF search worker returned invalid coverage page numbers.")
    if type(raw["matching_roles"]) not in (list, tuple):
        raise SearchWorkerError("PDF search worker returned an invalid role set.")
    roles = raw["matching_roles"]
    if (
        len(roles) > 2
        or any(type(role) is not str for role in roles)
        or len(set(roles)) != len(roles)
        or any(role not in names for role in roles)
    ):
        raise SearchWorkerError("PDF search worker returned invalid matching roles.")
    if type(raw["warnings"]) is not list or len(raw["warnings"]) > 6:
        raise SearchWorkerError("PDF search worker returned an invalid warning count.")
    if any(type(message) is not str or len(message) > 240 for message in raw["warnings"]):
        raise SearchWorkerError("PDF search worker returned an invalid warning message.")
    # A finite documented warning vocabulary prevents an untrusted PDF parser
    # from echoing embedded personal data through a diagnostic field.
    allowed_messages = {
        "At least one source page has no embedded text. Native text search cannot inspect "
        "scanned or otherwise unreadable passages.",
        "The source text index skipped some PDF text due to bounded extraction limits. "
        "Absence of a matching excerpt is inconclusive.",
        "The total index limit was reached; some passages were not searched.",
        "Only one PDF provided a matching source excerpt. This does not prove "
        "the other PDF lacks this requirement or that a change occurred.",
        "The question contains no searchable source-specific terms.",
        "No matching passage was retrieved. This does not prove the statement "
        "is absent from either PDF.",
    }
    if any(message not in allowed_messages for message in raw["warnings"]):
        raise SearchWorkerError("PDF search worker returned an untrusted warning.")
    raw_hits = raw["hits"]
    if type(raw_hits) is not list or len(raw_hits) > MAX_HITS:
        raise SearchWorkerError("PDF search worker returned too many source excerpts.")
    hits = []
    seen = set()
    for hit in raw_hits:
        if type(hit) is not dict or hit.keys() != {
            "document_id",
            "filename",
            "page",
            "text",
            "score",
            "extraction_method",
            "passage_sequence",
            "query_matches",
        }:
            raise SearchWorkerError("PDF search worker returned an invalid citation.")
        role = hit["document_id"]
        if (
            type(role) is not str
            or type(hit["filename"]) is not str
            or role not in names
            or hit["filename"] != names[role]
        ):
            raise SearchWorkerError("PDF search worker returned a forged source role.")
        if type(hit["page"]) is not int or not 1 <= hit["page"] <= pages[role]:
            raise SearchWorkerError("PDF search worker cited an impossible PDF page.")
        if type(hit["text"]) is not str or not 0 < len(hit["text"]) <= MAX_PASSAGE_CHARS:
            raise SearchWorkerError("PDF search worker returned an invalid source quote.")
        if hit["extraction_method"] != "native_text_layer":
            raise SearchWorkerError("PDF search worker claimed unsupported OCR evidence.")
        if (
            type(hit["score"]) not in (float, int)
            or not math.isfinite(hit["score"])
            or hit["score"] < 0
        ):
            raise SearchWorkerError("PDF search worker returned an invalid match score.")
        seq = hit["passage_sequence"]
        if type(seq) is not int or not 0 <= seq < 2 * MAX_INDEX_PASSAGES:
            raise SearchWorkerError("PDF search worker returned an invalid passage index.")
        matches = hit["query_matches"]
        if (
            type(matches) is not list
            or len(matches) > 40
            or any(type(term) is not str or not term or len(term) > 60 for term in matches)
        ):
            raise SearchWorkerError("PDF search worker returned an invalid token match.")
        key = (role, seq)
        if key in seen:
            raise SearchWorkerError("PDF search worker duplicated a source citation.")
        seen.add(key)
        hits.append(
            SearchHit(
                document_id=role,
                filename=names[role],
                page=hit["page"],
                text=hit["text"],
                score=float(hit["score"]),
                extraction_method="native_text_layer",
                passage_sequence=seq,
                query_matches=tuple(matches),
            )
        )
    if not hits and raw["status"] == "matches":
        raise SearchWorkerError("PDF search worker reported matches without citations.")
    if hits and raw["status"] == "no_evidence":
        raise SearchWorkerError("PDF search worker contradicted its no-evidence status.")
    if sorted(set(hit.document_id for hit in hits)) != sorted(roles):
        raise SearchWorkerError("PDF search worker returned inconsistent matching roles.")
    answer = SearchAnswer(
        question=question.strip(),
        status=raw["status"],
        hits=tuple(hits),
        searched_pages=raw["searched_pages"],
        indexed_passages=count,
        uncovered_pages=raw["uncovered_pages"],
        truncated_pages=raw["truncated_pages"],
        matching_roles=tuple(roles),
        authority_verified=False,
        comparison_verified=False,
        warnings=tuple(raw["warnings"]),
        limitation=LIMITATION,
    )
    if not _exact_schema(raw, asdict(answer)):
        raise SearchWorkerError("PDF search worker output is not a canonical schema.")
    return answer


def run_isolated_document_search(
    original: bytes,
    revised: bytes,
    *,
    original_sha256: str,
    revised_sha256: str,
    original_filename: str,
    revised_filename: str,
    original_pages: int,
    revised_pages: int,
    questions: list[str],
) -> list[SearchAnswer]:
    """Parse and search the PDFs in a short-lived subprocess, fail closed."""
    for source in (original, revised):
        if type(source) is not bytes or not 0 < len(source) <= MAX_SOURCE_BYTES:
            raise DocumentSearchError("Each PDF must be nonempty and at most 10 MiB.")
    if type(questions) is not list or not 1 <= len(questions) <= MAX_QUERIES:
        raise DocumentSearchError("Provide between 1 and 20 search questions.")
    if any(type(q) is not str or not q.strip() or len(q) > MAX_QUERY_CHARS for q in questions):
        raise DocumentSearchError("Each question must contain 1 to 500 characters.")
    import hashlib

    names = {"original": original_filename, "revised": revised_filename}
    pages = {"original": original_pages, "revised": revised_pages}
    sources = {"original": (original, original_sha256), "revised": (revised, revised_sha256)}
    for role, (contents, digest) in sources.items():
        if type(digest) is not str or hashlib.sha256(contents).hexdigest() != digest:
            raise DocumentSearchError("Source PDF fingerprint differs from the report.")
        if type(names[role]) is not str or not 0 < len(names[role]) <= 200:
            raise DocumentSearchError("Source PDF display name is invalid.")
        if type(pages[role]) is not int or not 1 <= pages[role] <= MAX_DOCUMENT_PAGES:
            raise DocumentSearchError("Saved source page count is unsupported.")
    envelope = {
        "schema_version": 1,
        "original": {
            "base64": base64.b64encode(original).decode("ascii"),
            "sha256": original_sha256,
            "filename": original_filename,
            "page_count": original_pages,
        },
        "revised": {
            "base64": base64.b64encode(revised).decode("ascii"),
            "sha256": revised_sha256,
            "filename": revised_filename,
            "page_count": revised_pages,
        },
        "questions": questions,
    }
    payload = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            process = subprocess.Popen(
                [sys.executable, "-m", "noticebridge.document_search_worker"],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_worker_environment(),
                start_new_session=os.name == "posix",
            )
            job = _windows_job(process)
            try:
                try:
                    process.communicate(input=payload, timeout=SEARCH_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired as exc:
                    if job is None or not job.terminate():
                        _kill(process)
                    try:
                        process.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    raise SearchWorkerTimedOut("PDF text search exceeded its deadline.") from exc
                except BaseException:
                    if job is None or not job.terminate():
                        _kill(process)
                    try:
                        process.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    raise
                if process.returncode:
                    raise SearchWorkerError("PDF text search worker failed.")
                output.seek(0)
                raw = output.read(MAX_RESULT_BYTES + 1)
            finally:
                if job is not None:
                    job.close()
    except OSError as exc:
        raise SearchWorkerError("PDF search process could not start.") from exc
    if not raw or len(raw) > MAX_RESULT_BYTES:
        raise SearchWorkerError("PDF search response exceeds the safety limit.")
    result = _strict_json(raw)
    if result == {"error": "unavailable"}:
        raise SearchWorkerError("PDF text layer could not be searched.")
    if (
        result.keys() != {"schema_version", "source_hashes", "answers"}
        or type(result["schema_version"]) is not int
        or result["schema_version"] != 1
    ):
        raise SearchWorkerError("PDF search worker returned an invalid protocol.")
    if result["source_hashes"] != {
        "original": original_sha256,
        "revised": revised_sha256,
    }:
        raise SearchWorkerError("PDF search worker changed the source fingerprints.")
    if type(result["answers"]) is not list or len(result["answers"]) != len(questions):
        raise SearchWorkerError("PDF search worker returned an invalid result count.")
    return [
        _validate_answer(answer, question, names=names, pages=pages)
        for answer, question in zip(result["answers"], questions, strict=True)
    ]
