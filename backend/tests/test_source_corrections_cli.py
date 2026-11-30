"""Offline no-clobber PDF anomaly ledger operations, no private text in terminal."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge.review_wire import canonical_bytes
from noticebridge.source_corrections import replay_ledger
from noticebridge.source_corrections_cli import main

SOURCE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


@pytest.fixture
def pair(tmp_path):
    packet = json.loads(SOURCE.read_text(encoding="utf8"))
    path = tmp_path / "packet.json"
    path.write_bytes(canonical_bytes(packet) + b"\n")
    return path, packet


def cli(args, capsys, expect=0):
    code = main(args)
    streams = capsys.readouterr()
    assert code == expect
    assert "review_instruction" not in streams.out + streams.err
    assert "Source PDFs were manually inspected" not in streams.out + streams.err
    return streams


def test_new_ledger_is_created_by_cli(pair, tmp_path, capsys):
    path, _ = pair
    dest = tmp_path / "initial.json"
    output = cli(["init", "--packet", str(path), "--output", str(dest)], capsys)
    assert "Source anomalies: 0" in output.out
    assert dest.exists()
    assert json.loads(dest.read_text())["events"] == []
    assert "source" not in output.err


def test_cli_records_exact_source_and_returns_private_counts(pair, tmp_path, capsys):
    path, packet = pair
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    cli(["init", "--packet", str(path), "--output", str(first)], capsys)
    output = cli(
        [
            "flag",
            "--packet",
            str(path),
            "--ledger",
            str(first),
            "--case-id",
            packet["cases"][0]["case_id"],
            "--reference-index",
            "0",
            "--issue-kind",
            "ocr_transcription_uncertain",
            "--note",
            "Sensitive reviewer note",
            "--output",
            str(second),
        ],
        capsys,
    )
    assert "Source anomalies: 1" in output.out
    assert "Sensitive reviewer note" not in output.out
    assert "Sensitive reviewer note" in second.read_text()
    assert first != second
    assert len(replay_ledger(json.loads(second.read_text()), packet)) == 1


def test_cli_verify_replays_exact_packet(pair, tmp_path, capsys):
    path, _ = pair
    dest = tmp_path / "first.json"
    cli(["init", "--packet", str(path), "--output", str(dest)], capsys)
    output = cli(["verify", "--packet", str(path), "--ledger", str(dest), "--summary-json"], capsys)
    summary = json.loads(output.out)
    assert summary["anomaly_count"] == 0
    assert summary["release_approved"] is False
    assert summary["machine_findings_modified"] is False
    assert "notes" not in output.out


def test_cli_summary_is_machine_readable_and_has_no_source_quotes(pair, tmp_path, capsys):
    path, _ = pair
    dest = tmp_path / "first.json"
    cli(["init", "--packet", str(path), "--output", str(dest)], capsys)
    summary = cli(
        ["summary", "--packet", str(path), "--ledger", str(dest), "--summary-json"], capsys
    )
    result = json.loads(summary.out)
    assert result["issuer_authority_verified"] is False
    assert "quote_sha256" not in summary.out
    assert result["open_anomalies"] == 0


def test_duplicate_output_path_is_never_overwritten(pair, tmp_path, capsys):
    path, _ = pair
    output = tmp_path / "target.json"
    output.write_text("DO NOT MODIFY")
    streams = cli(["init", "--packet", str(path), "--output", str(output)], capsys, expect=1)
    assert "DO NOT MODIFY" == output.read_text()
    assert "Traceback" not in streams.err


def test_existing_symlink_output_is_rejected(pair, tmp_path, capsys):
    path, _ = pair
    target = tmp_path / "private.json"
    target.write_text("PRIVATE")
    output = tmp_path / "link.json"
    try:
        output.symlink_to(target)
    except (NotImplementedError, OSError):
        pytest.skip("No local symlink support")
    cli(["init", "--packet", str(path), "--output", str(output)], capsys, expect=1)
    assert target.read_text() == "PRIVATE"


def test_invalid_input_symlink_fails_before_source_json_parse(pair, tmp_path, capsys):
    path, _ = pair
    alias = tmp_path / "alias.json"
    try:
        alias.symlink_to(path)
    except (NotImplementedError, OSError):
        pytest.skip("No local symlink support")
    result = cli(
        ["init", "--packet", str(alias), "--output", str(tmp_path / "out.json")], capsys, expect=1
    )
    assert "Traceback" not in result.err
    assert not (tmp_path / "out.json").exists()


def test_flag_requires_exact_packet_case_id(pair, tmp_path, capsys):
    path, _ = pair
    first = tmp_path / "initial.json"
    cli(["init", "--packet", str(path), "--output", str(first)], capsys)
    result = cli(
        [
            "flag",
            "--packet",
            str(path),
            "--ledger",
            str(first),
            "--case-id",
            "case-" + "0" * 24,
            "--reference-index",
            "0",
            "--issue-kind",
            "wrong_bounding_box",
            "--note",
            "Recheck",
            "--output",
            str(tmp_path / "new.json"),
        ],
        capsys,
        expect=1,
    )
    assert result.out == ""


def test_flag_requires_no_new_secret_or_source_export(pair, tmp_path, capsys):
    path, packet = pair
    base = tmp_path / "initial.json"
    cli(["init", "--packet", str(path), "--output", str(base)], capsys)
    output = tmp_path / "next.json"
    cli(
        [
            "flag",
            "--packet",
            str(path),
            "--ledger",
            str(base),
            "--case-id",
            packet["cases"][0]["case_id"],
            "--reference-index",
            "0",
            "--issue-kind",
            "other_source_issue",
            "--note",
            "Manual source issue",
            "--output",
            str(output),
        ],
        capsys,
    )
    raw = output.read_text()
    assert "machine_status" not in raw
    assert "reviewer_pseudonym" not in raw
    assert "source_references" not in raw


def test_cli_refuses_forged_authority(pair, tmp_path, capsys):
    path, _ = pair
    initial = tmp_path / "initial.json"
    cli(["init", "--packet", str(path), "--output", str(initial)], capsys)
    data = json.loads(initial.read_text())
    data["source_authority_verified"] = True
    initial.write_bytes(canonical_bytes(data) + b"\n")
    result = cli(["verify", "--packet", str(path), "--ledger", str(initial)], capsys, expect=1)
    assert result.out == ""
    assert "Traceback" not in result.err


def test_cli_private_input_reports_invalid_json_safely(pair, tmp_path, capsys):
    path, _ = pair
    malformed = tmp_path / "broken.json"
    malformed.write_text("{not json")
    cli(["verify", "--packet", str(path), "--ledger", str(malformed)], capsys, expect=1)


def test_cli_does_not_change_original_packet(pair, tmp_path, capsys):
    path, _ = pair
    before = path.read_bytes()
    cli(["init", "--packet", str(path), "--output", str(tmp_path / "first.json")], capsys)
    assert path.read_bytes() == before


def test_cli_subprocess_private_summary_does_not_include_excerpts(pair, tmp_path):
    path, _ = pair
    output = tmp_path / "ledger.json"
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.source_corrections_cli",
            "init",
            "--packet",
            str(path),
            "--output",
            str(output),
        ],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert process.returncode == 0, process.stderr
    assert "Source anomalies: 0" in process.stdout
    assert "source_references" not in process.stdout
    assert "Traceback" not in process.stderr
    assert output.exists()
