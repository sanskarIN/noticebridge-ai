"""Offline full-PDF CLI: private export, source identity and quote-free logging."""

import hashlib
import json
import sys
import types
from types import SimpleNamespace

import pytest
from test_document_search import digest, make_pdf

from noticebridge.document_search_cli import (
    DocumentSearchCliError,
    _check_questions,
    _private_payload,
    _quote_free_summary,
    _read_questions,
    _read_source,
    _save_no_replace,
    execute,
    main,
)


@pytest.fixture
def sources():
    return (
        make_pdf([["Registration deadline 10 June 2026", "Fee INR 200"]]),
        make_pdf([["Registration deadline 20 June 2026", "Fee INR 250"]]),
    )


@pytest.fixture
def report(sources):
    old, new = sources
    return SimpleNamespace(
        documents=[
            SimpleNamespace(
                id="original",
                sha256=digest(old),
                page_count=1,
                filename="original.pdf",
            ),
            SimpleNamespace(
                id="revised",
                sha256=digest(new),
                page_count=1,
                filename="revised.pdf",
            ),
        ]
    )


@pytest.fixture
def source_paths(tmp_path, sources):
    original = tmp_path / "original.pdf"
    revised = tmp_path / "revised.pdf"
    original.write_bytes(sources[0])
    revised.write_bytes(sources[1])
    return original, revised


@pytest.fixture
def fake_report_loader(monkeypatch, report):
    module = types.ModuleType("noticebridge.verify_report")

    class ReplayError(ValueError):
        pass

    module.ReplayError = ReplayError
    module._load_report = lambda _path: report
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", module)
    return module


@pytest.fixture
def fake_private_writer(monkeypatch):
    module = types.ModuleType("noticebridge.compare_cli")

    class CliError(ValueError):
        pass

    def publish(path, content):
        if path.exists():
            raise CliError("Output already exists")
        path.write_bytes(content)

    module.CliError = CliError
    module._publish_report = publish
    monkeypatch.setitem(sys.modules, "noticebridge.compare_cli", module)
    return module


def test_default_output_suppresses_all_source_quotations_and_private_questions(
    report,
    sources,
    capsys,
):
    result = execute(report, *sources, ["Compare registration deadline"])
    output = capsys.readouterr()
    assert len(result) == 1
    assert result[0].hits
    assert "June" not in output.out
    assert "registration" not in output.out.lower()
    assert "original.pdf" not in output.out
    assert "revised.pdf" not in output.out
    assert output.err == ""
    assert "No official issuer authority" in output.out


def test_machine_json_summary_has_only_counters_and_source_fingerprints(
    report,
    sources,
    capsys,
):
    execute(report, *sources, ["Compare registration deadline"], json_stdout=True)
    summary = json.loads(capsys.readouterr().out)
    assert summary["schema_version"] == 1
    assert summary["type"] == "noticebridge-local-full-text-search-summary"
    assert summary["question_count"] == 1
    assert summary["authority_verified"] is False
    assert summary["comparison_verified"] is False
    assert summary["total_source_excerpts"] >= 2
    assert summary["source_sha256"] == {
        "original": digest(sources[0]),
        "revised": digest(sources[1]),
    }
    assert "Registration" not in json.dumps(summary)
    assert summary["private_export_sha256"] is None


def test_real_extracted_quotes_only_appear_in_explicit_private_export(
    report,
    sources,
    tmp_path,
    fake_private_writer,
    capsys,
):
    output_path = tmp_path / "private-search.json"
    answers = execute(
        report,
        *sources,
        ["Compare registration deadline"],
        output=output_path,
        json_stdout=True,
    )
    stdout = capsys.readouterr().out
    assert "20 June" not in stdout
    data = json.loads(output_path.read_text("utf-8"))
    assert data["type"] == "noticebridge-private-full-text-search-results"
    assert data["authority_verified"] is False
    assert data["comparison_verified"] is False
    assert "10 June" in output_path.read_text("utf-8")
    assert "20 June" in output_path.read_text("utf-8")
    assert data["questions"][0]["hits"]
    assert all(hit["page"] == 1 for hit in data["questions"][0]["hits"])
    assert all(
        hit["extraction_method"] == "native_text_layer" for hit in data["questions"][0]["hits"]
    )
    assert answers[0].authority_verified is False
    summary = json.loads(stdout)
    assert summary["private_export_sha256"] == hashlib.sha256(output_path.read_bytes()).hexdigest()


