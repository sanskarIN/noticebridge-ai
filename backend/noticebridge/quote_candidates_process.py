"""Source hash and schema verification around the disposable locator process.

No PDF text, public tokens, or external endpoints cross the worker boundary.
The result must pass parent-side semantic validation before it can be displayed.
A subprocess is not an OS sandbox; keep this workflow on a local machine.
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

from .document_search_process import _kill, _windows_job, _worker_environment
from .evidence_integrity import (
    MAX_PDF_BYTES,
    EvidenceIntegrityError,
    QuoteReference,
    collect_references,
)
from .quote_candidates import (
    MAX_CANDIDATES_PER_REFERENCE,
    MAX_DISTANCE_PAGES,
    MAX_REFERENCES,
    QuoteLocationError,
    validate_proposals,
)
from .quote_candidates_worker import MAX_WORKER_OUTPUT
from .review_wire import ReviewWireError, strict_json

WORKER_SECONDS = 75


class LocationWorkerError(RuntimeError):
    """Safe error; never disclose PDF passages or private source paths."""


class LocationWorkerTimedOut(LocationWorkerError):
    """Isolated native quotation recovery exceeded the processing deadline."""


def _sources(report: Any, originals: dict[str, bytes]) -> dict[str, dict[str, Any]]:
    docs = getattr(report, "documents", None)
    if (
        type(docs) is not list
        or len(docs) != 2
        or [doc.id for doc in docs] != ["original", "revised"]
    ):
        raise LocationWorkerError("Comparison must contain exactly two source roles")
    result = {}
    for doc in docs:
        role = doc.id
        contents = originals.get(role)
        if type(contents) is not bytes or not 0 < len(contents) <= MAX_PDF_BYTES:
            raise LocationWorkerError("Source PDF exceeds the bounded input size")
        if hashlib.sha256(contents).hexdigest() != doc.sha256:
            raise LocationWorkerError("PDF source bytes do not match comparison fingerprints")
        if type(doc.page_count) is not int or not 1 <= doc.page_count <= 80:
            raise LocationWorkerError("Source page count is invalid")
        result[role] = {
            "role": role,
            "sha256": doc.sha256,
            "page_count": doc.page_count,
            "base64": base64.b64encode(contents).decode("ascii"),
        }
    return result


def _one_worker(
    source: dict[str, Any], refs: list[QuoteReference], *, nearby: int, maximum: int
) -> dict:
    payload = json.dumps(
        {
            "schema_version": 1,
            "source": source,
            "references": [item.to_wire() for item in refs],
            "nearby_pages": nearby,
            "maximum_candidates": maximum,
        },
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            child = subprocess.Popen(
                [sys.executable, "-m", "noticebridge.quote_candidates_worker"],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_worker_environment(),
                start_new_session=os.name == "posix",
            )
            job = _windows_job(child)
            try:
                try:
                    child.communicate(input=payload, timeout=WORKER_SECONDS)
                except subprocess.TimeoutExpired as exc:
                    if job is None or not job.terminate():
                        _kill(child)
                    try:
                        child.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    raise LocationWorkerTimedOut("Native PDF citation lookup timed out") from exc
                except BaseException:
                    if job is None or not job.terminate():
                        _kill(child)
                    try:
                        child.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    raise
                if child.returncode != 0:
                    raise LocationWorkerError("Citation locator child did not exit successfully")
                output.seek(0)
                raw = output.read(MAX_WORKER_OUTPUT + 1)
            finally:
                if job is not None:
                    job.close()
    except OSError as exc:
        raise LocationWorkerError("Isolated citation locator could not start") from exc
    if len(raw) > MAX_WORKER_OUTPUT:
        raise LocationWorkerError("Citation locator output exceeded result budget")
    try:
        output = strict_json(raw, limit=MAX_WORKER_OUTPUT)
        if output == {"error": "unavailable"} or type(output) is not dict:
            raise QuoteLocationError("Isolated citation worker returned no review")
        return validate_proposals(
            output,
            source_sha256=source["sha256"],
            source_role=source["role"],
            expected_references=refs,
            nearby_pages=nearby,
            maximum_candidates=maximum,
            expected_page_count=source["page_count"],
        )
    except (QuoteLocationError, ReviewWireError, TypeError, ValueError) as exc:
        raise LocationWorkerError("Citation locator returned an invalid source review") from exc


def run_location_review(
    report: Any,
    *,
    original: bytes,
    revised: bytes,
    nearby: int = 0,
    maximum: int = MAX_CANDIDATES_PER_REFERENCE,
    limit: int = MAX_REFERENCES,
) -> dict:
    """Extract digest-only repair proposals without changing the source report."""
    if type(nearby) is not int or not 0 <= nearby <= MAX_DISTANCE_PAGES:
        raise LocationWorkerError("Nearby-page review limit is invalid")
    if type(maximum) is not int or not 1 <= maximum <= MAX_CANDIDATES_PER_REFERENCE:
        raise LocationWorkerError("Per-quote candidate limit is invalid")
    if type(limit) is not int or not 1 <= limit <= MAX_REFERENCES:
        raise LocationWorkerError("Total quote review limit is invalid")
    files = _sources(report, {"original": original, "revised": revised})
    try:
        refs, skipped = collect_references(report, limit=limit)
    except EvidenceIntegrityError as exc:
        raise LocationWorkerError(
            "Comparison contains invalid source quotation references"
        ) from exc
    combined = []
    per_role = {}
    for role in ("original", "revised"):
        by_role = [item for item in refs if item.role == role]
        checked = _one_worker(files[role], by_role, nearby=nearby, maximum=maximum)
        per_role[role] = checked
        combined.extend(checked["proposals"])
    by_id = {row["reference_id"]: row for row in combined}
    if len(by_id) != len(refs):
        raise LocationWorkerError("Citation proposal IDs were repeated or omitted")
    ordered = [by_id[item.reference_id] for item in refs]
    counts = {
        "native_candidate_locations": 0,
        "no_native_candidate": 0,
        "manual_ocr_location_review": 0,
    }
    for proposal in ordered:
        counts[proposal["status"]] += 1
    return {
        "kind": "noticebridge-private-evidence-location-review",
        "schema_version": 1,
        "source_fingerprints": {role: files[role]["sha256"] for role in ("original", "revised")},
        "reference_count": len(refs),
        "skipped_by_budget": skipped,
        "proposal_status_counts": counts,
        "candidate_count": sum(len(row["potential_locations"]) for row in ordered),
        "truncated_source_pages": sum(item["truncated_page_count"] for item in per_role.values()),
        "source_roles": per_role,
        "proposals": ordered,
        "issuer_authenticated": False,
        "source_evidence_replaced": False,
        "release_approved": False,
        "limitations": [
            "A lexical match in PDF text cannot establish that the same requirement was found.",
            "PDF text reading order and displayed layout can disagree.",
            "OCR passages and missing text still require source-page visual inspection.",
            "Suggested locations are never applied to the original comparison report.",
        ],
    }
