"""Offline reproducible inventory for private NoticeBridge evidence artifacts.

Usage:
    python -m noticebridge.evidence_manifest_cli create --output manifest.json \
      original_pdf=original.pdf revised_pdf=revised.pdf comparison_report=report.json
    python -m noticebridge.evidence_manifest_cli verify --manifest manifest.json \
      original_pdf=original.pdf revised_pdf=revised.pdf comparison_report=report.json

Paths are never printed. No file is uploaded, deleted or overwritten.
The manifest records byte fingerprints, not cryptographic signatures, human
identity, issuer authority or verified eligibility.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .evidence_manifest import (
    ARTIFACT_ROLES,
    EvidenceManifestError,
    create_manifest,
    validate_manifest,
    verify_manifest,
)
from .review_wire import ReviewWireError, private_read, private_write


class InventoryCliError(ValueError):
    """Safe operational error that does not reveal local paths or evidence."""


def _parse_entries(raw: list[str]) -> list[tuple[str, Path]]:
    if not raw or len(raw) > 2048:
        raise InventoryCliError("Supply 1–2048 explicit artifact-role paths")
    entries: list[tuple[str, Path]] = []
    for specification in raw:
        if "=" not in specification:
            raise InventoryCliError("Use artifact_role=local_file form for each input")
        role, path = specification.split("=", 1)
        if role not in ARTIFACT_ROLES or not path:
            raise InventoryCliError("Unknown evidence role or missing local file")
        entries.append((role, Path(path)))
    return entries


def create_file(entries: list[tuple[str, Path]], output: Path) -> dict:
    try:
        result = create_manifest(entries)
        private_write(output, result, limit=32 * 1024 * 1024)
    except (EvidenceManifestError, ReviewWireError, OSError) as exc:
        raise InventoryCliError(
            "Inventory creation failed; check private source files and output path"
        ) from exc
    return _summary("create", result)


def verify_file(entries: list[tuple[str, Path]], manifest: Path) -> dict:
    try:
        raw = private_read(manifest)
        result = verify_manifest(raw, entries)
    except (EvidenceManifestError, ReviewWireError, OSError) as exc:
        raise InventoryCliError(
            "Saved inventory is invalid or local source bytes no longer match"
        ) from exc
    return {
        "operation": "verify",
        "manifest_sha256": result["manifest_sha256"],
        "entry_count": result["entry_count"],
        "hashes_rechecked": True,
        "issuer_identity_verified": False,
        "release_approved": False,
    }


def check_file(manifest: Path) -> dict:
    """Check structural consistency only; *never* label this a fresh byte check."""
    try:
        result = validate_manifest(private_read(manifest))
    except (EvidenceManifestError, ReviewWireError, OSError) as exc:
        raise InventoryCliError(
            "Saved inventory is malformed or contradicts its source records"
        ) from exc
    response = _summary("check", result)
    response["hashes_rechecked"] = False
    return response


def _summary(action: str, result: dict) -> dict:
    return {
        "operation": action,
        "manifest_sha256": result["manifest_sha256"],
        "entry_count": result["entry_count"],
        "source_links_checked": result["relationships"]["source_links_checked"],
        "hashes_rechecked": action == "create",
        "issuer_identity_verified": False,
        "release_approved": False,
    }


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary-json", action="store_true")
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create", help="Create private inventory without overwriting")
    create.add_argument("--output", type=Path, required=True)
    create.add_argument("sources", nargs="+", help="artifact_role=path, explicitly ordered")
    verify = actions.add_parser("verify", help="Rehash source files against saved inventory")
    verify.add_argument("--manifest", type=Path, required=True)
    verify.add_argument("sources", nargs="+", help="Same order and roles used in create")
    check = actions.add_parser("check", help="Validate only saved manifest structure")
    check.add_argument("--manifest", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "check":
            result = check_file(args.manifest)
        else:
            entries = _parse_entries(args.sources)
            if args.action == "create":
                result = create_file(entries, args.output)
            else:
                result = verify_file(entries, args.manifest)
    except InventoryCliError as exc:
        print(f"Inventory operation failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json:
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    else:
        print(
            f"Inventory {result['operation']}: {result['entry_count']} byte-bound artifacts; "
            "issuer identity and release approval remain unverified"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
