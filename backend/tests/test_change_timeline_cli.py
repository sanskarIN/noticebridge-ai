"""Offline timeline export never prints source PDF quotations or overwrites data."""

from __future__ import annotations

import hashlib
import json
import sys
import types

import pytest
from test_change_timeline import finding, report

from noticebridge import change_timeline_cli as cli


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    saved = report(finding())
    comparison = tmp_path / "comparison.json"
    comparison.write_text('{"private":"input"}', encoding="utf-8")
    first = tmp_path / "original.pdf"
    second = tmp_path / "revised.pdf"
    first.write_bytes(b"%PDF-old")
    second.write_bytes(b"%PDF-revised")
    verifier = types.ModuleType("noticebridge.verify_report")
    verifier._load_report = lambda path: saved
    verifier._read_bounded = lambda path, max_bytes, label: path.read_bytes()
    verifier.verify_saved_report = lambda report, original, revised: None
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", verifier)
    extractor = types.ModuleType("noticebridge.extract")
    extractor.MAX_UPLOAD_BYTES = 10 * 1024 * 1024
    monkeypatch.setitem(sys.modules, "noticebridge.extract", extractor)
    return comparison, first, second, saved


def test_private_timeline_end_to_end(inputs, tmp_path, capsys):
    comparison, _, _, _ = inputs
    output = tmp_path / "timeline.json"
    assert cli.main([str(comparison), "--output", str(output), "--summary-json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["selected_events"] == 1
    assert result["total_source_events"] == 1
    assert result["authority_verified"] is False
    actual = json.loads(output.read_text())
    assert actual["comparison_sha256"] == hashlib.sha256(comparison.read_bytes()).hexdigest()
    assert actual["events"][0]["calendar_day_delta"] == 5
    assert actual["events"][0]["human_review_required"] is True
    assert not actual["is_official_calendar"]


def test_no_overwrite_even_if_the_output_is_valid_json(inputs, tmp_path):
    comparison, _, _, _ = inputs
    output = tmp_path / "timeline.json"
    cli.export_timeline(comparison, output)
    original = output.read_bytes()
    with pytest.raises(cli.TimelineCliError, match="unused"):
        cli.export_timeline(comparison, output)
    assert output.read_bytes() == original


def test_full_cli_replay_can_be_explicitly_requested(inputs, tmp_path, monkeypatch):
    comparison, first, second, saved = inputs
    calls = []
    monkeypatch.setattr(
        sys.modules["noticebridge.verify_report"],
        "verify_saved_report",
        lambda r, a, b: calls.append((r, a, b)),
    )
    output = tmp_path / "replayed.json"
    summary = cli.export_timeline(comparison, output, original_path=first, revised_path=second)
    assert summary["replay_checked"]
    assert len(calls) == 1 and calls[0][0] is saved
    assert json.loads(output.read_text())["replay_checked"] is True


def test_failed_replay_does_not_write_file(inputs, tmp_path, monkeypatch):
    comparison, first, second, _ = inputs
    monkeypatch.setattr(
        sys.modules["noticebridge.verify_report"],
        "verify_saved_report",
        lambda *_: (_ for _ in ()).throw(ValueError("private error")),
    )
    destination = tmp_path / "do-not-create.json"
    with pytest.raises(cli.TimelineCliError, match="reproduce") as error:
        cli.export_timeline(comparison, destination, original_path=first, revised_path=second)
    assert not destination.exists()
    assert "private error" not in str(error.value)


def test_both_sources_are_required_for_replay(inputs, tmp_path):
    comparison, first, _, _ = inputs
    with pytest.raises(cli.TimelineCliError, match="both"):
        cli.export_timeline(comparison, tmp_path / "missing.json", original_path=first)


def test_date_window_filters_revised_not_original_date(inputs, tmp_path):
    comparison, _, _, _ = inputs
    output = tmp_path / "filtered.json"
    result = cli.export_timeline(comparison, output, first="2026-12-20", last="2026-12-20")
    assert result["total_source_events"] == 1
    assert result["selected_events"] == 0
    export = json.loads(output.read_text())
    assert export["filter"]["kind"] == "revised_date"
    assert export["summary"]["total_events"] == 1


def test_date_window_includes_selected_revised_date(inputs, tmp_path):
    comparison, _, _, _ = inputs
    destination = tmp_path / "filtered.json"
    result = cli.export_timeline(comparison, destination, first="2026-12-25", last="2026-12-25")
    assert result["selected_events"] == 1


def test_bad_date_window_is_sanitized_before_export(inputs, tmp_path, capsys):
    comparison, _, _, _ = inputs
    dest = tmp_path / "never.json"
    assert (
        cli.main(
            [
                str(comparison),
                "--output",
                str(dest),
                "--first-date",
                "unknown",
                "--last-date",
                "2026-12-31",
            ]
        )
        == 1
    )
    assert not dest.exists()
    assert "cannot produce" in capsys.readouterr().err


def test_finding_with_private_pdf_quote_does_not_leak_to_console(inputs, tmp_path, capsys):
    comparison, _, _, saved = inputs
    phrase = "Private person ABC from an unreadable notice"
    saved.findings[0].original.text = phrase
    assert cli.main([str(comparison), "--output", str(tmp_path / "local.json")]) == 0
    captured = capsys.readouterr()
    assert phrase not in captured.out and phrase not in captured.err
    assert phrase not in (tmp_path / "local.json").read_text()


def test_invalid_comparison_is_sanitized(inputs, tmp_path, monkeypatch):
    comparison, _, _, _ = inputs
    monkeypatch.setattr(
        sys.modules["noticebridge.verify_report"],
        "_load_report",
        lambda path: (_ for _ in ()).throw(ValueError("Private evidence quote")),
    )
    destination = tmp_path / "never.json"
    with pytest.raises(cli.TimelineCliError) as error:
        cli.export_timeline(comparison, destination)
    assert "Private evidence quote" not in str(error.value)
    assert not destination.exists()


@pytest.mark.parametrize("limit", [0, -1, 24001, True, "2", 1.5])
def test_invalid_review_budget_must_fail_closed(inputs, tmp_path, limit):
    comparison, _, _, _ = inputs
    with pytest.raises(cli.TimelineCliError):
        cli.export_timeline(comparison, tmp_path / "never.json", max_events=limit)
