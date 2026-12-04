"""Private offline chat CLI: no model, no automatic source-text terminal output."""

import hashlib
import io
import json
import sys
import types
from pathlib import Path

import pytest
from test_chat_queries import _report

from noticebridge.chat_cli import (
    QueryCliError,
    _private_export,
    _read_question,
    _summary,
    _verify_optional_sources,
    execute,
    main,
)
from noticebridge.chat_queries import Answer, ask_report


@pytest.fixture
def source():
    return _report()


@pytest.fixture
def fake_saved_loader(monkeypatch, source):
    module = types.ModuleType("noticebridge.verify_report")

    class ReplayError(ValueError):
        pass

    module.ReplayError = ReplayError
    module._load_report = lambda _path: source
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", module)
    return module


@pytest.fixture
def fake_atomic_writer(monkeypatch):
    module = types.ModuleType("noticebridge.compare_cli")

    class CliError(ValueError):
        pass

    def publish(path, data):
        if path.exists():
            raise CliError("File already exists")
        path.write_bytes(data)

    module.CliError = CliError
    module._publish_report = publish
    monkeypatch.setitem(sys.modules, "noticebridge.compare_cli", module)
    return module


def test_offline_execute_returns_count_only_without_source_quotations(source, capsys):
    results = execute(source, ["Which registration deadline changed?"])
    output = capsys.readouterr()
    assert results[0]["status"] == "report_match"
    assert "10 June" not in output.out
    assert "20 June" not in output.out
    assert "registration" not in output.out.lower()
    assert "not independently issuer-authenticated" in output.out
    assert output.err == ""


def test_quote_free_machine_summary_is_valid_json_without_report_paragraphs(source, capsys):
    results = execute(source, ["What changed about the application fee?"], stdout_json=True)
    raw = capsys.readouterr().out
    obj = json.loads(raw)
    assert obj["type"] == "noticebridge-local-q-and-a-session-summary"
    assert obj["question_count"] == 1
    assert obj["private_export_sha256"] is None
    assert "INR 200" not in raw
    assert "INR 250" not in raw
    assert "application fee" not in raw
    assert results[0]["authority_verified"] is False


def test_no_evidence_result_is_not_hallucinated_into_an_answer(source, capsys):
    result = execute(source, ["Tell me about the lunar scholarship grant"], stdout_json=True)
    _ = capsys.readouterr()
    assert result[0]["status"] == "no_evidence"
    assert result[0]["citations"] == []


def test_multi_question_session_preserves_local_order_and_no_network_or_models(source, capsys):
    results = execute(
        source,
        [
            "What changed in registration deadline?",
            "What changed about the application fee?",
            "Which PDF pages need checking?",
        ],
        stdout_json=True,
    )
    _ = capsys.readouterr()
    assert [item["status"] for item in results] == ["report_match", "report_match", "summary"]
    assert all(item["authority_verified"] is False for item in results)


def test_interactive_question_limit_is_enforced_before_any_processing(source, capsys):
    with pytest.raises(QueryCliError, match="1 to 20 questions"):
        execute(source, ["deadline"] * 21)
    with pytest.raises(QueryCliError, match="1 to 20 questions"):
        execute(source, [])
    assert capsys.readouterr().out == ""


def test_source_report_is_not_modified_by_question_session(source, capsys):
    before = source.findings[0].original.text
    execute(source, ["What is the registration deadline?"], stdout_json=True)
    _ = capsys.readouterr()
    assert source.findings[0].original.text == before
    assert source.findings[0].revised.text == "Registration deadline: 20 June 2026"


def test_private_export_contains_explicit_questions_and_source_quotes(source):
    question = "Which registration deadline changed?"
    answer = ask_report(source, question)
    payload = _private_export(source, [(question, answer)], replay_verified=False)
    data = json.loads(payload)
    assert data["schema_version"] == 1
    assert data["type"] == "noticebridge-private-query-transcript"
    assert data["authority_verified"] is False
    assert data["source_replay_verified"] is False
    assert data["questions"][0]["question"] == question
    assert data["questions"][0]["answer"]["citations"][0]["page"] == 1
    assert "10 June" in payload.decode("utf-8")
    assert data["document_fingerprints"]["original"] == "a" * 64


def test_private_output_is_never_replaced_on_second_attempt(
    source,
    tmp_path,
    fake_atomic_writer,
    capsys,
):
    destination = tmp_path / "private-qa.json"
    execute(source, ["Which registration deadline changed?"], output=destination)
    first = destination.read_bytes()
    assert len(first) > 100
    with pytest.raises(QueryCliError, match="without overwriting"):
        execute(source, ["What is the fee?"], output=destination)
    assert destination.read_bytes() == first
    assert "10 June" not in capsys.readouterr().out


def test_private_file_receives_correct_report_fingerprints(
    source,
    tmp_path,
    fake_atomic_writer,
    capsys,
):
    destination = tmp_path / "private-export.json"
    execute(
        source, ["Explain finding f1"], output=destination, replay_verified=True, stdout_json=True
    )
    printed = json.loads(capsys.readouterr().out)
    assert printed["private_export_sha256"] == hashlib.sha256(destination.read_bytes()).hexdigest()
    exported = json.loads(destination.read_text())
    assert exported["source_replay_verified"] is True
    assert exported["document_fingerprints"] == {"original": "a" * 64, "revised": "b" * 64}


