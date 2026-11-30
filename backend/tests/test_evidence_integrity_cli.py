"""Private quotation-audit CLI integration and no-leak/no-overwrite contracts."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import types
from types import SimpleNamespace

import pymupdf
import pytest

from noticebridge import evidence_integrity_cli as cli


@pytest.fixture
def files(tmp_path, monkeypatch):
    document = pymupdf.open()
    page = document.new_page()
    text = "Sensitive fictional deadline 25 December 2026"
    page.insert_text((56, 75), text)
    bounds = page.get_text("blocks")[0][:4]
    data = document.tobytes()
    document.close()
    first = tmp_path / "original.pdf"
    second = tmp_path / "revised.pdf"
    first.write_bytes(data)
    second.write_bytes(data)
    source = SimpleNamespace(
        document_id="original",
        page=1,
        text=text,
        bbox=bounds,
        page_width=595,
        page_height=842,
        page_rotation=0,
        extraction_method="native",
    )
    documents = [
        SimpleNamespace(id=role, page_count=1, sha256=hashlib.sha256(data).hexdigest())
        for role in ("original", "revised")
    ]
    report_object = SimpleNamespace(
        documents=documents,
        findings=[SimpleNamespace(original=source, revised=None, supporting_evidence=[])],
    )
    comparison = tmp_path / "comparison.json"
    comparison.write_text('{"fictional":true}', encoding="utf-8")
    package = types.ModuleType("noticebridge.verify_report")
    package._load_report = lambda path: report_object
    package.verify_saved_report = lambda report, original, revised: None
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", package)
    return comparison, first, second, report_object, text


def test_cli_produces_private_source_audit_and_quote_free_console(files, tmp_path, capsys):
    comparison, first, second, _, text = files
    destination = tmp_path / "audit.json"
    assert (
        cli.main(
            [
                str(comparison),
                str(first),
                str(second),
                "--output",
                str(destination),
                "--summary-json",
            ]
        )
        == 0
    )
    stdout = capsys.readouterr()
    assert text not in stdout.out and text not in stdout.err
    summary = json.loads(stdout.out)
    assert summary["reference_count"] == 1
    assert summary["native_bbox_matches"] == 1
    assert summary["manual_review_count"] == 0
    assert summary["replay_checked"] is False
    assert summary["authority_verified"] is False
    output = json.loads(destination.read_text(encoding="utf-8"))
    assert output["kind"] == "noticebridge-private-source-audit-export"
    assert output["audit"]["native_bbox_matches"] == 1
    assert output["comparison_sha256"] == hashlib.sha256(comparison.read_bytes()).hexdigest()
    assert not output["authority_verified"]
    assert text not in destination.read_text(encoding="utf-8")


def test_cli_short_summary_is_quote_free_and_explains_limit(files, tmp_path, capsys):
    comparison, first, second, _, text = files
    destination = tmp_path / "summary.json"
    assert cli.main([str(comparison), str(first), str(second), "--output", str(destination)]) == 0
    message = capsys.readouterr().out
    assert "Private source audit saved" in message
    assert "official authority" in message
    assert text not in message


def test_saved_audit_is_never_overwritten(files, tmp_path):
    comparison, first, second, _, _ = files
    destination = tmp_path / "audit.json"
    cli.audit_saved_comparison(comparison, first, second, destination)
    previous = destination.read_bytes()
    with pytest.raises(cli.AuditCliError, match="new"):
        cli.audit_saved_comparison(comparison, first, second, destination)
    assert destination.read_bytes() == previous


def test_cli_rejects_unsafe_destination_before_loading_pdf(files, tmp_path, monkeypatch):
    comparison, first, second, _, _ = files
    path = tmp_path / "existing.json"
    path.write_text("keep existing bytes")
    monkeypatch.setattr(cli, "_read_pdf", lambda *_: pytest.fail("PDF must not be read"))
    with pytest.raises(cli.AuditCliError):
        cli.audit_saved_comparison(comparison, first, second, path)


def test_replay_is_explicit_and_recorded_in_private_export(files, tmp_path, monkeypatch):
    comparison, first, second, report, _ = files
    calls = []
    sys.modules["noticebridge.verify_report"].verify_saved_report = (
        lambda saved, original, revised: calls.append((saved, original, revised))
    )
    destination = tmp_path / "replayed.json"
    result = cli.audit_saved_comparison(comparison, first, second, destination, replay=True)
    assert result["replay_checked"] is True
    assert len(calls) == 1 and calls[0][0] is report
    assert json.loads(destination.read_text())["replay_checked"] is True


def test_failed_replay_does_not_publish_an_audit(files, tmp_path):
    comparison, first, second, _, _ = files
    sys.modules["noticebridge.verify_report"].verify_saved_report = lambda *_: (
        _ for _ in ()
    ).throw(ValueError("Unreproducible"))
    destination = tmp_path / "never.json"
    with pytest.raises(cli.AuditCliError, match="did not reproduce"):
        cli.audit_saved_comparison(comparison, first, second, destination, replay=True)
    assert not destination.exists()


def test_malformed_report_does_not_publish_audit(files, tmp_path):
    comparison, first, second, _, _ = files
    sys.modules["noticebridge.verify_report"]._load_report = lambda *_: (_ for _ in ()).throw(
        ValueError("private quoted text")
    )
    destination = tmp_path / "never.json"
    with pytest.raises(cli.AuditCliError, match="missing or invalid") as exc:
        cli.audit_saved_comparison(comparison, first, second, destination)
    assert "private quoted text" not in str(exc.value)
    assert not destination.exists()


@pytest.mark.parametrize("bad", [b"", b"not pdf", b"a" * (10 * 1024 * 1024 + 1)])
def test_invalid_or_oversized_pdf_does_not_start_quote_worker(files, tmp_path, bad, monkeypatch):
    comparison, first, second, _, _ = files
    second.write_bytes(bad)
    monkeypatch.setattr(
        cli,
        "run_quote_integrity_audit",
        lambda *_args, **_opts: pytest.fail("Invalid PDF must not reach worker"),
    )
    with pytest.raises(cli.AuditCliError):
        cli.audit_saved_comparison(comparison, first, second, tmp_path / "never.json")


def test_mismatched_pdf_hash_is_rejected_without_quote_leak(files, tmp_path, capsys):
    comparison, first, second, _, text = files
    other = pymupdf.open()
    other.new_page().insert_text((40, 40), "Other private PDF")
    second.write_bytes(other.tobytes())
    other.close()
    destination = tmp_path / "never.json"
    assert cli.main([str(comparison), str(first), str(second), "--output", str(destination)]) == 1
    captured = capsys.readouterr()
    assert text not in captured.err and "Other private PDF" not in captured.err
    assert "Isolated source quote audit" in captured.err
    assert not destination.exists()


def test_require_no_manual_returns_two_but_preserves_audit_output(files, tmp_path):
    comparison, first, second, report, _ = files
    modified = copy.copy(report.findings[0].original)
    modified.extraction_method = "ocr"
    report.findings[0].original = modified
    destination = tmp_path / "ocr.json"
    assert (
        cli.main(
            [
                str(comparison),
                str(first),
                str(second),
                "--output",
                str(destination),
                "--require-no-manual",
            ]
        )
        == 2
    )
    assert destination.is_file()
    output = json.loads(destination.read_text())
    assert output["audit"]["status_counts"]["ocr_requires_manual_review"] == 1
    assert output["review_required"] is True


@pytest.mark.parametrize("bad", [0, -1, 1501, 1.5, "2", True])
def test_quote_limits_are_validated_strictly(files, tmp_path, bad):
    comparison, first, second, _, _ = files
    with pytest.raises(cli.AuditCliError, match="limit"):
        cli.audit_saved_comparison(comparison, first, second, tmp_path / "never.json", limit=bad)


def test_output_path_must_be_json(files, tmp_path):
    comparison, first, second, _, _ = files
    with pytest.raises(cli.AuditCliError):
        cli.audit_saved_comparison(comparison, first, second, tmp_path / "audit.txt")


def test_cli_worker_error_prints_only_sanitized_error(files, tmp_path, monkeypatch, capsys):
    comparison, first, second, _, text = files
    from noticebridge.evidence_integrity_process import QuoteWorkerError

    monkeypatch.setattr(
        cli,
        "run_quote_integrity_audit",
        lambda *_args, **_opts: (_ for _ in ()).throw(QuoteWorkerError(text)),
    )
    assert (
        cli.main([str(comparison), str(first), str(second), "--output", str(tmp_path / "no.json")])
        == 1
    )
    message = capsys.readouterr().err
    assert text not in message
    assert "could not validate" in message
