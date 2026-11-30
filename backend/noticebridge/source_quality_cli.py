"""Local source-quality triage over frozen blinded PDFs and human anomaly logs.

Usage examples:

  python -m noticebridge.source_quality_cli assess \
    --packet packet.json --ledger anomalies.json --output quality.json

  python -m noticebridge.source_quality_cli assess \
    --packet packet.json --ledger anomalies.json \
    --traceability coordinator-private-traceability.json --output quality.json

  python -m noticebridge.source_quality_cli verify \
    --packet packet.json --ledger anomalies.json --assessment quality.json

All files stay local. Output creation is atomic and refuses existing paths.
The terminal prints counts only, never source quotations or human notes.
Even zero open anomalies does not establish full source review, issuer
identity, current notice validity, independent reviewer identity or release.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .review_wire import ReviewWireError, private_read, private_write
from .source_quality import (
    QUALITY_KIND, SourceQualityError, build_quality_assessment, quality_summary,
    verify_quality_assessment,
)


class SourceQualityCliError(ValueError):
    """Safe operator error without private review material."""


def _read(path: Path, *, label: str, limit: int = 32 * 1024 * 1024) -> dict:
    try:
        data = private_read(path, limit=limit)
    except (ReviewWireError, ValueError, OSError) as exc:
        raise SourceQualityCliError(f'{label} could not be safely imported') from exc
    if type(data) is not dict:
        raise SourceQualityCliError(f'{label} must be a private JSON object')
    return data


def _output(path: Path, payload: dict) -> str:
    try:
        return private_write(path, payload, limit=32 * 1024 * 1024)
    except (ReviewWireError, ValueError, OSError) as exc:
        raise SourceQualityCliError('Assessment could not be saved privately') from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    base = argparse.ArgumentParser(add_help=False)
    base.add_argument('--packet', type=Path, required=True,
                      help='Blinded, source-bound PDF review packet JSON')
    base.add_argument('--ledger', type=Path, required=True,
                      help='Append-only private source anomaly ledger JSON')
    base.add_argument('--traceability', type=Path,
                      help='Optional coordinator-private review traceability JSON')
    base.add_argument('--summary-json', action='store_true',
                      help='Print a quote-free machine-readable summary')
    assess = commands.add_parser('assess', parents=[base],
                                 help='Create one new immutable quality assessment')
    assess.add_argument('--output', type=Path, required=True,
                        help='New JSON path; never overwrites existing evidence')
    verify = commands.add_parser('verify', parents=[base],
                                 help='Replay every quality row from the frozen inputs')
    verify.add_argument('--assessment', type=Path, required=True)
    summary = commands.add_parser('summary', parents=[base],
                                  help='Print a fresh quote-free source triage summary')
    return parser


def _run(args: argparse.Namespace) -> dict:
    packet = _read(args.packet, label='Blinded source packet')
    ledger = _read(args.ledger, label='Source correction ledger')
    trace = (_read(args.traceability, label='Coordinator traceability')
             if args.traceability is not None else None)
    try:
        if args.command == 'verify':
            recorded = _read(args.assessment, label='Source quality assessment')
            quality = verify_quality_assessment(
                recorded, packet, ledger, traceability=trace,
            )
        else:
            quality = build_quality_assessment(packet, ledger, traceability=trace)
    except (SourceQualityError, ReviewWireError, ValueError, KeyError, TypeError) as exc:
        raise SourceQualityCliError('The local source quality evidence is inconsistent') from exc
    if args.command == 'assess':
        _output(args.output, quality)
    return quality_summary(quality)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        summary = _run(args)
    except SourceQualityCliError as exc:
        print(f'Source quality check failed: {exc}', file=sys.stderr)
        return 1
    if args.summary_json or args.command == 'summary':
        print(json.dumps(summary, sort_keys=True, separators=(',', ':')))
    else:
        counts = summary['priority_counts']
        print(
            f"Source quality: {summary['case_count']} cases | "
            f"{summary['open_anomaly_count']} open anomalies | "
            f"{counts.get('blocked', 0)} source-blocked cases"
        )
        print('The PDF issuers, reviewer identities and release are not authenticated.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
