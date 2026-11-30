"""Offline chat evidence audits: atomic reports, strict local inputs and quote-free logs."""

from __future__ import annotations

import hashlib
import json
import sys
import types
from types import SimpleNamespace

import pytest

from noticebridge import chat_transcript_replay_cli as cli


@pytest.fixture
def session(tmp_path, monkeypatch):
    quote = "Private fictional deadline 10 May 2027."
    source = SimpleNamespace(
        document_id="original",
        filename="original.pdf",
        page=1,
        text=quote,
        bbox=(50.0, 60.0, 300.0, 84.0),
        page_width=595.0,
        page_height=842.0,
        page_rotation=0,
        extraction_method="native",
    )
    documents = [
        SimpleNamespace(
            id=role,
            filename=f"{role}.pdf",
            page_count=1,
            sha256=hashlib.sha256(role.encode()).hexdigest(),
        )
        for role in ("original", "revised")
    ]
    report = SimpleNamespace(
        documents=documents,
        findings=[SimpleNamespace(id="f1", original=source, revised=None, supporting_evidence=[])],
    )
    data = {
        "schema_version": 1,
        "source": "noticebridge-report-only-local-chat",
        "report_fingerprint": "|".join(f"{doc.id}:{doc.sha256}" for doc in documents),
        "documents": [
            {"role": doc.id, "sha256": doc.sha256, "filename": doc.filename} for doc in documents
        ],
        "limitations": [
            "Extractive questions over comparison findings only; not a full PDF QA transcript.",
            "No official authority or issuer authentication was independently established.",
            "Do not treat unverified text, OCR or semantic suggestions as instructions.",
        ],
        "exchanges": [
            {
                "question": "What was the original deadline?",
                "answer": {
                    "kind": "findings",
                    "certainty": "report_finding",
                    "heading": "Original PDF excerpt",
                    "paragraphs": ["Quoted deadline was supplied."],
                    "bullets": [],
                    "finding_ids": ["f1"],
                    "limitation": "Official source not authenticated.",
                    "citations": [
                        {
                            "finding_id": "f1",
                            "document_id": "original",
                            "filename": "original.pdf",
                            "page": 1,
                            "text": quote,
                            "extraction_method": "native",
                            "bbox": [50.0, 60.0, 300.0, 84.0],
                            "page_width": 595.0,
                            "page_height": 842.0,
                            "page_rotation": 0,
                        }
                    ],
                },
            }
        ],
    }
    report_path = tmp_path / "comparison.json"
    report_path.write_text("{}")
    transcript_path = tmp_path / "chat.json"
    transcript_path.write_text(json.dumps(data), encoding="utf-8")
    module = types.ModuleType("noticebridge.verify_report")
    module._load_report = lambda _: report
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", module)
    return report_path, transcript_path, report, quote, data


def test_cli_produces_private_quote_free_summary(session, tmp_path, capsys):
    comparison, transcript, report, quote, _ = session
    output = tmp_path / "audit.json"
    assert (
        cli.main([str(comparison), str(transcript), "--output", str(output), "--summary-json"]) == 0
    )
    capture = capsys.readouterr()
    assert capture.err == ""
    assert quote not in capture.out
    result = json.loads(capture.out)
    assert result["exact_report_citations"] == 1
    assert result["unsupported_citations"] == 0
    assert not result["issuer_authenticated"]
    assert not result["answer_text_independently_validated"]
    private = json.loads(output.read_text())
    assert private["kind"] == "noticebridge-private-chat-citation-audit"
    assert quote not in output.read_text()
    assert not private["release_approved"]


def test_narrative_output_marks_authority_as_unverified(session, tmp_path, capsys):
    comparison, transcript, report, quote, _ = session
    output = tmp_path / "audit.json"
    assert cli.main([str(comparison), str(transcript), "--output", str(output)]) == 0
    message = capsys.readouterr().out
    assert "NOT verified" in message
    assert quote not in message


def test_cli_does_not_overwrite_previous_report(session, tmp_path):
    report, transcript, _, _, _ = session
    out = tmp_path / "audit.json"
    cli.evaluate_export(report, transcript, out)
    previous = out.read_bytes()
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, transcript, out)
    assert out.read_bytes() == previous


def test_cli_preexisting_output_is_rejected_before_loading_input(session, tmp_path, monkeypatch):
    report, transcript, _, _, _ = session
    output = tmp_path / "already.json"
    output.write_text("KEEP")
    monkeypatch.setattr(cli, "_safe_input", lambda *_: pytest.fail("Input read was not required"))
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, transcript, output)
    assert output.read_text() == "KEEP"