def test_a_private_export_cannot_overwrite_an_existing_file(
    report,
    sources,
    tmp_path,
    fake_private_writer,
):
    output_path = tmp_path / "answers.json"
    output_path.write_text("PRESERVE", encoding="utf-8")
    with pytest.raises(DocumentSearchCliError, match="without overwriting"):
        execute(report, *sources, ["registration"], output=output_path)
    assert output_path.read_text("utf-8") == "PRESERVE"


def test_private_export_is_new_file_on_first_call_but_never_replaced(
    report,
    sources,
    tmp_path,
    fake_private_writer,
    capsys,
):
    output_path = tmp_path / "answers.json"
    execute(report, *sources, ["registration"], output=output_path)
    capsys.readouterr()
    original = output_path.read_bytes()
    with pytest.raises(DocumentSearchCliError):
        execute(report, *sources, ["registration"], output=output_path)
    assert output_path.read_bytes() == original


def test_source_fingerprint_mismatch_prevents_search_and_output(
    report,
    sources,
    tmp_path,
    fake_private_writer,
    capsys,
):
    report.documents[0].sha256 = "9" * 64
    output_path = tmp_path / "answers.json"
    with pytest.raises(DocumentSearchCliError, match="Source bytes"):
        execute(report, *sources, ["registration"], output=output_path)
    assert not output_path.exists()
    assert capsys.readouterr().out == ""


def test_source_page_count_mismatch_fails_without_output(
    report,
    sources,
    tmp_path,
    fake_private_writer,
):
    report.documents[1].page_count = 2
    output_path = tmp_path / "answers.json"
    with pytest.raises(DocumentSearchCliError, match="could not finish"):
        execute(report, *sources, ["registration"], output=output_path)
    assert not output_path.exists()


def test_document_roles_must_be_original_then_revised(report, sources):
    report.documents.reverse()
    with pytest.raises(DocumentSearchCliError, match="expected two PDF roles"):
        execute(report, *sources, ["registration"])


def test_private_export_never_contains_raw_pdf_binary_data(report, sources):
    answers = execute(report, *sources, ["Compare registration deadline"], json_stdout=True)
    payload = _private_payload(answers, *sources)
    assert payload.startswith(b"{\n")
    assert b"%PDF-" not in payload
    assert sources[0] not in payload
    assert sources[1] not in payload


def test_private_export_status_is_not_verified_by_matching_a_pdf_hash(report, sources):
    answers = execute(report, *sources, ["registration"], json_stdout=True)
    private = json.loads(_private_payload(answers, *sources))
    assert private["source_sha256"]["original"] == digest(sources[0])
    assert private["authority_verified"] is False
    assert private["comparison_verified"] is False


def test_quote_free_summary_uses_only_counts_for_unknown_source_question(report, sources):
    answers = execute(report, *sources, ["Astronomy lunar theorem"], json_stdout=True)
    summary = _quote_free_summary(answers, *sources, exported=None)
    assert summary["total_source_excerpts"] == 0
    assert summary["result_statuses"] == {"no_evidence": 1}
    assert summary["cited_roles"] == {"original": 0, "revised": 0}


@pytest.mark.parametrize(
    "questions",
    [
        [],
        [""],
        ["  "],
        [None],
        [False],
        ["q"] * 21,
        ["Z" * 501],
        "single string",
    ],
)
def test_invalid_query_collection_is_rejected(questions):
    with pytest.raises(DocumentSearchCliError):
        _check_questions(questions)


def test_question_validator_preserves_all_requested_queries_in_order():
    assert _check_questions(["  registration  ", " fee "]) == ["registration", "fee"]


def test_question_validator_keeps_unicode_question_intact():
    assert _check_questions(["योजना registration", "资格 fee"]) == [
        "योजना registration",
        "资格 fee",
    ]


def test_question_file_rejects_duplicate_json_fields(tmp_path):
    file = tmp_path / "questions.json"
    file.write_text('{"questions": ["test"], "questions": ["other"]}', encoding="utf-8")
    with pytest.raises(DocumentSearchCliError, match="duplicate"):
        _read_questions(file)


