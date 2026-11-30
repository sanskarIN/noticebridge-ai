"""Reproducible, synthetic question-answering gate tests."""

import json

import pytest
from test_chat_queries import _report

from noticebridge.chat_evaluation import (
    EvaluationError,
    _ratio,
    evaluate,
    load_suite,
    main,
    parse_suite,
)


def _case(identifier, question, status, ids=(), sources=(), **updates):
    value = {
        "id": identifier,
        "question": question,
        "expected_status": status,
        "expected_finding_ids": list(ids),
        "expected_citations": [
            {"finding_id": item[0], "document_id": item[1], "page": item[2]} for item in sources
        ],
    }
    value.update(updates)
    return value


def _suite(*cases, report=None, **overrides):
    report = report or _report()
    value = {
        "suite_id": "fictional-notice-chat-regression",
        "source_kind": "fictional",
        "source_fingerprints": {doc.id: doc.sha256 for doc in report.documents},
        "cases": list(cases)
        or [
            _case(
                "deadline",
                "Which registration deadline changed?",
                "report_match",
                ["f1"],
                [("f1", "original", 1), ("f1", "revised", 1)],
            ),
            _case(
                "fee",
                "What changed about the application fee?",
                "report_match",
                ["f2"],
                [("f2", "original", 1), ("f2", "revised", 1)],
            ),
            _case("unknown", "What changed in the Mars research grant?", "no_evidence"),
            _case("overview", "Summarize all changes", "summary"),
        ],
        "thresholds": {
            "minimum_exact_id_precision": 1.0,
            "minimum_exact_id_recall": 1.0,
            "maximum_false_assertions": 0,
            "minimum_status_accuracy": 1.0,
        },
    }
    value.update(overrides)
    return value


def test_fictional_suite_scores_precisely_and_does_not_claim_real_accuracy():
    r = _report()
    result = evaluate(r, parse_suite(_suite(report=r)))
    assert result.passed
    assert result.total_cases == 4
    assert result.status_accuracy == 1.0
    assert result.exact_id_precision == 1.0
    assert result.exact_id_recall == 1.0
    assert result.citation_precision == 1.0
    assert result.citation_recall == 1.0
    assert result.false_assertion_count == 0
    assert result.authority_violation_count == 0
    assert result.abstained_cases == 1
    assert (
        "not independent" in result.to_json()["limitations"]
        or "not independent" in result.to_json()["limitations"].lower()
    )


def test_evaluation_never_publishes_question_or_source_paragraphs():
    result = evaluate(_report(), parse_suite(_suite()))
    data = json.dumps(result.to_json(include_cases=True))
    assert "Registration deadline: 10 June" not in data
    assert "Application fee INR 250" not in data
    assert "Mars research grant" not in data
    assert "Which registration" not in data
    assert "exact_id_precision" in data


def test_metrics_are_stable_across_repeated_runs_except_wall_clock():
    r = _report()
    suite = parse_suite(_suite(report=r))
    first = evaluate(r, suite)
    second = evaluate(r, suite)
    for field in (
        "status_accuracy",
        "exact_id_precision",
        "exact_id_recall",
        "passed",
        "false_assertion_count",
        "citation_precision",
        "citation_recall",
    ):
        assert getattr(first, field) == getattr(second, field)


def test_suite_cannot_score_a_different_report_with_same_display_filenames():
    r = _report()
    suite = parse_suite(_suite(report=r))
    r.documents[0].sha256 = "3" * 64
    with pytest.raises(EvaluationError, match="fingerprints"):
        evaluate(r, suite)


def test_duplicate_case_ids_are_rejected_before_evaluation():
    data = _suite()
    data["cases"][1]["id"] = data["cases"][0]["id"]
    with pytest.raises(EvaluationError, match="unique"):
        parse_suite(data)


def test_case_with_uncited_expected_finding_is_rejected():
    data = _suite()
    data["cases"][0]["expected_citations"][0]["finding_id"] = "f999"
    with pytest.raises(EvaluationError, match="refer to expected"):
        parse_suite(data)


def test_unsupported_source_role_or_page_is_rejected():
    data = _suite()
    data["cases"][0]["expected_citations"][0]["page"] = 999
    with pytest.raises(EvaluationError, match="unsupported"):
        parse_suite(data)
    data = _suite()
    data["cases"][0]["expected_citations"][0]["document_id"] = "official"
    with pytest.raises(EvaluationError, match="unsupported"):
        parse_suite(data)


def test_unsupported_suite_source_kind_rejected_even_when_label_claims_genuine_data():
    data = _suite(source_kind="verified-real-world-accurate")
    with pytest.raises(EvaluationError, match="Source kind"):
        parse_suite(data)


def test_no_evidence_case_cannot_expect_a_quotation_or_finding():
    data = _suite()
    data["cases"][2]["expected_finding_ids"] = ["f1"]
    with pytest.raises(EvaluationError, match="abstention"):
        parse_suite(data)


def test_suite_requires_thresholds_specified_in_advance():
    data = _suite()
    del data["thresholds"]["minimum_exact_id_recall"]
    with pytest.raises(EvaluationError, match="thresholds"):
        parse_suite(data)


