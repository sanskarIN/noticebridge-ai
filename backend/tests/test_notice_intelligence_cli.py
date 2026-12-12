"""Local CLI coverage for evidence-first lifecycle and policy reports."""

import json
from pathlib import Path

import pytest

from noticebridge.compare_cli import CliError
from noticebridge.notice_intelligence_cli import compare_notice_intelligence, main


def _write_pdf(path: Path, payload: bytes) -> Path:
    path.write_bytes(payload)
    return path


def test_cli_writes_private_report_and_returns_quote_free_summary(tmp_path, pdf_bytes):
    original = _write_pdf(
        tmp_path / "old.pdf",
        pdf_bytes([["Application deadline: 20 December 2026", "Age relaxation for SC: 5 years"]]),
    )
    revised = _write_pdf(
        tmp_path / "new.pdf",
        pdf_bytes([["Application deadline: 18 December 2026", "Age relaxation for SC: 3 years"]]),
    )
    output = tmp_path / "intelligence.json"
    summary = compare_notice_intelligence(original, revised, output)

    assert output.is_file()
    assert summary["kind"] == "noticebridge-notice-intelligence"
    assert summary["authority_verified"] is False
    assert summary["legal_effect_determined"] is False
    assert summary["eligibility_determined"] is False
    assert summary["release_approved"] is False
    serialized = json.dumps(summary)
    assert "Application deadline" not in serialized
    assert "Age relaxation" not in serialized

    full = json.loads(output.read_text(encoding="utf-8"))
    assert full["lifecycle"]["changes"]
    assert full["policy"]["changes"]
    assert full["priorities"]


def test_cli_refuses_to_overwrite_existing_report(tmp_path, pdf_bytes):
    original = _write_pdf(tmp_path / "old.pdf", pdf_bytes([["Exam date: 5 January 2027"]]))
    revised = _write_pdf(tmp_path / "new.pdf", pdf_bytes([["Exam date: 7 January 2027"]]))
    output = tmp_path / "intelligence.json"
    output.write_text("preserve me", encoding="utf-8")

    with pytest.raises(CliError, match="already exists"):
        compare_notice_intelligence(original, revised, output)
    assert output.read_text(encoding="utf-8") == "preserve me"


def test_cli_requires_json_output_suffix(tmp_path, pdf_bytes):
    original = _write_pdf(tmp_path / "old.pdf", pdf_bytes([["Exam date: 5 January 2027"]]))
    revised = _write_pdf(tmp_path / "new.pdf", pdf_bytes([["Exam date: 7 January 2027"]]))
    with pytest.raises(CliError, match="must end in .json"):
        compare_notice_intelligence(original, revised, tmp_path / "report.txt")


def test_cli_rejects_missing_output_parent(tmp_path, pdf_bytes):
    original = _write_pdf(tmp_path / "old.pdf", pdf_bytes([["Exam date: 5 January 2027"]]))
    revised = _write_pdf(tmp_path / "new.pdf", pdf_bytes([["Exam date: 7 January 2027"]]))
    with pytest.raises(CliError, match="parent directory"):
        compare_notice_intelligence(original, revised, tmp_path / "missing" / "report.json")


def test_main_prints_quote_free_json_summary(tmp_path, pdf_bytes, capsys):
    original = _write_pdf(tmp_path / "old.pdf", pdf_bytes([["Interview date: 10 January 2027"]]))
    revised = _write_pdf(tmp_path / "new.pdf", pdf_bytes([["Interview date: 11 January 2027"]]))
    output = tmp_path / "intelligence.json"

    code = main([str(original), str(revised), "--output", str(output), "--summary-json"])
    assert code == 0
    captured = capsys.readouterr()
    value = json.loads(captured.out)
    assert value["summary"]["lifecycle_changes"] == 1
    assert value["authority_verified"] is False
    assert "Interview date" not in captured.out
    assert captured.err == ""


def test_main_sanitizes_invalid_pdf_failure(tmp_path, capsys):
    original = tmp_path / "old.pdf"
    revised = tmp_path / "new.pdf"
    original.write_bytes(b"not a pdf")
    revised.write_bytes(b"not a pdf")
    output = tmp_path / "intelligence.json"

    code = main([str(original), str(revised), "--output", str(output)])
    assert code == 1
    captured = capsys.readouterr()
    assert "Notice intelligence failed:" in captured.err
    assert "Traceback" not in captured.err
    assert not output.exists()


def test_report_keeps_source_fingerprints_but_console_has_no_quotes(tmp_path, pdf_bytes):
    original = _write_pdf(
        tmp_path / "old.pdf", pdf_bytes([["Result declaration: 16 January 2027"]])
    )
    revised = _write_pdf(tmp_path / "new.pdf", pdf_bytes([["Result declaration: 18 January 2027"]]))
    output = tmp_path / "intelligence.json"
    summary = compare_notice_intelligence(original, revised, output)
    full = json.loads(output.read_text(encoding="utf-8"))

    assert summary["source_fingerprints"] == full["source_fingerprints"]
    assert len(summary["source_fingerprints"]["original"]) == 64
    assert len(summary["source_fingerprints"]["revised"]) == 64
    assert "Result declaration" not in json.dumps(summary)
