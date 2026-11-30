"""Full private assurance CLI contract, including worker and export boundaries."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_evidence_assurance import comparison

from noticebridge import evidence_assurance_cli as cli
from noticebridge.evidence_assurance import AssuranceError
from noticebridge.evidence_integrity_cli import AuditCliError


@pytest.fixture
def paths(tmp_path):
    report, old, new = comparison()
    original = tmp_path / "original.pdf"
    revised = tmp_path / "revised.pdf"
    original.write_bytes(old)
    revised.write_bytes(new)
    return report, original, revised, tmp_path / "assurance.json"


@pytest.fixture
def canonical(monkeypatch, paths):
    report, _, _, _ = paths
    monkeypatch.setattr(cli, "_read_comparison", lambda path: report)
    return report


def test_real_pdf_worker_and_cli_file_round_trip(paths, canonical):
    report, original, revised, output = paths
    summary = cli.create_assurance_file(Path("record.json"), original, revised, output)
    assert summary["total_source_pages"] == 2
    assert summary["independent_quote_checks"] == 2
    assert summary["native_bbox_matches"] == 2
    assert summary["manual_quote_reviews"] == 0
    assert (
        summary["source_fingerprints"]["original"]
        == hashlib.sha256(original.read_bytes()).hexdigest()
    )
    assert (
        summary["source_fingerprints"]["revised"]
        == hashlib.sha256(revised.read_bytes()).hexdigest()
    )
    assert summary["no_source_quotes_exported"] is True
    assert summary["issuer_identity_verified"] is False
    assert summary["release_approved"] is False
    payload = json.loads(output.read_text())
    assert payload["kind"] == "noticebridge-independent-evidence-assurance"
    assert len(payload["page_queue"]) == 2
    assert payload["independent_quote_audit"]["native_bbox_matches"] == 2
    assert "Fictional registration" not in output.read_text()
    assert "20 December 2026" not in output.read_text()
    assert "25 December 2026" not in output.read_text()


def test_repeat_invocation_does_not_replace_private_file(paths, canonical):
    _, original, revised, output = paths
    cli.create_assurance_file(Path("report.json"), original, revised, output)
    saved = output.read_bytes()
    with pytest.raises(cli.AssuranceCliError, match="new private JSON"):
        cli.create_assurance_file(Path("report.json"), original, revised, output)
    assert output.read_bytes() == saved


def test_mismatched_pdf_bytes_fail_closed_without_writing(paths, canonical):
    _, original, revised, output = paths
    with pytest.raises(cli.AssuranceCliError, match="generated"):
        cli.create_assurance_file(Path("report.json"), revised, original, output)
    assert not output.exists()


def test_wrong_file_extension_is_never_parsed(paths, canonical):
    _, original, revised, output = paths
    renamed = original.with_suffix(".txt")
    renamed.write_bytes(original.read_bytes())
    with pytest.raises(cli.AssuranceCliError, match="validate"):
        cli.create_assurance_file(Path("report.json"), renamed, revised, output)
    assert not output.exists()


def test_failed_source_read_is_sanitized(paths, canonical):
    _, original, revised, output = paths
    original.unlink()
    with pytest.raises(cli.AssuranceCliError, match="validate") as error:
        cli.create_assurance_file(Path("report.json"), original, revised, output)
    assert str(original) not in str(error.value)
    assert not output.exists()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"replay": 1},
        {"replay": None},
        {"max_queue": 0},
        {"max_queue": -1},
        {"max_queue": 161},
        {"max_queue": True},
        {"max_queue": 1.5},
        {"max_quotes": 0},
        {"max_quotes": -1},
        {"max_quotes": 1501},
        {"max_quotes": True},
        {"max_quotes": 3.0},
    ],
)
def test_invalid_budgets_do_not_read_any_report(paths, monkeypatch, kwargs):
    _, original, revised, output = paths

    def unreadable(path):
        pytest.fail("Invalid options must fail before opening the report")

    monkeypatch.setattr(cli, "_read_comparison", unreadable)
    with pytest.raises(cli.AssuranceCliError):
        cli.create_assurance_file(Path("private.json"), original, revised, output, **kwargs)
    assert not output.exists()


@pytest.mark.parametrize(
    "invalid_path",
    [
        "assurance.txt",
        "nested/assurance.json",
        "existing.json",
    ],
)
def test_invalid_destination_fails_before_loading_report(
    tmp_path, paths, monkeypatch, invalid_path
):
    _, original, revised, _ = paths
    target = tmp_path / invalid_path
    if invalid_path == "existing.json":
        target.write_text("protected", encoding="utf-8")

    def do_not_read(path):
        pytest.fail("Output must be preflighted before any PDF reading")

    monkeypatch.setattr(cli, "_read_comparison", do_not_read)
    with pytest.raises(cli.AssuranceCliError):
        cli.create_assurance_file(Path("private.json"), original, revised, target)
    assert not target.exists() or target.read_text() == "protected"


def test_optional_replay_runs_before_source_audit(paths, canonical, monkeypatch):
    _, original, revised, output = paths
    calls = []
    old_replay = cli._replay_if_requested

    def traced(report, *, original, revised, replay):
        calls.append((replay, len(original), len(revised)))
        return old_replay(report, original=original, revised=revised, replay=False)

    monkeypatch.setattr(cli, "_replay_if_requested", traced)
    summary = cli.create_assurance_file(
        Path("report.json"),
        original,
        revised,
        output,
        replay=True,
    )
    assert calls == [(True, original.stat().st_size, revised.stat().st_size)]
    assert summary["deterministic_comparison_replayed"] is True


def test_failed_replay_does_not_invoke_native_worker(paths, canonical, monkeypatch):
    _, original, revised, output = paths

    def refuse(*args, **kwargs):
        raise AuditCliError("Untrusted detail from a source document")

    def never_audit(*args, **kwargs):
        pytest.fail("A failed replay must block native auditing and file export")

    monkeypatch.setattr(cli, "_replay_if_requested", refuse)
    monkeypatch.setattr(cli, "export_assurance", never_audit)
    with pytest.raises(cli.AssuranceCliError, match="Cannot validate") as error:
        cli.create_assurance_file(Path("report.json"), original, revised, output, replay=True)
    assert "Untrusted" not in str(error.value)
    assert not output.exists()


def test_no_report_logging_in_machine_json(paths, canonical, capsys):
    _, original, revised, output = paths
    assert (
        cli.main(
            ["record.json", str(original), str(revised), "--output", str(output), "--summary-json"]
        )
        == 0
    )
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["operation"] == "independent-evidence-assurance"
    assert "source_fingerprints" in data
    assert data["release_approved"] is False
    assert captured.err == ""
    assert "Fictional registration" not in captured.out
    assert str(original) not in captured.out
    assert str(revised) not in captured.out


def test_human_facing_output_omits_source_passages(paths, canonical, capsys):
    _, original, revised, output = paths
    assert cli.main(["report.json", str(original), str(revised), "--output", str(output)]) == 0
    output_text = capsys.readouterr().out
    assert "Private assurance saved" in output_text
    assert "source authority" in output_text.lower()
    assert "Fictional registration" not in output_text
    assert str(original) not in output_text


def test_require_no_manual_zero_review_succeeds(paths, canonical):
    _, original, revised, output = paths
    assert (
        cli.main(
            [
                "report.json",
                str(original),
                str(revised),
                "--output",
                str(output),
                "--require-no-manual",
            ]
        )
        == 0
    )


def test_require_no_manual_reports_review_with_status_two(paths, canonical, capsys):
    report, original, revised, output = paths
    report.findings[0].original.text = "Fictional source statement not present"
    assert (
        cli.main(
            [
                "report.json",
                str(original),
                str(revised),
                "--output",
                str(output),
                "--require-no-manual",
            ]
        )
        == 2
    )
    assert output.exists()
    assert "Fictional source statement" not in capsys.readouterr().out


def test_limit_one_explicitly_records_uninspected_quotes(paths, canonical):
    _, original, revised, output = paths
    result = cli.create_assurance_file(Path("report.json"), original, revised, output, max_quotes=1)
    assert result["independent_quote_checks"] == 1
    payload = json.loads(output.read_text())
    assert payload["independent_quote_audit"]["uninspected_by_budget"] == 1
    assert payload["release_approved"] is False


def test_skipped_quote_makes_require_no_manual_fail_even_when_checked_quote_passes(
    paths,
    canonical,
    capsys,
):
    _, original, revised, output = paths
    assert (
        cli.main(
            [
                "report.json",
                str(original),
                str(revised),
                "--output",
                str(output),
                "--max-quotes",
                "1",
                "--require-no-manual",
                "--summary-json",
            ]
        )
        == 2
    )
    result = json.loads(capsys.readouterr().out)
    assert result["native_bbox_matches"] == 1
    assert result["manual_quote_reviews"] == 0
    assert result["uninspected_by_budget"] == 1
    assert result["issuer_identity_verified"] is False


def test_invalid_report_is_rejected_with_no_path_or_source_quote(paths, monkeypatch):
    _, original, revised, output = paths
    secret = "This is confidential PDF text, do not print"

    def malformed(path):
        raise AuditCliError(secret)

    monkeypatch.setattr(cli, "_read_comparison", malformed)
    with pytest.raises(cli.AssuranceCliError) as error:
        cli.create_assurance_file(Path("report.json"), original, revised, output)
    assert secret not in str(error.value)
    assert not output.exists()


def test_worker_failure_does_not_expose_low_trust_exception(paths, canonical, monkeypatch):
    _, original, revised, output = paths
    secret = "Untrusted PDF quotation must stay private"

    def boom(*args, **kwargs):
        raise AssuranceError(secret)

    monkeypatch.setattr(cli, "export_assurance", boom)
    with pytest.raises(cli.AssuranceCliError) as error:
        cli.create_assurance_file(Path("report.json"), original, revised, output)
    assert secret not in str(error.value)
    assert not output.exists()


def test_subprocess_bad_argument_does_not_print_pdf_name_or_quote(tmp_path):
    # Argument validation happens before importing either optional PDF source.
    original = tmp_path / "restricted.pdf"
    original.write_bytes(b"%PDF-confidential")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.evidence_assurance_cli",
            "private-review.json",
            str(original),
            str(original),
            "--output",
            str(tmp_path / "result.json"),
            "--max-quotes",
            "0",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 1
    assert "restricted.pdf" not in result.stdout + result.stderr
    assert "confidential" not in result.stdout + result.stderr
    assert not (tmp_path / "result.json").exists()


def test_cli_missing_report_exits_one_without_dumping_local_paths(paths, capsys):
    _, original, revised, output = paths
    assert cli.main(["missing.json", str(original), str(revised), "--output", str(output)]) == 1
    captured = capsys.readouterr()
    assert "failed" in captured.err.lower()
    assert str(original) not in captured.err
    assert "Traceback" not in captured.err
    assert not output.exists()
