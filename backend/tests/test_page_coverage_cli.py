"""Page atlas CLI regression tests: quote-free, no overwrite, exact source roles."""

from __future__ import annotations

import json
import sys
import types

import pytest
from test_page_coverage import document, evidence, finding, report

from noticebridge import page_coverage_cli as cli


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    source = report(
        old=document("original", empty=[2], unchecked=[3]),
        new=document("revised", ocr=[1]),
        findings=[finding(b=evidence("revised", 1, method="ocr"))],
    )
    path = tmp_path / "private-comparison.json"
    path.write_text('{"source":"Private fictional deadline quote"}', encoding="utf-8")
    verify = types.ModuleType("noticebridge.verify_report")
    verify._load_report = lambda requested: source
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", verify)
    return path, source


def test_cli_exports_a_private_page_atlas(inputs, tmp_path):
    source, report = inputs
    output = tmp_path / "atlas.json"
    result = cli.export_page_atlas(source, output)
    assert result["total_pages"] == 6
    assert result["page_states"]["no_extractable_text"] == 1
    assert result["page_states"]["ocr_text"] == 1
    assert result["page_states"]["native_text_with_unchecked_images"] == 1
    assert result["issuer_identity_verified"] is False
    assert result["source_text_completeness_proven"] is False
    assert result["release_approved"] is False
    payload = json.loads(output.read_text())
    assert payload["summary"]["pages"] == 6
    assert payload["queue"][0]["document_role"] == "original"
    assert "Private fictional deadline quote" not in output.read_text()


def test_cli_machine_summary_contains_counts_not_quotes(inputs, tmp_path, capsys):
    source, report = inputs
    args = [str(source), "--output", str(tmp_path / "atlas.json"), "--summary-json"]
    assert cli.main(args) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["total_pages"] == 6
    assert answer["page_states"]["ocr_text"] == 1
    assert "authority_verified" not in answer
    assert not answer["issuer_identity_verified"]
    assert "Private" not in json.dumps(answer)


def test_human_output_always_disclaims_authority(inputs, tmp_path, capsys):
    source, _ = inputs
    assert cli.main([str(source), "--output", str(tmp_path / "atlas.json")]) == 0
    content = capsys.readouterr().out
    assert "source authority" in content
    assert "completeness" in content
    assert "release approval" in content


def test_cli_custom_queue_limit_keeps_omission_count(inputs, tmp_path):
    source, _ = inputs
    outcome = cli.export_page_atlas(source, tmp_path / "partial.json", max_queue=2)
    assert outcome["queue_pages"] == 2
    assert outcome["omitted_pages"] == 4


def test_output_never_overwrites_preexisting_file(inputs, tmp_path):
    source, _ = inputs
    target = tmp_path / "atlas.json"
    cli.export_page_atlas(source, target)
    prior = target.read_bytes()
    with pytest.raises(cli.PageAtlasCliError):
        cli.export_page_atlas(source, target)
    assert target.read_bytes() == prior


def test_source_quote_never_appears_in_failure_message(inputs, tmp_path, capsys):
    source, report = inputs
    text = "Private Applicant Person identifier AA123"
    report.findings[0].original.text = text
    report.documents[0].pages_without_text = [1, 2]
    assert cli.main([str(source), "--output", str(tmp_path / "never.json")]) == 1
    output = capsys.readouterr()
    assert text not in output.out + output.err
    assert not (tmp_path / "never.json").exists()


def test_import_error_remains_redacted(inputs, tmp_path, monkeypatch, capsys):
    source, _ = inputs

    def failed(_):
        raise ValueError("Sensitive private source quoted by lower trust parser")

    monkeypatch.setattr(sys.modules["noticebridge.verify_report"], "_load_report", failed)
    assert cli.main([str(source), "--output", str(tmp_path / "never.json")]) == 1
    assert "Sensitive private" not in capsys.readouterr().err


def test_malformed_budget_does_not_create_output(inputs, tmp_path):
    source, _ = inputs
    with pytest.raises(cli.PageAtlasCliError):
        cli.export_page_atlas(source, tmp_path / "never.json", max_queue=-1)
    assert not (tmp_path / "never.json").exists()


def test_ocr_uncertainty_survives_quote_free_export(inputs, tmp_path):
    source, _ = inputs
    result = tmp_path / "atlas.json"
    cli.export_page_atlas(source, result)
    data = json.loads(result.read_text())
    entry = next(
        item for item in data["queue"] if item["document_role"] == "revised" and item["page"] == 1
    )
    assert entry["ocr_was_used"] is True
    assert entry["text_state"] == "ocr_text"
    assert entry["verified_official_source"] is False


def test_missing_source_file_is_a_load_error_not_a_success(inputs, tmp_path, monkeypatch):
    source, _ = inputs
    monkeypatch.setattr(
        sys.modules["noticebridge.verify_report"],
        "_load_report",
        lambda _: (_ for _ in ()).throw(OSError("private path")),
    )
    with pytest.raises(cli.PageAtlasCliError):
        cli.export_page_atlas(source, tmp_path / "never.json")


def test_cli_never_sends_data_over_network(monkeypatch, inputs, tmp_path):
    import socket

    source, _ = inputs
    monkeypatch.setattr(
        socket,
        "create_connection",
        lambda *args, **kwargs: pytest.fail("Unexpected outbound socket connection"),
    )
    cli.export_page_atlas(source, tmp_path / "atlas.json")


def test_reexport_different_queue_budget_changes_output_not_source(inputs, tmp_path):
    source, report = inputs
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    original = report.documents[0].sha256
    cli.export_page_atlas(source, first, max_queue=2)
    cli.export_page_atlas(source, second, max_queue=6)
    assert json.loads(first.read_text())["summary"]["omitted_pages"] == 4
    assert json.loads(second.read_text())["summary"]["omitted_pages"] == 0
    assert report.documents[0].sha256 == original
