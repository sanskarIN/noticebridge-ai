"""Disposable, quote-bearing PDF text-search worker entry point.

The parent streams only bounded source bytes through stdin. Source paragraphs
are returned as JSON through a private bounded temporary-file channel, never
printed on stderr or shell command arguments. An error response is deliberately
uninformative: malformed PDF text and filenames must not enter logs.
"""

from __future__ import annotations

import base64
import binascii
import json
import sys
from dataclasses import asdict

from .document_search import (
    MAX_QUERIES,
    MAX_QUERY_CHARS,
    MAX_SOURCE_BYTES,
    DocumentSearchError,
    search_pdf_pair,
)

MAX_REQUEST_BYTES = 2 * MAX_SOURCE_BYTES * 4 // 3 + 64 * 1024
MAX_RESULT_BYTES = 2 * 1024 * 1024


class InvalidWorkerRequest(ValueError):
    """Never copy its details into HTTP responses or stdout."""


def _unique_members(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise InvalidWorkerRequest("Ambiguous JSON member")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise InvalidWorkerRequest("Nonfinite number")


def _decode_input(raw: bytes) -> dict:
    if not raw or len(raw) > MAX_REQUEST_BYTES:
        raise InvalidWorkerRequest("Input size")
    try:
        payload = json.loads(
            raw,
            object_pairs_hook=_unique_members,
            parse_constant=_reject_constant,
        )
    except InvalidWorkerRequest:
        raise
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise InvalidWorkerRequest("Input syntax") from exc
    if (
        type(payload) is not dict
        or payload.keys()
        != {
            "schema_version",
            "original",
            "revised",
            "questions",
        }
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
    ):
        raise InvalidWorkerRequest("Input envelope")
    questions = payload["questions"]
    if type(questions) is not list or not 1 <= len(questions) <= MAX_QUERIES:
        raise InvalidWorkerRequest("Question count")
    if any(
        type(item) is not str or not item.strip() or len(item) > MAX_QUERY_CHARS
        for item in questions
    ):
        raise InvalidWorkerRequest("Question size")
    for role in ("original", "revised"):
        item = payload[role]
        if type(item) is not dict or item.keys() != {
            "base64",
            "sha256",
            "filename",
            "page_count",
        }:
            raise InvalidWorkerRequest("Source envelope")
        if (
            type(item["base64"]) is not str
            or len(item["base64"]) > 4 * MAX_SOURCE_BYTES // 3 + 8
            or type(item["sha256"]) is not str
            or type(item["filename"]) is not str
            or type(item["page_count"]) is not int
        ):
            raise InvalidWorkerRequest("Source fields")
    return payload


def _decode_source(payload: dict, role: str) -> bytes:
    try:
        data = base64.b64decode(payload[role]["base64"], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise InvalidWorkerRequest("Source encoding") from exc
    if not 0 < len(data) <= MAX_SOURCE_BYTES:
        raise InvalidWorkerRequest("Source length")
    return data


def _run(raw: bytes) -> dict:
    payload = _decode_input(raw)
    original = _decode_source(payload, "original")
    revised = _decode_source(payload, "revised")
    answers = search_pdf_pair(
        original,
        revised,
        original_sha256=payload["original"]["sha256"],
        revised_sha256=payload["revised"]["sha256"],
        original_filename=payload["original"]["filename"],
        revised_filename=payload["revised"]["filename"],
        original_pages=payload["original"]["page_count"],
        revised_pages=payload["revised"]["page_count"],
        questions=payload["questions"],
    )
    return {
        "schema_version": 1,
        "source_hashes": {
            "original": payload["original"]["sha256"],
            "revised": payload["revised"]["sha256"],
        },
        "answers": [asdict(item) for item in answers],
    }


def main() -> int:
    # Avoid exception messages or tracebacks revealing PDF content.
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        response = _run(raw)
    except (
        InvalidWorkerRequest,
        DocumentSearchError,
        RuntimeError,
        OSError,
        OverflowError,
        ValueError,
        TypeError,
        MemoryError,
    ):
        response = {"error": "unavailable"}
    try:
        content = json.dumps(
            response,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, MemoryError):
        content = b'{"error":"unavailable"}'
    if len(content) > MAX_RESULT_BYTES:
        content = b'{"error":"unavailable"}'
    sys.stdout.buffer.write(content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
