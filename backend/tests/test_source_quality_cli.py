"""Live executable CLI contract for immutable, quote-free source quality assessments."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge import source_quality_cli
from noticebridge.review_wire import canonical_bytes
from noticebridge.source_corrections import append_correction, empty_ledger

BASE = Path(__file__).resolve().parents[2]


@pytest.fixture
def inputs(tmp_path):
    packet = json.loads((BASE / "devtools/review/synthetic-packet.json").read_text())
    ledger = empty_ledger(packet)
    ledger = append_correction(
        ledger,
        packet,
        action="flag",
        case_id=packet["cases"][0]["case_id"],
        reference_index=0,
        issue_kind="ocr_transcription_uncertain",
        note="This note must stay private, exact PDF needs inspection",
    )
    paths = {}
    for key, value in (("packet", packet), ("ledger", ledger)):
        path = tmp_path / f"{key}.json"
        path.write_bytes(canonical_bytes(value) + b"\n")
        paths[key] = path
    return paths, packet, ledger


def cmd(inputs, *argv):
    paths, _, _ = inputs
    return [*argv, "--packet", str(paths["packet"]), "--ledger", str(paths["ledger"])]


def test_create_quality_assessment_and_replay(inputs, tmp_path):
    target = tmp_path / "quality.json"
    assert source_quality_cli.main(cmd(inputs, "assess", "--output", str(target))) == 0
    output = json.loads(target.read_text())
    assert output["kind"] == "noticebridge-private-source-quality-assessment"
    assert output["anomaly_count"] == 1
    assert output["open_anomaly_count"] == 1
    assert output["priority_counts"]["blocked"] == 1
    assert source_quality_cli.main(cmd(inputs, "verify", "--assessment", str(target))) == 0


def test_summary_cannot_leak_private_notes(inputs, capsys):
    assert source_quality_cli.main(cmd(inputs, "summary", "--summary-json")) == 0
    text = capsys.readouterr().out
    result = json.loads(text)
    assert result["open_anomaly_count"] == 1
    assert result["release_approved"] is False
    assert "This note must stay private" not in text
    assert "source_references" not in text
    assert "case_id" not in text


def test_human_readable_output_contains_only_counts(inputs, tmp_path, capsys):
    target = tmp_path / "quality.json"
    assert source_quality_cli.main(cmd(inputs, "assess", "--output", str(target))) == 0
    printed = capsys.readouterr().out
    assert "Source quality: 5 cases" in printed
    assert "open anomalies" in printed
    assert "issuer" not in printed.lower() or "not authenticated" in printed
    assert "This note must stay private" not in printed


def test_duplicate_output_is_never_replaced(inputs, tmp_path, capsys):
    target = tmp_path / "existing.json"
    target.write_text("DO NOT OVERWRITE")
    assert source_quality_cli.main(cmd(inputs, "assess", "--output", str(target))) == 1
    assert target.read_text() == "DO NOT OVERWRITE"
    assert "private" in capsys.readouterr().err.lower()


def test_tampered_quality_fails_exact_replay(inputs, tmp_path, capsys):
    target = tmp_path / "quality.json"
    source_quality_cli.main(cmd(inputs, "assess", "--output", str(target)))
    record = json.loads(target.read_text())
    record["priority_counts"]["blocked"] = 0
    target.write_bytes(canonical_bytes(record) + b"\n")
    assert source_quality_cli.main(cmd(inputs, "verify", "--assessment", str(target))) == 1
    assert "inconsistent" in capsys.readouterr().err


def test_ledger_change_is_detected_by_prior_assessment(inputs, tmp_path):
    target = tmp_path / "quality.json"
    source_quality_cli.main(cmd(inputs, "assess", "--output", str(target)))
    paths, packet, ledger = inputs
    updated = append_correction(
        ledger,
        packet,
        action="note",
        correction_id=ledger["events"][0]["correction_id"],
        note="An additional human inspection note",
    )
    paths["ledger"].write_bytes(canonical_bytes(updated))
    assert source_quality_cli.main(cmd(inputs, "verify", "--assessment", str(target))) == 1


def test_malformed_packet_has_safe_error(inputs, capsys):
    paths, _, _ = inputs
    paths["packet"].write_bytes(b'{"cases":[]}')
    assert source_quality_cli.main(cmd(inputs, "summary")) == 1
    printed = capsys.readouterr().err
    assert "private" not in printed or "source" in printed
    assert "This note must stay private" not in printed


def test_missing_source_packet_has_safe_error(inputs, capsys):
    paths, _, _ = inputs
    paths["packet"].unlink()
    assert source_quality_cli.main(cmd(inputs, "summary")) == 1
    assert "could not be safely imported" in capsys.readouterr().err


def test_wrong_traceability_rejected(inputs, tmp_path):
    trace = tmp_path / "wrong.json"
    trace.write_text('{"kind":"noticebridge-private-human-machine-traceability"}')
    assert source_quality_cli.main(cmd(inputs, "summary", "--traceability", str(trace))) == 1


def test_valid_traceability_joins_source_cases(inputs):
    trace = BASE / "devtools/traceability/partial.json"
    assert source_quality_cli.main(cmd(inputs, "summary", "--traceability", str(trace))) == 0


def test_symbolic_link_inputs_refused(inputs, tmp_path, capsys):
    paths, _, _ = inputs
    linked = tmp_path / "linked.json"
    try:
        linked.symlink_to(paths["packet"])
    except (OSError, NotImplementedError):
        pytest.skip("File-system symlink creation unavailable")
    paths["packet"] = linked
    assert source_quality_cli.main(cmd(inputs, "summary")) == 1
    assert "could not be safely imported" in capsys.readouterr().err


def test_source_quality_cli_runs_as_python_module(inputs, tmp_path):
    target = tmp_path / "module.json"
    env = dict(os.environ, PYTHONPATH=str(BASE / "backend"))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.source_quality_cli",
            *cmd(inputs, "assess", "--output", str(target), "--summary-json"),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["open_anomaly_count"] == 1
    assert "This note must stay private" not in result.stdout + result.stderr
    assert target.exists()


@pytest.mark.parametrize("subcommand", ["assess", "verify", "summary"])
def test_required_args_are_checked_by_argparse(subcommand, capsys):
    with pytest.raises(SystemExit) as exc:
        source_quality_cli.main([subcommand])
    assert exc.value.code == 2
    assert "--packet" in capsys.readouterr().err


def test_traceability_mutation_fails_previous_assessment(inputs, tmp_path):
    trace = json.loads((BASE / "devtools/traceability/partial.json").read_text())
    trace_path = tmp_path / "trace.json"
    trace_path.write_bytes(canonical_bytes(trace))
    target = tmp_path / "assessed.json"
    assert (
        source_quality_cli.main(
            cmd(inputs, "assess", "--output", str(target), "--traceability", str(trace_path))
        )
        == 0
    )
    trace["cases"][0]["review_priority_signals"] = []
    trace_path.write_bytes(canonical_bytes(trace))
    assert (
        source_quality_cli.main(
            cmd(inputs, "verify", "--assessment", str(target), "--traceability", str(trace_path))
        )
        == 1
    )


def test_invalid_relative_parent_is_not_created(inputs, tmp_path):
    target = tmp_path / "absent" / "quality.json"
    assert source_quality_cli.main(cmd(inputs, "assess", "--output", str(target))) == 1
    assert not target.parent.exists()
