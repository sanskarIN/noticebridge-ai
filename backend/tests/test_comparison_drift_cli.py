"""Offline drift CLI: existing-file safety, canonical reports, privacy and exit codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_comparison_drift import baseline, finding, report

from noticebridge import comparison_drift_cli as cli
from noticebridge.comparison_drift import DriftError


@pytest.fixture
def cases(tmp_path, monkeypatch):
    before = tmp_path / "before.json"
    after = tmp_path / "after.json"
    output = tmp_path / "drift.json"
    before.write_text(json.dumps(baseline()), encoding="utf-8")
    after.write_text(json.dumps(report(finding("f2", status="possible_change"))), encoding="utf-8")

    def complete_report(path: Path, label: str):
        return json.loads(cli._safe_read(path, cli.MAX_REPORT, label))

    monkeypatch.setattr(cli, "_report_input", complete_report)
    return before, after, output


def test_private_no_overwrite_drift_report(cases):
    before, after, output = cases
    outcome = cli.compare_files(before, after, output)
    assert outcome["counts"]["changed_machine_conclusion"] == 1
    assert output.is_file()
    assert json.loads(output.read_text())["changes"][0]["human_review_required"] is True
    assert outcome["official_authority_verified"] is False


def test_second_run_does_not_modify_existing_evidence(cases):
    before, after, output = cases
    cli.compare_files(before, after, output)
    original = output.read_bytes()
    with pytest.raises(cli.DriftCliError, match="new private output"):
        cli.compare_files(before, after, output)
    assert output.read_bytes() == original


def test_existing_directory_is_not_overwritten(cases):
    before, after, output = cases
    output.mkdir()
    with pytest.raises(cli.DriftCliError):
        cli.compare_files(before, after, output)
    assert output.is_dir()


def test_existing_symlink_is_not_followed(cases):
    before, after, output = cases
    source = output.with_suffix(".source")
    source.write_text("Do not replace", encoding="utf-8")
    try:
        output.symlink_to(source)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(cli.DriftCliError):
        cli.compare_files(before, after, output)
    assert source.read_text() == "Do not replace"


def test_main_machine_summary_has_no_source_text(cases, capsys):
    before, after, output = cases
    assert cli.main([str(before), str(after), "--output", str(output), "--summary-json"]) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["kind"] == "noticebridge-private-comparison-drift"
    assert "Deadline 13 January" not in captured.out
    assert "original.pdf" not in captured.out
    assert not captured.err


def test_cli_require_no_drift_returns_two_after_saving(cases):
    before, after, output = cases
    assert cli.main([str(before), str(after), "--output", str(output), "--require-no-drift"]) == 2
    assert output.exists()


def test_main_unchanged_baseline_with_previous_review_success(cases, capsys):
    before, _, output = cases
    selection = output.with_name("selection.json")
    selection.write_text('["f1"]', encoding="utf-8")
    assert (
        cli.main(
            [
                str(before),
                str(before),
                "--output",
                str(output),
                "--baseline-reviews",
                str(selection),
                "--require-no-drift",
                "--summary-json",
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["candidate_review_tasks_pending"] == 0
    assert summary["review_marks_not_carried"] == 0


def test_malformed_review_selection_prevents_publishing(cases):
    before, after, output = cases
    selection = output.with_name("selection.json")
    selection.write_text("not-json", encoding="utf-8")
    with pytest.raises(cli.DriftCliError, match="malformed"):
        cli.compare_files(before, after, output, prior_review=selection)
    assert not output.exists()


@pytest.mark.parametrize(
    "payload",
    [
        '{"review":["f1"],"review":[]}',
        '{"other":["f1"]}',
        '{"review":"f1"}',
        '["f1",]',
        '{"review":[NaN]}',
        '{"review":[1e999]}',
        '{"review":["f1"],"untrusted":true}',
    ],
)
def test_unsupported_review_json_never_changes_files(cases, payload):
    before, after, output = cases
    selection = output.with_name("selection.json")
    selection.write_text(payload, encoding="utf-8")
    with pytest.raises((cli.DriftCliError, DriftError)):
        cli.compare_files(before, after, output, prior_review=selection)
    assert not output.exists()


def test_list_and_object_review_input_both_supported(cases):
    before, after, output = cases
    selection = output.with_name("selection.json")
    selection.write_text('["f1"]', encoding="utf-8")
    assert cli._review_input(selection) == ["f1"]
    selection.write_text('{"review":["f1"]}', encoding="utf-8")
    assert cli._review_input(selection) == ["f1"]


@pytest.mark.parametrize("extension", [".txt", ".zip", ".PDF", ".jsonl"])
def test_non_json_baseline_is_rejected(cases, extension):
    before, _, output = cases
    other = before.with_suffix(extension)
    other.write_bytes(before.read_bytes())
    with pytest.raises(cli.DriftCliError):
        cli._safe_read(other, 1024, "Earlier comparison")
    assert not output.exists()


def test_empty_input_is_rejected(cases):
    before, _, _ = cases
    before.write_bytes(b"")
    with pytest.raises(cli.DriftCliError, match="bounded regular"):
        cli._safe_read(before, 4096, "Earlier comparison")


def test_oversized_input_is_rejected_without_loading(cases):
    before, _, _ = cases
    with pytest.raises(cli.DriftCliError, match="bounded regular"):
        cli._safe_read(before, 5, "Earlier comparison")


def test_regular_symlink_input_is_rejected(cases):
    before, _, output = cases
    link = output.with_name("linked.json")
    try:
        link.symlink_to(before)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(cli.DriftCliError, match="regular"):
        cli._safe_read(link, cli.MAX_REPORT, "Earlier comparison")


def test_read_does_not_log_private_filename(cases):
    before, _, _ = cases
    try:
        cli._safe_read(
            before.with_name("super-secret-name.json"), cli.MAX_REPORT, "Earlier comparison"
        )
    except cli.DriftCliError as exc:
        assert "super-secret-name" not in str(exc)
    else:
        pytest.fail("Nonexistent file should not be accepted")


def test_excessive_review_id_count_rejected(cases):
    before, after, output = cases
    selection = output.with_name("selection.json")
    selection.write_text(json.dumps(["f1"] * 5100), encoding="utf-8")
    with pytest.raises((DriftError, cli.DriftCliError)):
        cli.compare_files(before, after, output, prior_review=selection)
    assert not output.exists()


def test_cli_catches_error_without_traceback_or_quote(cases, capsys):
    before, after, output = cases
    after.write_text("bad", encoding="utf-8")
    assert cli.main([str(before), str(after), "--output", str(output)]) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "Deadline 13 January" not in captured.err
    assert not output.exists()


def test_cli_human_readable_message_is_non_authoritative(cases, capsys):
    before, after, output = cases
    assert cli.main([str(before), str(after), "--output", str(output)]) == 0
    captured = capsys.readouterr()
    assert "does not establish an official issuer" in captured.out
    assert "Deadline" not in captured.out


def test_same_snapshot_different_output_is_deterministic(cases):
    before, _, output = cases
    cli.compare_files(before, before, output)
    output2 = output.with_name("again.json")
    cli.compare_files(before, before, output2)
    assert output.read_bytes() == output2.read_bytes()


def test_cli_rejects_noncanonical_report_with_or_without_installed_backend(tmp_path):
    # A synthetic dictionary is not a valid comparison report. In the complete
    # checkout the canonical report loader rejects it; in a feature-only tree
    # the missing backend fails closed instead of silently trusting JSON.
    path = tmp_path / "record.json"
    path.write_text(json.dumps(baseline()), encoding="utf-8")
    with pytest.raises(
        cli.DriftCliError,
        match="complete NoticeBridge|not an accepted engine report",
    ):
        cli._report_input(path, "Baseline report")