def test_nonfinite_or_out_of_bounds_thresholds_never_pass():
    for value in (float("nan"), float("inf"), -0.1, 1.1, "1", None, True):
        data = _suite()
        data["thresholds"]["minimum_exact_id_precision"] = value
        with pytest.raises(EvaluationError, match="finite number"):
            parse_suite(data)


def test_float_false_assertion_gate_rejected_even_when_numerically_integral():
    data = _suite()
    data["thresholds"]["maximum_false_assertions"] = 0.0
    with pytest.raises(EvaluationError, match="nonnegative integer"):
        parse_suite(data)


def test_failed_recall_threshold_is_reported_instead_of_hidden():
    data = _suite()
    data["cases"][1]["expected_finding_ids"] = ["f1", "f2"]
    # The fee question correctly references only f2; the suite now expects f1 too.
    data["thresholds"]["minimum_exact_id_recall"] = 1.0
    result = evaluate(_report(), parse_suite(data))
    assert not result.passed
    assert result.exact_id_recall < 1
    assert any("recall" in item.lower() for item in result.failures)


def test_failed_precision_threshold_is_reported_instead_of_hidden():
    data = _suite()
    data["cases"][1]["expected_finding_ids"] = ["f1"]
    data["cases"][1]["expected_citations"] = []
    result = evaluate(_report(), parse_suite(data))
    assert not result.passed
    assert result.exact_id_precision < 1
    assert any("precision" in item.lower() for item in result.failures)


def test_an_abstention_case_with_a_report_match_is_counted_as_false_assertion():
    data = _suite()
    data["cases"][0] = _case("deadline", "Which registration deadline changed?", "no_evidence")
    result = evaluate(_report(), parse_suite(data))
    assert result.false_assertion_count == 1
    assert not result.passed
    assert any("Unsupported answers" in item for item in result.failures)


def test_case_latency_is_numeric_and_quotes_are_not_included():
    result = evaluate(_report(), parse_suite(_suite()))
    for case in result.to_json(include_cases=True)["cases"]:
        assert case["elapsed_ms"] >= 0
        assert "question" not in case
        assert "quote" not in case
        assert "status_correct" in case


def test_reader_rejects_duplicate_json_fields(tmp_path):
    path = tmp_path / "suite.json"
    path.write_text('{"suite_id":"one", "suite_id":"two"}', encoding="utf-8")
    with pytest.raises(EvaluationError, match="duplicate JSON"):
        load_suite(path)


def test_reader_rejects_nonfinite_json_constants(tmp_path):
    path = tmp_path / "suite.json"
    path.write_text('{"value":NaN}', encoding="utf-8")
    with pytest.raises(EvaluationError, match="non-finite"):
        load_suite(path)


def test_reader_never_parses_oversized_suite(tmp_path):
    path = tmp_path / "suite.json"
    path.write_bytes(b"{" + b" " * (2 * 1024 * 1024 + 1) + b"}")
    with pytest.raises(EvaluationError, match="2 MiB"):
        load_suite(path)


def test_suite_can_be_loaded_after_json_roundtrip(tmp_path):
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(_suite(), indent=2), encoding="utf-8")
    result = load_suite(path)
    assert result.suite_id == "fictional-notice-chat-regression"
    assert len(result.cases) == 4


def test_cli_outputs_only_quote_free_metrics_and_exit_zero_for_pass(
    tmp_path,
    monkeypatch,
    capsys,
):
    from noticebridge import chat_cli

    report = _report()
    monkeypatch.setattr(chat_cli, "_load_validated_report", lambda _path: report)
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(_suite(report=report)), encoding="utf-8")
    assert main(["report.json", str(suite), "--include-case-metrics"]) == 0
    stdout = capsys.readouterr().out
    parsed = json.loads(stdout)
    assert parsed["case_count"] == 4
    assert parsed["passed"] is True
    assert len(parsed["cases"]) == 4
    assert "Registration deadline: 10 June" not in stdout
    assert "Which registration" not in stdout


def test_cli_returns_exit_one_for_predeclared_gate_failure(tmp_path, monkeypatch, capsys):
    from noticebridge import chat_cli

    monkeypatch.setattr(chat_cli, "_load_validated_report", lambda _path: _report())
    data = _suite()
    data["cases"][1]["expected_finding_ids"] = ["f1"]
    data["cases"][1]["expected_citations"] = []
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(data), encoding="utf-8")
    assert main(["report.json", str(suite)]) == 1
    output = json.loads(capsys.readouterr().out)
    assert not output["passed"]
    assert "Finding-ID precision" in output["gate_failures"][0]


def test_cli_does_not_echo_invalid_suite_payload_on_error(tmp_path, monkeypatch, capsys):
    from noticebridge import chat_cli

    monkeypatch.setattr(chat_cli, "_load_validated_report", lambda _path: _report())
    suite = tmp_path / "suite.json"
    suite.write_text('{"secret":"PRIVATE OCR PARAGRAPH"}', encoding="utf-8")
    assert main(["report.json", str(suite)]) == 2
    output = capsys.readouterr().err
    assert "PRIVATE OCR PARAGRAPH" not in output
    assert "Evaluation failed" in output


def test_empty_ratio_has_one_unless_metric_not_annotated():
    assert _ratio(0, 0) == 1.0
    assert _ratio(1, 2) == 0.5