def test_question_file_rejects_unknown_schema_claims(tmp_path):
    file = tmp_path / "questions.json"
    file.write_text('{"questions": ["test"], "official_verified":true}', encoding="utf-8")
    with pytest.raises(DocumentSearchCliError, match="exactly one"):
        _read_questions(file)


def test_question_file_rejects_nonfinite_json_constants(tmp_path):
    file = tmp_path / "questions.json"
    file.write_text('{"questions": ["test"], "unknown":NaN}', encoding="utf-8")
    with pytest.raises(DocumentSearchCliError, match="invalid JSON number"):
        _read_questions(file)


def test_question_file_rejects_invalid_unicode_json(tmp_path):
    file = tmp_path / "questions.json"
    file.write_bytes(b"\xff\xfe\xfa")
    with pytest.raises(DocumentSearchCliError, match="not valid JSON"):
        _read_questions(file)


def test_question_file_rejects_huge_input_before_json_decode(tmp_path):
    file = tmp_path / "questions.json"
    file.write_bytes(b" " * (64 * 1024 + 1))
    with pytest.raises(DocumentSearchCliError, match="64 KiB"):
        _read_questions(file)


def test_question_file_reads_valid_local_json(tmp_path):
    file = tmp_path / "questions.json"
    file.write_text('{"questions": ["registration", "examination fee"]}', encoding="utf-8")
    assert _read_questions(file) == ["registration", "examination fee"]


def test_question_file_must_use_json_extension(tmp_path):
    file = tmp_path / "questions.txt"
    file.write_text('{"questions": ["deadline"]}', encoding="utf-8")
    with pytest.raises(DocumentSearchCliError, match=".json"):
        _read_questions(file)


def test_private_output_cannot_be_written_to_non_json_path(tmp_path):
    with pytest.raises(DocumentSearchCliError, match=".json"):
        _save_no_replace(tmp_path / "private-output.txt", b"anything")


def test_private_output_cannot_exceed_two_megabytes(tmp_path):
    with pytest.raises(DocumentSearchCliError, match="2 MiB"):
        _save_no_replace(tmp_path / "private-output.json", b"z" * (2 * 1024 * 1024 + 1))


def test_cli_rejects_non_pdf_source_before_processing(tmp_path):
    path = tmp_path / "source.txt"
    path.write_bytes(b"%PDF-1.7\n")
    with pytest.raises(DocumentSearchCliError, match=".pdf"):
        _read_source(path, "original")


def test_cli_rejects_empty_pdf_bytes(tmp_path):
    path = tmp_path / "source.pdf"
    path.touch()
    with pytest.raises(DocumentSearchCliError, match="nonempty"):
        _read_source(path, "revised")


def test_cli_rejects_false_pdf_signature(tmp_path):
    path = tmp_path / "source.pdf"
    path.write_bytes(b"fake-application-exam-doc")
    with pytest.raises(DocumentSearchCliError, match="recognized PDF"):
        _read_source(path, "original")


def test_cli_rejects_pdf_larger_than_upload_cap(tmp_path):
    path = tmp_path / "source.pdf"
    with path.open("wb") as stream:
        stream.write(b"%PDF-1.7\n")
        stream.write(b"a" * (10 * 1024 * 1024 + 1))
    with pytest.raises(DocumentSearchCliError, match="10 MiB"):
        _read_source(path, "original")


def test_cli_read_source_is_byte_exact_without_normalizing_line_endings(source_paths, sources):
    original_path, revised_path = source_paths
    assert _read_source(original_path, "original") == sources[0]
    assert _read_source(revised_path, "revised") == sources[1]


def test_cli_returns_nonzero_on_invalid_report_path(tmp_path, capsys):
    assert (
        main(
            [
                str(tmp_path / "missing.json"),
                str(tmp_path / "first.pdf"),
                str(tmp_path / "second.pdf"),
                "--question",
                "registration",
            ]
        )
        == 1
    )
    output = capsys.readouterr()
    assert "Could not inspect the saved comparison" in output.err
    assert output.out == ""


def test_end_to_end_cli_with_fake_saved_report_loader(
    tmp_path,
    source_paths,
    fake_report_loader,
    capsys,
):
    saved_report = tmp_path / "comparison.json"
    saved_report.write_text("saved metadata", encoding="utf-8")
    original, revised = source_paths
    assert (
        main(
            [
                str(saved_report),
                str(original),
                str(revised),
                "--question",
                "Compare registration deadline",
                "--summary-json",
            ]
        )
        == 0
    )
    raw = capsys.readouterr().out
    output = json.loads(raw)
    assert output["question_count"] == 1
    assert output["total_source_excerpts"] >= 2
    assert "June" not in raw
    assert "registration" not in raw.lower()


