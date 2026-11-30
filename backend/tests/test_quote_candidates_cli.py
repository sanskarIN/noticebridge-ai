"""End-to-end local source-location CLI output, atomicity and privacy."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from types import SimpleNamespace

import pymupdf
import pytest

from noticebridge import quote_candidates_cli as cli


@pytest.fixture
def files(tmp_path, monkeypatch):
    old = pymupdf.open()
    new = pymupdf.open()
    first = old.new_page()
    second = new.new_page()
    first.insert_text((48, 86), "Private synthetic filing deadline 18 January 2027")
    second.insert_text((48, 86), "Private synthetic filing deadline 21 January 2027")
    a = old.tobytes()
    b = new.tobytes()
    old.close()
    new.close()
    old_path = tmp_path / "original.pdf"
    new_path = tmp_path / "revised.pdf"
    old_path.write_bytes(a)
    new_path.write_bytes(b)
    passage = "Private synthetic filing deadline 18 January 2027"
    source = SimpleNamespace(
        document_id="original",
        page=1,
        text=passage,
        bbox=(48.0, 280.0, 370.0, 299.0),
        page_width=595.0,
        page_height=842.0,
        page_rotation=0,
        extraction_method="native",
    )
    report = SimpleNamespace(
        documents=[
            SimpleNamespace(id="original", sha256=hashlib.sha256(a).hexdigest(), page_count=1),
            SimpleNamespace(id="revised", sha256=hashlib.sha256(b).hexdigest(), page_count=1),
        ],
        findings=[SimpleNamespace(original=source, revised=None, supporting_evidence=[])],
    )
    report_path = tmp_path / "report.json"
    report_path.write_text('{"synthetic":true}', encoding="utf-8")
    monkeypatch.setattr(cli, "_read_comparison", lambda _: report)
    return report_path, old_path, new_path, report


def test_cli_produces_source_bound_private_file(files, tmp_path, capsys):
    report, old, new, _ = files
    output = tmp_path / "locations.json"
    assert (
        cli.main([str(report), str(old), str(new), "--output", str(output), "--summary-json"]) == 0
    )
    cap = capsys.readouterr()
    assert not cap.err
    assert "Private synthetic" not in cap.out
    summary = json.loads(cap.out)
    contents = json.loads(output.read_text())
    assert contents["kind"] == "noticebridge-private-evidence-location-review"
    assert (
        contents["source_fingerprints"]["original"] == hashlib.sha256(old.read_bytes()).hexdigest()
    )
    assert (
        contents["source_fingerprints"]["revised"] == hashlib.sha256(new.read_bytes()).hexdigest()
    )
    assert summary["candidate_count"] == contents["candidate_count"]
    assert contents["reference_count"] >= 1
    assert "Private synthetic" not in output.read_text()
    assert contents["issuer_authenticated"] is False
    assert contents["source_evidence_replaced"] is False
    assert contents["release_approved"] is False


def test_cli_runs_in_a_real_new_python_process(files, tmp_path):
    # The mock comparison fixture is intentionally not a canonical report.
    # A new Python process cannot inherit its in-process monkeypatch, so
    # generate a genuine report from the same synthetic PDF bytes instead.
    from noticebridge.compare import compare_documents
    from noticebridge.extract import extract_pdf

    report, old, new, _ = files
    original = extract_pdf(
        old.read_bytes(),
        document_id="original",
        filename=old.name,
    )
    revised = extract_pdf(
        new.read_bytes(),
        document_id="revised",
        filename=new.name,
    )
    genuine = compare_documents(original, revised)
    assert genuine.findings
    report.write_text(genuine.model_dump_json(indent=2), encoding="utf-8")
    output = tmp_path / "subprocess.json"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.quote_candidates_cli",
            str(report),
            str(old),
            str(new),
            "--output",
            str(output),
            "--summary-json",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert not proc.stderr
    assert output.exists()
    assert json.loads(proc.stdout)["reference_count"] >= 1
    assert "Private synthetic" not in proc.stdout


def test_normal_console_message_still_never_shows_a_private_quote(files, tmp_path, capsys):
    report, old, new, _ = files
    output = tmp_path / "saved.json"
    assert cli.main([str(report), str(old), str(new), "--output", str(output)]) == 0
    message = capsys.readouterr().out
    assert "Original evidence was not modified" in message
    assert "Private synthetic" not in message


def test_refuse_to_overwrite_preexisting_evidence(files, tmp_path):
    report, old, new, _ = files
    output = tmp_path / "existing.json"
    output.write_text("do not replace")
    with pytest.raises(cli.LocationCliError):
        cli.produce_locations(report, old, new, output)
    assert output.read_text() == "do not replace"


def test_never_overwrite_a_previous_successful_export(files, tmp_path):
    report, old, new, _ = files
    output = tmp_path / "existing.json"
    cli.produce_locations(report, old, new, output)
    before = output.read_bytes()
    with pytest.raises(cli.LocationCliError):
        cli.produce_locations(report, old, new, output)
    assert output.read_bytes() == before


@pytest.mark.parametrize(
    ("parameter", "value"),
    [
        ("nearby", -1),
        ("nearby", 3),
        ("nearby", True),
        ("maximum", 0),
        ("maximum", 6),
        ("maximum", True),
        ("limit", 0),
        ("limit", 901),
        ("limit", True),
    ],
)
def test_invalid_cli_settings_never_publish(files, tmp_path, parameter, value):
    report, old, new, _ = files
    output = tmp_path / "invalid.json"
    with pytest.raises(cli.LocationCliError):
        cli.produce_locations(report, old, new, output, **{parameter: value})
    assert not output.exists()


def test_wrong_pdf_hash_rejected_before_any_output(files, tmp_path):
    report, old, new, _ = files
    with old.open("ab") as stream:
        stream.write(b"wrong version")
    output = tmp_path / "never.json"
    with pytest.raises(cli.LocationCliError):
        cli.produce_locations(report, old, new, output)
    assert not output.exists()


def test_symlink_pdf_source_refused(files, tmp_path):
    report, old, new, _ = files
    alias = tmp_path / "alias.pdf"
    try:
        alias.symlink_to(old)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks unsupported")
    output = tmp_path / "never.json"
    with pytest.raises(cli.LocationCliError):
        cli.produce_locations(report, alias, new, output)
    assert not output.exists()


def test_missing_source_file_has_sanitized_error(files, tmp_path):
    report, old, new, _ = files
    missing = tmp_path / "private-secret-source.pdf"
    with pytest.raises(cli.LocationCliError) as info:
        cli.produce_locations(report, missing, new, tmp_path / "never.json")
    assert "private-secret-source" not in str(info.value)


def test_cannot_use_output_path_that_is_a_directory(files, tmp_path):
    report, old, new, _ = files
    output = tmp_path / "directory.json"
    output.mkdir()
    with pytest.raises(cli.LocationCliError):
        cli.produce_locations(report, old, new, output)


def test_non_pdf_extension_is_rejected_even_for_real_pdf(files, tmp_path):
    report, old, new, _ = files
    disguised = tmp_path / "original.txt"
    disguised.write_bytes(old.read_bytes())
    with pytest.raises(cli.LocationCliError):
        cli.produce_locations(report, disguised, new, tmp_path / "never.json")


def test_run_fails_on_invalid_comparison_report(files, tmp_path, monkeypatch):
    _, old, new, _ = files
    broken = tmp_path / "invalid.json"
    broken.write_text('{"untrusted":"Private synthetic"}')

    def untrusted_loader(path):
        raise cli.AuditCliError("Hidden source cannot be used")

    monkeypatch.setattr(cli, "_read_comparison", untrusted_loader)
    with pytest.raises(cli.LocationCliError) as info:
        cli.produce_locations(broken, old, new, tmp_path / "never.json")
    assert "Private synthetic" not in str(info.value)


def test_require_no_manual_never_returns_success_for_queued_quotes(files, tmp_path):
    report, old, new, _ = files
    output = tmp_path / "manual.json"
    status = cli.main(
        [str(report), str(old), str(new), "--output", str(output), "--require-no-manual"]
    )
    assert status == 2
    assert output.exists()


def test_unsupported_destination_suffix_is_rejected(files, tmp_path):
    report, old, new, _ = files
    with pytest.raises(cli.LocationCliError):
        cli.produce_locations(report, old, new, tmp_path / "audit.txt")


def test_json_output_does_not_include_source_paths(files, tmp_path):
    report, old, new, _ = files
    output = tmp_path / "locations.json"
    cli.produce_locations(report, old, new, output)
    data = output.read_text()
    assert str(old) not in data and str(new) not in data
    assert "Private synthetic" not in data


def test_review_output_is_deterministic_across_fresh_outputs(files, tmp_path):
    report, old, new, _ = files
    first = tmp_path / "one.json"
    second = tmp_path / "two.json"
    a = cli.produce_locations(report, old, new, first)
    b = cli.produce_locations(report, old, new, second)
    assert a == b
    assert json.loads(first.read_text()) == json.loads(second.read_text())
