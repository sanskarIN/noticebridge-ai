"""Offline source-corpus tracking, issuer/event-family split auditing, and private exports.

This utility NEVER downloads source URLs or uploads PDF bytes. Use only source
files you are permitted to inspect, and retain a private record of permissions.

Example:
    python -m noticebridge.corpus_cli init --output corpus-v1.json
    python -m noticebridge.corpus_cli add --registry corpus-v1.json \\
        --output corpus-v2.json --source notice.pdf --pages 1 \\
        --issuer nta --event-family examination-2026 --role revised \\
        --cohort development --source-url https://example.gov/notice.pdf \\
        --retrieved 2026-11-30

All corpus snapshots are immutable: a command cannot overwrite its inputs.
Printed command output excludes source text, PDF quotations and unbounded names.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .corpus_process import CorpusWorkerError
from .corpus_registry import audit_registry, corpus_digest
from .corpus_similarity import near_duplicate_pairs
from .corpus_store import (
    CorpusStoreError,
    add_local_source,
    append_batch,
    freeze_and_write,
    initialize_registry,
    read_registry,
    verify_source,
    write_registry,
)
from .review_wire import ReviewWireError, private_read


def initialize(output: Path) -> dict:
    signature = initialize_registry(output)
    return {"action": "init", "registry_sha256": signature, "sources": 0}


def add(args: argparse.Namespace) -> dict:
    before = read_registry(args.registry)
    updated, record = add_local_source(
        before,
        path=args.source,
        page_count=args.pages,
        issuer_id=args.issuer,
        event_family=args.event_family,
        notice_role=args.role,
        cohort=args.cohort,
        source_url=args.source_url,
        retrieved_on=args.retrieved,
        published_on=args.published,
        rights=args.rights,
        permission_note=args.permission_note,
        index_text=not args.no_text_index,
    )
    signature = write_registry(args.output, updated)
    return {
        "action": "add",
        "registry_sha256": signature,
        "source_id": record.source_id,
        "sources": len(updated.sources),
        "cohort": record.cohort,
        "source_authenticity_verified": False,
    }


def batch(args: argparse.Namespace) -> dict:
    registry = read_registry(args.registry)
    raw = private_read(args.manifest)
    if type(raw) is not dict or raw.keys() != {"kind", "schema_version", "sources"}:
        raise CorpusStoreError("Invalid source batch manifest")
    if (
        raw["kind"] != "noticebridge-local-corpus-batch"
        or type(raw["schema_version"]) is not int
        or raw["schema_version"] != 1
    ):
        raise CorpusStoreError("Unsupported source batch manifest")
    updated, sources = append_batch(registry, raw["sources"], base_directory=args.manifest.parent)
    signature = write_registry(args.output, updated)
    return {
        "action": "batch",
        "registry_sha256": signature,
        "sources_added": len(sources),
        "sources": len(updated.sources),
        "source_authenticity_verified": False,
    }


def freeze(args: argparse.Namespace) -> dict:
    registry = read_registry(args.registry)
    signature = freeze_and_write(registry, args.output)
    return {
        "action": "freeze",
        "registry_sha256": signature,
        "sources": len(registry.sources),
        "immutable": True,
        "release_approved": False,
    }


def audit(args: argparse.Namespace) -> dict:
    registry = read_registry(args.registry)
    result = audit_registry(registry).summary()
    result["action"] = "audit"
    result["registry_sha256"] = corpus_digest(registry)
    result["frozen"] = registry.state == "frozen"
    result["release_approved"] = False
    return result


def duplicates(args: argparse.Namespace) -> dict:
    registry = read_registry(args.registry)
    pairs = near_duplicate_pairs(registry.sources)
    return {
        "action": "near-duplicates",
        "pairs": [vars(pair) for pair in pairs],
        "candidate_pairs": len(pairs),
        "source_authenticity_verified": False,
        "semantics_verified": False,
    }


def verify(args: argparse.Namespace) -> dict:
    registry = read_registry(args.registry)
    matching = [source for source in registry.sources if source.source_id == args.source_id]
    if len(matching) != 1:
        raise CorpusStoreError("Source identifier is not present in the registry")
    outcome = verify_source(args.source, matching[0], reindex=args.reindex)
    outcome["action"] = "verify"
    return outcome


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    command = actions.add_parser("init", help="Create an empty private registry")
    command.add_argument("--output", type=Path, required=True)
    command = actions.add_parser("add", help="Register one exact local PDF source")
    command.add_argument("--registry", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    command.add_argument("--source", type=Path, required=True)
    command.add_argument("--pages", type=int, required=True)
    command.add_argument("--issuer", required=True)
    command.add_argument("--event-family", required=True)
    command.add_argument("--role", choices=("original", "revised", "standalone"), required=True)
    command.add_argument(
        "--cohort", choices=("development", "holdout", "fictional_demo"), required=True
    )
    command.add_argument("--source-url")
    command.add_argument("--retrieved", required=True)
    command.add_argument("--published")
    command.add_argument(
        "--rights", choices=("permission_safe", "link_only", "unknown"), default="unknown"
    )
    command.add_argument("--permission-note", default="")
    command.add_argument("--no-text-index", action="store_true")
    command = actions.add_parser(
        "batch", help="Append all local sources in a private batch manifest"
    )
    command.add_argument("--registry", type=Path, required=True)
    command.add_argument("--manifest", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    command = actions.add_parser("freeze", help="Write immutable held-out cohort snapshot")
    command.add_argument("--registry", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    for action in ("audit", "near-duplicates"):
        command = actions.add_parser(action, help="Inspect frozen corpus without PDF text")
        command.add_argument("--registry", type=Path, required=True)
    command = actions.add_parser("verify", help="Compare a local source PDF with registered hash")
    command.add_argument("--registry", type=Path, required=True)
    command.add_argument("--source", type=Path, required=True)
    command.add_argument("--source-id", required=True)
    command.add_argument("--reindex", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "init":
            result = initialize(args.output)
        elif args.action == "add":
            result = add(args)
        elif args.action == "batch":
            result = batch(args)
        elif args.action == "freeze":
            result = freeze(args)
        elif args.action == "audit":
            result = audit(args)
        elif args.action == "near-duplicates":
            result = duplicates(args)
        else:
            result = verify(args)
    except (CorpusStoreError, CorpusWorkerError, ReviewWireError) as exc:
        print(f"Corpus operation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