def test_output_path_must_be_json_and_will_not_make_directories(
    source,
    tmp_path,
    fake_atomic_writer,
):
    with pytest.raises(QueryCliError, match="end with .json"):
        execute(source, ["summary"], output=tmp_path / "private.txt")


def test_main_can_process_validated_report_with_quote_free_stdout(
    source,
    fake_saved_loader,
    tmp_path,
    capsys,
):
    path = tmp_path / "example.json"
    path.write_text("{}", encoding="utf-8")
    status = main(
        [str(path), "--question", "What changed in registration deadline?", "--summary-json"]
    )
    assert status == 0
    data = json.loads(capsys.readouterr().out)
    assert data["answers"][0]["status"] == "report_match"
    assert "10 June" not in json.dumps(data)


def test_main_rejects_missing_saved_report_with_sanitized_message(tmp_path, capsys):
    status = main([str(tmp_path / "missing.json"), "--question", "What changed?"])
    assert status == 1
    error = capsys.readouterr().err
    assert "Could not inspect" in error
    assert "Traceback" not in error


def test_main_displays_no_quotes_for_multiple_cli_questions(
    source,
    fake_saved_loader,
    tmp_path,
    capsys,
):
    path = tmp_path / "saved.json"
    path.write_text("{}", encoding="utf-8")
    status = main(
        [
            str(path),
            "--question",
            "Which registration deadline changed?",
            "--question",
            "What is the application fee?",
        ]
    )
    output = capsys.readouterr().out
    assert status == 0
    assert "Answer 1:" in output and "Answer 2:" in output
    assert "INR 200" not in output
    assert "10 June" not in output


def test_main_interactive_accepts_termination_without_export(
    source,
    fake_saved_loader,
    tmp_path,
    monkeypatch,
    capsys,
):
    path = tmp_path / "saved.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.StringIO("Which registration deadline changed?\n/exit\n"))
    assert main([str(path), "--interactive"]) == 0
    output = capsys.readouterr().out
    assert "Answer 1:" in output
    assert "10 June" not in output
    assert "INR 200" not in output


def test_main_interactive_empty_session_does_not_write_export(
    source,
    fake_saved_loader,
    fake_atomic_writer,
    tmp_path,
    monkeypatch,
    capsys,
):
    path = tmp_path / "saved.json"
    path.write_text("{}", encoding="utf-8")
    destination = tmp_path / "transcript.json"
    monkeypatch.setattr(sys, "stdin", io.StringIO("/quit\n"))
    assert main([str(path), "--interactive", "--output", str(destination)]) == 0
    assert not destination.exists()
    assert "No question was submitted" in capsys.readouterr().out


def test_interactive_session_recovers_from_oversized_line_and_keeps_valid_answers(
    source, fake_saved_loader, fake_atomic_writer, tmp_path, monkeypatch, capsys
):
    report_path = tmp_path / "source.json"
    report_path.write_text("{}", encoding="utf-8")
    output_path = tmp_path / "session.json"
    question_one = "Which registration deadline changed?"
    question_two = "What changed about the application fee?"
    monkeypatch.setattr(
        sys, "stdin",
        io.StringIO(f"{question_one}\\n" + "x" * 800 + f"\\n{question_two}\\n/exit\\n"),
    )
    assert main([str(report_path), "--interactive", "--output", str(output_path)]) == 0
    printed = capsys.readouterr().out
    assert "Question exceeds 500 characters" in printed
    assert "Answer 1:" in printed
    assert "Answer 2:" in printed
    assert "10 June" not in printed
    assert "INR 200" not in printed
    transcript = json.loads(output_path.read_text(encoding="utf-8"))
    assert [entry["question"] for entry in transcript["questions"]] == [
        question_one, question_two,
    ]


def test_both_pdf_paths_are_required_for_replay(source):
    with pytest.raises(QueryCliError, match="both"):
        _verify_optional_sources(source, Path("old.pdf"), None)
    with pytest.raises(QueryCliError, match="both"):
        _verify_optional_sources(source, None, Path("new.pdf"))
    assert _verify_optional_sources(source, None, None) is False


def test_oversized_interactive_question_is_drained_before_next_input(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("x" * 800 + "\nnext\n"))
    with pytest.raises(QueryCliError, match="exceeds"):
        _read_question()
    assert _read_question() == "next"


def test_quote_free_summary_is_independent_of_question_body():
    answer = Answer(
        "report_match",
        "Changed fee",
        lines=["Private source text: password example"],
        bullets=["Private source excerpt"],
    )
    result = _summary(answer, replay_verified=False)
    data = json.dumps(result)
    assert "password example" not in data
    assert "Private source excerpt" not in data
    assert result["source_replay_verified"] is False


def test_report_schemas_are_rejected_without_leaking_source_text(
    tmp_path,
    monkeypatch,
    capsys,
):
    module = types.ModuleType("noticebridge.verify_report")

    class ReplayError(ValueError):
        pass

    module.ReplayError = ReplayError
    module._load_report = lambda _path: (_ for _ in ()).throw(ReplayError("SECRET PDF PARAGRAPH"))
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", module)
    path = tmp_path / "bad.json"
    path.write_text("{}", encoding="utf-8")
    assert main([str(path), "--question", "what changed?"]) == 1
    error = capsys.readouterr().err
    assert "SECRET PDF PARAGRAPH" not in error
    assert "schema validation" in error