def test_end_to_end_cli_questions_file_to_explicit_private_export(
    tmp_path,
    source_paths,
    fake_report_loader,
    fake_private_writer,
    capsys,
):
    saved_report = tmp_path / "comparison.json"
    saved_report.write_bytes(b"metadata")
    questions_path = tmp_path / "questions.json"
    questions_path.write_text(
        json.dumps(
            {
                "questions": ["registration deadline", "examination fee"],
            }
        ),
        encoding="utf-8",
    )
    output_path = tmp_path / "private-excerpts.json"
    original, revised = source_paths
    result = main(
        [
            str(saved_report),
            str(original),
            str(revised),
            "--questions-file",
            str(questions_path),
            "--output",
            str(output_path),
            "--summary-json",
        ]
    )
    assert result == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["question_count"] == 2
    data = json.loads(output_path.read_text(encoding="utf-8"))
    assert len(data["questions"]) == 2
    assert data["authority_verified"] is False
    assert "June" in output_path.read_text(encoding="utf-8")


def test_end_to_end_cli_refuses_overwrite_even_on_later_repeated_invocation(
    tmp_path,
    source_paths,
    fake_report_loader,
    fake_private_writer,
    capsys,
):
    saved_report = tmp_path / "comparison.json"
    saved_report.write_bytes(b"metadata")
    output_path = tmp_path / "private-excerpts.json"
    original, revised = source_paths
    argv = [
        str(saved_report),
        str(original),
        str(revised),
        "--question",
        "registration deadline",
        "--output",
        str(output_path),
    ]
    assert main(argv) == 0
    _ = capsys.readouterr()
    first = output_path.read_bytes()
    assert main(argv) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "without overwriting" in output.err
    assert output_path.read_bytes() == first


def test_local_model_mode_gates_and_preserves_real_cli_export(monkeypatch, source_paths, tmp_path):
    from noticebridge import grounded_answer
    from noticebridge.compare_cli import main as compare
    from noticebridge.grounded_answer import GroundedAnswerUnavailable

    original, revised = source_paths
    report_path = tmp_path / "generated-report.json"
    assert compare([str(original), str(revised), "--output", str(report_path)]) == 0
    argv = [
        str(report_path), str(original), str(revised),
        "--question", "What is the revised registration deadline?",
    ]
    observed = []

    async def select(question, evidence):
        observed.append((question, evidence))
        return grounded_answer.ModelSelection({"selected": ["e1"]}, "example:local", "a" * 64)

    monkeypatch.setattr(grounded_answer, "_ollama_select", select)
    default = tmp_path / "default.json"
    assert main([*argv, "--output", str(default)]) == 0
    assert not observed
    assert "local_model_answer" not in json.loads(default.read_bytes())
    assert main([*argv, "--local-model-excerpts"]) == 1
    assert not observed

    new = tmp_path / "model.json"
    assert main([*argv, "--local-model-excerpts", "--output", str(new)]) == 0
    assert len(observed) == 1
    answer = json.loads(new.read_bytes())
    deterministic = json.loads(default.read_bytes())
    assert answer["questions"] == deterministic["questions"]
    assert answer["local_model_answer"]["status"] == "model_selected_source_excerpts"
    citation = answer["local_model_answer"]["citations"][0]
    assert citation["sha256"] == digest(revised.read_bytes())
    assert citation["page"] == 1 and "20 June" in citation["quote"]

    async def unavailable(*_):
        raise GroundedAnswerUnavailable("test provider unavailable")

    monkeypatch.setattr(grounded_answer, "_ollama_select", unavailable)
    fallback = tmp_path / "fallback.json"
    assert main([*argv, "--local-model-excerpts", "--output", str(fallback)]) == 0
    result = json.loads(fallback.read_bytes())
    assert result["questions"] == deterministic["questions"]
    assert result["local_model_answer"]["citations"] == []
    assert result["local_model_answer"]["status"] == (
        "deterministic_fallback_model_unavailable_or_invalid"
    )
