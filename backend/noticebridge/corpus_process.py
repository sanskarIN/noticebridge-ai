"""Parent-side parser isolation for local corpus text signatures.

This API processes only source PDF bytes for a private corpus registry. It
never transmits PDF excerpts to stdout or network services. Process isolation
is NOT an operating-system sandbox for an internet-facing upload endpoint.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from typing import Any

from .corpus_similarity import MAX_SOURCE_BYTES, SignatureError, validate_signature
from .corpus_worker_entry import MAX_RESULT_BYTES
from .document_search_process import _kill, _windows_job, _worker_environment

MAX_SECONDS = 35


class CorpusWorkerError(RuntimeError):
    """Source-free report of a worker failure."""


class CorpusWorkerTimeout(CorpusWorkerError):
    """PDF fingerprint extraction exceeded its deadline."""


def _decode_worker(raw: bytes, *, sha256: str, page_count: int) -> dict:
    if not 0 < len(raw) <= MAX_RESULT_BYTES:
        raise CorpusWorkerError("Corpus worker response was empty or exceeded limits")

    def unique(pairs: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise CorpusWorkerError("Corpus worker response contained duplicate fields")
            result[key] = value
        return result

    def reject_number(_: str) -> None:
        raise CorpusWorkerError("Corpus worker response contained nonfinite numbers")

    try:
        result = json.loads(raw, object_pairs_hook=unique, parse_constant=reject_number)
    except CorpusWorkerError:
        raise
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise CorpusWorkerError("Corpus worker returned invalid JSON") from exc
    if result == {"error": "unavailable"}:
        raise CorpusWorkerError("Corpus PDF worker could not produce a native-text signature")
    if (
        type(result) is not dict
        or result.keys()
        != {
            "schema_version",
            "text_signature",
            "authority_verified",
        }
        or type(result["schema_version"]) is not int
        or result["schema_version"] != 1
    ):
        raise CorpusWorkerError("Corpus worker returned an unexpected response schema")
    if result["authority_verified"] is not False:
        raise CorpusWorkerError("Corpus worker made an unsupported authority claim")
    try:
        return validate_signature(result["text_signature"], sha256=sha256, page_count=page_count)
    except (SignatureError, ValueError) as exc:
        raise CorpusWorkerError("Corpus worker returned invalid source metadata") from exc


def isolated_signature(pdf_bytes: bytes, *, page_count: int) -> dict[str, Any]:
    """Compute source-bound minhash coordinates in a disposable subprocess."""
    if type(pdf_bytes) is not bytes or not 0 < len(pdf_bytes) <= MAX_SOURCE_BYTES:
        raise CorpusWorkerError("Source PDF is empty or exceeds 10 MiB")
    if type(page_count) is not int or not 1 <= page_count <= 80:
        raise CorpusWorkerError("Source PDF page count must be between 1 and 80")
    sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    payload = json.dumps(
        {
            "schema_version": 1,
            "base64": base64.b64encode(pdf_bytes).decode("ascii"),
            "sha256": sha256,
            "page_count": page_count,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            process = subprocess.Popen(
                [sys.executable, "-m", "noticebridge.corpus_worker_entry"],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_worker_environment(),
                start_new_session=os.name == "posix",
            )
            job = _windows_job(process)
            try:
                try:
                    process.communicate(input=payload, timeout=MAX_SECONDS)
                except subprocess.TimeoutExpired as exc:
                    if job is None or not job.terminate():
                        _kill(process)
                    try:
                        process.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    raise CorpusWorkerTimeout("Corpus PDF parsing exceeded its deadline") from exc
                except BaseException:
                    if job is None or not job.terminate():
                        _kill(process)
                    try:
                        process.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    raise
                if process.returncode != 0:
                    raise CorpusWorkerError("Corpus PDF worker exited unsuccessfully")
                output.seek(0)
                raw = output.read(MAX_RESULT_BYTES + 1)
            finally:
                if job is not None:
                    job.close()
    except OSError as exc:
        raise CorpusWorkerError("Corpus PDF worker could not start") from exc
    return _decode_worker(raw, sha256=sha256, page_count=page_count)