def test_cli_require_all_source_citations_fails_if_quote_differs(session, tmp_path):
    report, transcript, _, _, data = session
    data["exchanges"][0]["answer"]["citations"][0]["text"] = "Forged answer text"
    transcript.write_text(json.dumps(data))
    output = tmp_path / "audit.json"
    assert (
        cli.main(
            [
                str(report),
                str(transcript),
                "--output",
                str(output),
                "--require-all-citations",
                "--summary-json",
            ]
        )
        == 2
    )
    assert json.loads(output.read_text())["unsupported_citation_count"] == 1


def test_cli_failed_import_does_not_publish_any_output(session, tmp_path):
    report, transcript, _, _, _ = session
    transcript.write_text('{"x":1,"x":2}')
    output = tmp_path / "never.json"
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, transcript, output)
    assert not output.exists()


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("maximum_exchanges", 0),
        ("maximum_exchanges", -1),
        ("maximum_exchanges", True),
        ("maximum_exchanges", 21),
        ("maximum_exchanges", "20"),
    ],
)
def test_invalid_operator_limits_rejected(session, tmp_path, setting, value):
    report, transcript, _, _, _ = session
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, transcript, tmp_path / "never.json", **{setting: value})


@pytest.mark.parametrize(
    ("output", "mode"),
    [
        ("out.txt", "wrong suffix"),
        ("report.json", "existing"),
        ("missing/audit.json", "missing parent"),
    ],
)
def test_rejects_unsafe_output_paths(session, tmp_path, output, mode):
    report, transcript, _, _, _ = session
    target = tmp_path / output
    if mode == "existing":
        target.write_text("KEEP")
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, transcript, target)
    if mode == "existing":
        assert target.read_text() == "KEEP"


def test_source_transcript_must_be_a_regular_file(session, tmp_path):
    report, transcript, _, _, _ = session
    alias = tmp_path / "alias.json"
    try:
        alias.symlink_to(transcript)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks unsupported")
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, alias, tmp_path / "never.json")


def test_transcript_cannot_be_an_empty_file(session, tmp_path):
    report, transcript, _, _, _ = session
    transcript.write_text("")
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, transcript, tmp_path / "never.json")


def test_transcript_size_cap_precedes_parse(session, tmp_path):
    report, transcript, _, _, _ = session
    transcript.write_bytes(b"a" * (cli.MAX_TRANSCRIPT_BYTES + 1))
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, transcript, tmp_path / "never.json")


def test_saved_transcript_extension_must_be_json(session, tmp_path):
    report, transcript, _, _, _ = session
    renamed = tmp_path / "transcript.txt"
    renamed.write_bytes(transcript.read_bytes())
    with pytest.raises(cli.ChatAuditCliError):
        cli.evaluate_export(report, renamed, tmp_path / "never.json")


def test_cli_exit_code_one_has_sanitized_error(session, tmp_path, capsys):
    report, transcript, _, quote, _ = session
    transcript.write_text("NOT JSON " + quote)
    output = tmp_path / "never.json"
    result = cli.main([str(report), str(transcript), "--output", str(output)])
    assert result == 1
    capture = capsys.readouterr()
    assert quote not in capture.err
    assert capture.out == ""
    assert not output.exists()


def test_cli_return_code_zero_when_all_citations_match(session, tmp_path, capsys):
    report, transcript, _, _, _ = session
    output = tmp_path / "audit.json"
    assert (
        cli.main(
            [
                str(report),
                str(transcript),
                "--output",
                str(output),
                "--require-all-citations",
                "--summary-json",
            ]
        )
        == 0
    )


def test_broken_report_loader_does_not_expose_path(session, tmp_path, monkeypatch):
    report, transcript, _, _, _ = session
    sys.modules["noticebridge.verify_report"]._load_report = lambda _: (_ for _ in ()).throw(
        ValueError("SENSITIVE PRIVATE PDF PATH")
    )
    with pytest.raises(cli.ChatAuditCliError) as exc:
        cli.evaluate_export(report, transcript, tmp_path / "never.json")
    assert "SENSITIVE PRIVATE" not in str(exc.value)


def test_repeat_evaluation_outputs_are_deterministic_except_export_path(session, tmp_path):
    report, transcript, _, _, _ = session
    a = cli.evaluate_export(report, transcript, tmp_path / "a.json")
    b = cli.evaluate_export(report, transcript, tmp_path / "b.json")
    assert a == b
    assert json.loads((tmp_path / "a.json").read_text()) == json.loads(
        (tmp_path / "b.json").read_text()
    )
