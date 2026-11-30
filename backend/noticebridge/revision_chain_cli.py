"""Private offline audit of human-mapped notice revisions.

Commands:
  index       Validate ordered comparison reports and save a chain index.
  blank-map   Create an empty, explicitly human-edited scope map.
  audit       Validate an explicit scope map and export non-authoritative trends.
  check       Rebuild an index from reports and compare its exact digest.

Only counts and SHA-256 fingerprints are printed; all output JSON uses atomic
private no-clobber writing. Report consistency does NOT prove PDF authenticity.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .review_wire import ReviewWireError, private_read, private_write, safe_json_path
from .revision_chain import (
    RevisionChainError,
    analyze_revision_chain,
    blank_scope_map,
    prepare_chain,
)

MAX_CHAIN_REPORT_BYTES = 64 * 1024 * 1024


class ChainCliError(ValueError):
    """A quote-free error safe for terminal output."""


def _load_reports(paths: list[Path]) -> list[Any]:
    if not paths or len(paths) > 80:
        raise ChainCliError("Supply 1–80 ordered private comparison JSON reports")
    if len({str(path.resolve(strict=False)) for path in paths}) != len(paths):
        raise ChainCliError("Cannot repeat the same comparison report path")
    try:
        from .verify_report import _load_report

        return [_load_report(path) for path in paths]
    except (ImportError, OSError, ValueError, RecursionError) as exc:
        raise ChainCliError("Unable to load one or more canonical comparison reports") from exc


def _load_index(path: Path) -> dict[str, Any]:
    try:
        index = private_read(path)
    except (ReviewWireError, OSError) as exc:
        raise ChainCliError("Cannot open the private revision chain index") from exc
    if (
        type(index) is not dict
        or index.get("kind") != ("noticebridge-private-revision-chain-index")
        or type(index.get("chain_sha256")) is not str
    ):
        raise ChainCliError("The revision chain index format is invalid")
    return index


def _safe_write(path: Path, payload: dict[str, Any]) -> None:
    try:
        safe_json_path(path)
        private_write(path, payload, limit=32 * 1024 * 1024)
    except (OSError, ReviewWireError) as exc:
        raise ChainCliError("Unable to save a new private JSON output without overwriting") from exc


def _summary(operation: str, result: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "operation": operation,
        "chain_sha256": result["chain_sha256"],
        "stage_count": result.get("stage_count", 0),
        "authority_verified": False,
        "release_approved": False,
    }
    if operation == "audit":
        summary.update(
            {
                "mapped_scopes": result["scope_count"],
                "mapped_source_fields": result["mapped_source_fields"],
                "unmapped_source_fields": result["unmapped_source_fields"],
                "patterns": result["pattern_counts"],
                "requires_human_review": True,
            }
        )
    return summary


def index_files(reports: list[Path], output: Path) -> dict[str, Any]:
    """Generate the deterministic chain index (not an issuer certification)."""
    loaded = _load_reports(reports)
    try:
        index = prepare_chain(loaded)
    except RevisionChainError as exc:
        raise ChainCliError("The comparison sources do not form a valid byte-linked chain") from exc
    _safe_write(output, index)
    return _summary("index", index)


def blank_map_file(index_path: Path, output: Path) -> dict[str, Any]:
    index = _load_index(index_path)
    try:
        mapping = blank_scope_map(index)
    except RevisionChainError as exc:
        raise ChainCliError("The source chain index cannot form a blank mapping") from exc
    _safe_write(output, mapping)
    return {
        "operation": "blank-map",
        "chain_sha256": mapping["chain_sha256"],
        "mapped_scopes": 0,
        "manual_mapping_required": True,
        "authority_verified": False,
        "release_approved": False,
    }


def audit_files(reports: list[Path], mapping_path: Path, output: Path) -> dict[str, Any]:
    loaded = _load_reports(reports)
    try:
        mapping = private_read(mapping_path)
        result = analyze_revision_chain(loaded, mapping)
    except (ReviewWireError, OSError, RevisionChainError) as exc:
        raise ChainCliError("The scope map is unsafe or does not match source reports") from exc
    _safe_write(output, result)
    return _summary("audit", result)


def check_files(reports: list[Path], index_path: Path) -> dict[str, Any]:
    loaded = _load_reports(reports)
    original = _load_index(index_path)
    try:
        rebuilt = prepare_chain(loaded)
    except RevisionChainError as exc:
        raise ChainCliError("Source comparisons do not form a valid chain") from exc
    # Do not trust the digest alone: compare full canonical data and flags.
    if rebuilt != original:
        raise ChainCliError("Saved chain index does not match the supplied source reports")
    return _summary("check", rebuilt)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    index = actions.add_parser("index", help="Build byte-contiguous chain index")
    index.add_argument("reports", nargs="+", type=Path)
    index.add_argument("--output", required=True, type=Path)
    blank = actions.add_parser("blank-map", help="Create human-only scope-map template")
    blank.add_argument("--index", required=True, type=Path)
    blank.add_argument("--output", required=True, type=Path)
    audit = actions.add_parser("audit", help="Audit explicit mapped source fields")
    audit.add_argument("reports", nargs="+", type=Path)
    audit.add_argument("--map", required=True, type=Path)
    audit.add_argument("--output", required=True, type=Path)
    check = actions.add_parser("check", help="Rebuild and check the exact saved index")
    check.add_argument("reports", nargs="+", type=Path)
    check.add_argument("--index", required=True, type=Path)
    parser.add_argument("--summary-json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "index":
            result = index_files(args.reports, args.output)
        elif args.action == "blank-map":
            result = blank_map_file(args.index, args.output)
        elif args.action == "audit":
            result = audit_files(args.reports, args.map, args.output)
        else:
            result = check_files(args.reports, args.index)
    except ChainCliError as exc:
        print(f"Revision-chain operation failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json:
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    else:
        print(
            f"{result['operation']}: verified {result.get('stage_count', 0)} "
            "PDF-comparison stages; no issuer or release authority verified"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
