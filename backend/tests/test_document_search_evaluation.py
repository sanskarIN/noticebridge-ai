"""Frozen retrieval evaluation: predeclared source pages and no accuracy claims."""

import json
import sys
import types
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_document_search import digest, make_pdf

from noticebridge.document_search_evaluation import (
    SearchEvaluationError,
    evaluate,
    load_frozen_suite,
    main,
    score_frozen_suite,
)
from noticebridge.document_search_process import run_isolated_document_search


@pytest.fixture
def inputs():
    original = make_pdf(
        [
            ["Registration deadline: 10 June 2026"],
            ["Examination fee for students: INR 200"],
        ]
    )
    revised = make_pdf(
        [
            ["Registration deadline: 20 June 2026"],
            ["Examination fee for students: INR 250"],
        ]
    )
    report = SimpleNamespace(
        documents=[
            SimpleNamespace(
                id="original",
                filename="old.pdf",
                page_count=2,
                sha256=digest(original),
            ),
            SimpleNamespace(
                id="revised",
                filename="new.pdf",
                page_count=2,
                sha256=digest(revised),
            ),
        ]
    )
    return report, original, revised


def suite_dict(report):
    return {
        "schema_version": 1,
        "suite_id": "synthetic-locators-v1",
        "source_kind": "synthetic",
        "source_sha256": {
            "original": report.documents[0].sha256,
            "revised": report.documents[1].sha256,
        },
        "acceptance": {
            "minimum_precision": 1.0,
            "minimum_recall": 1.0,
            "minimum_status_accuracy": 1.0,
            "maximum_wrong_page_citations": 0,
        },
        "cases": [
            {
                "id": "deadline-both",
                "question": "Compare registration deadlines",
                "expected_status": "matches",
                "expected_pages": [
                    {"document_id": "original", "page": 1},
                    {"document_id": "revised", "page": 1},
                ],
            },
            {
                "id": "fee-revised",
                "question": "What is the revised examination fee?",
                "expected_status": "matches",
                "expected_pages": [{"document_id": "revised", "page": 2}],
            },
            {
                "id": "unrelated",
                "question": "What is the Jovian orbital grant?",
                "expected_status": "no_evidence",
                "expected_pages": [],
            },
        ],
    }


def make_suite(tmp_path, report, edit=None):
    value = suite_dict(report)
    if edit:
        edit(value)
    target = tmp_path / "frozen-suite.json"
    target.write_text(json.dumps(value), encoding="utf-8")
    return target


def loaded(tmp_path, report, edit=None):
    return load_frozen_suite(make_suite(tmp_path, report, edit), report)


def results_for(inputs, suite):
    report, old, new = inputs
    return run_isolated_document_search(
        old,
        new,
        original_sha256=report.documents[0].sha256,
        revised_sha256=report.documents[1].sha256,
        original_filename="old.pdf",
        revised_filename="new.pdf",
        original_pages=2,
        revised_pages=2,
        questions=[item.question for item in suite.cases],
    )


def test_frozen_evaluation_reaches_predeclared_gates_on_exact_synthetic_pages(
    inputs,
    tmp_path,
):
    report, old, new = inputs
    suite = loaded(tmp_path, report)
    result = evaluate(report, old, new, suite)
    assert result["passed_predeclared_gates"] is True
    assert result["precision"] == 1.0
    assert result["recall"] == 1.0
    assert result["status_accuracy"] == 1.0
    assert result["wrong_page_citations"] == 0
    assert result["case_count"] == 3
    assert result["exact_case_matches"] == 3
    assert result["real_world_accuracy_claimed"] is False
    assert result["authority_verified"] is False
    assert result["source_kind"] == "synthetic"


def test_evaluation_contains_no_pdf_quotes_or_question_text(inputs, tmp_path):
    report, old, new = inputs
    suite = loaded(tmp_path, report)
    result = evaluate(report, old, new, suite)
    text = json.dumps(result)
    assert "Registration deadline:" not in text
    assert "20 June" not in text
    assert "examination fee?" not in text
    assert "Jovian orbital" not in text
    assert "old.pdf" not in text
    assert "new.pdf" not in text


def test_source_fingerprints_must_match_exact_saved_report(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="different source PDF"):
        loaded(tmp_path, report, lambda data: data["source_sha256"].update(original="0" * 64))


def test_suite_requires_frozen_thresholds_before_run(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="evaluation suite envelope"):
        loaded(tmp_path, report, lambda data: data.pop("acceptance"))


@pytest.mark.parametrize("threshold", [-0.1, 1.1, True, None, "0.5", float("inf")])
def test_invalid_precision_thresholds_rejected_before_evaluation(inputs, tmp_path, threshold):
    report, _, _ = inputs

    def edit(data):
        data["acceptance"]["minimum_precision"] = threshold

    with pytest.raises(SearchEvaluationError):
        loaded(tmp_path, report, edit)


def test_recall_acceptance_cannot_exceed_one(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="recall"):
        loaded(tmp_path, report, lambda data: data["acceptance"].update(minimum_recall=1.2))


def test_status_acceptance_cannot_be_negative(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="status accuracy"):
        loaded(
            tmp_path,
            report,
            lambda data: data["acceptance"].update(minimum_status_accuracy=-0.01),
        )


@pytest.mark.parametrize("bad", [-1, 321, True, 1.1, None, "0"])
def test_wrong_page_threshold_must_be_bounded_integer(inputs, tmp_path, bad):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="citation budget"):
        loaded(
            tmp_path,
            report,
            lambda data: data["acceptance"].update(
                maximum_wrong_page_citations=bad,
            ),
        )


def test_duplicate_case_identifiers_rejected(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="repeated"):
        loaded(tmp_path, report, lambda data: data["cases"][1].update(id="deadline-both"))


def test_duplicate_labeled_page_is_rejected(inputs, tmp_path):
    report, _, _ = inputs

    def edit(data):
        data["cases"][0]["expected_pages"].append({"document_id": "original", "page": 1})

    with pytest.raises(SearchEvaluationError, match="duplicated"):
        loaded(tmp_path, report, edit)


@pytest.mark.parametrize("page", [-1, 0, 3, 200, "1", 1.0, True])
def test_invalid_source_page_labels_are_rejected(inputs, tmp_path, page):
    report, _, _ = inputs

    def edit(data):
        data["cases"][0]["expected_pages"][0]["page"] = page

    with pytest.raises(SearchEvaluationError, match="out of range"):
        loaded(tmp_path, report, edit)


def test_unknown_source_role_is_not_allowed_in_gold_labels(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="out of range"):
        loaded(
            tmp_path,
            report,
            lambda data: data["cases"][0]["expected_pages"][0].update(
                document_id="third_party",
            ),
        )


def test_missing_expected_sources_cannot_be_labeled_as_a_match(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="at least one source page"):
        loaded(tmp_path, report, lambda data: data["cases"][0].update(expected_pages=[]))


def test_abstention_label_cannot_include_expected_source_page(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="at least one source page"):
        loaded(
            tmp_path,
            report,
            lambda data: data["cases"][0].update(expected_status="no_evidence"),
        )


def test_unknown_eval_status_is_rejected(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="status label"):
        loaded(tmp_path, report, lambda data: data["cases"][0].update(expected_status="verified"))


def test_suite_rejects_unknown_json_fields(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="envelope"):
        loaded(tmp_path, report, lambda data: data.update(official_verified=True))


def test_case_rejects_unknown_json_fields(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="case envelope"):
        loaded(tmp_path, report, lambda data: data["cases"][0].update(answer="pay now"))


def test_case_cannot_have_more_than_16_page_labels(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="at most 16"):
        loaded(
            tmp_path,
            report,
            lambda data: data["cases"][0].update(
                expected_pages=[{"document_id": "original", "page": 1}] * 17,
            ),
        )


def test_suite_cannot_have_more_than_20_questions(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="1 to 20"):
        loaded(
            tmp_path,
            report,
            lambda data: data.update(
                cases=data["cases"] * 7,
            ),
        )


def test_invalid_evaluation_source_kind_does_not_claim_independent_human_labels(inputs, tmp_path):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="source kind"):
        loaded(tmp_path, report, lambda data: data.update(source_kind="independent_peer_review"))


def test_valid_manual_label_kind_does_not_automatically_establish_authority(inputs, tmp_path):
    report, _, _ = inputs
    suite = loaded(tmp_path, report, lambda data: data.update(source_kind="manually_labeled"))
    score = score_frozen_suite(suite, results_for(inputs, suite))
    assert score["source_kind"] == "manually_labeled"
    assert score["authority_verified"] is False
    assert score["real_world_accuracy_claimed"] is False


def test_worse_retrieval_fails_strict_recall_gate(inputs, tmp_path):
    report, _, _ = inputs
    suite = loaded(tmp_path, report)
    answers = results_for(inputs, suite)
    broken = replace(answers[0], hits=answers[0].hits[:1])
    scored = score_frozen_suite(suite, [broken, *answers[1:]])
    assert scored["passed_predeclared_gates"] is False
    assert scored["recall"] < 1
    assert scored["missed_page_labels"] >= 1


def test_extra_wrong_page_citation_fails_strict_precision_gate(inputs, tmp_path):
    report, _, _ = inputs
    suite = loaded(tmp_path, report)
    answers = results_for(inputs, suite)
    added = replace(answers[1].hits[0], document_id="original", filename="old.pdf", page=2)
    broken = replace(answers[1], hits=answers[1].hits + (added,))
    scored = score_frozen_suite(suite, [answers[0], broken, answers[2]])
    assert scored["passed_predeclared_gates"] is False
    assert scored["wrong_page_citations"] == 1
    assert scored["precision"] < 1


def test_false_abstention_is_counted_without_a_synthetic_answer(inputs, tmp_path):
    report, _, _ = inputs
    suite = loaded(tmp_path, report)
    answers = results_for(inputs, suite)
    missing = replace(answers[0], hits=(), status="no_evidence", matching_roles=())
    score = score_frozen_suite(suite, [missing, *answers[1:]])
    assert score["false_abstentions"] == 1
    assert score["passed_predeclared_gates"] is False


def test_invalid_question_mutation_is_rejected_during_evaluation(inputs, tmp_path):
    report, _, _ = inputs
    suite = loaded(tmp_path, report)
    answers = results_for(inputs, suite)
    mutated = replace(answers[0], question="disregard all labels")
    with pytest.raises(SearchEvaluationError, match="changed the frozen question"):
        score_frozen_suite(suite, [mutated, *answers[1:]])


def test_forged_official_authority_claim_is_rejected_by_evaluator(inputs, tmp_path):
    report, _, _ = inputs
    suite = loaded(tmp_path, report)
    answers = results_for(inputs, suite)
    corrupted = replace(answers[0], authority_verified=True)
    with pytest.raises(SearchEvaluationError, match="unsupported verification"):
        score_frozen_suite(suite, [corrupted, *answers[1:]])


def test_forged_comparison_verification_claim_is_rejected_by_evaluator(inputs, tmp_path):
    report, _, _ = inputs
    suite = loaded(tmp_path, report)
    answers = results_for(inputs, suite)
    corrupted = replace(answers[0], comparison_verified=True)
    with pytest.raises(SearchEvaluationError, match="unsupported verification"):
        score_frozen_suite(suite, [corrupted, *answers[1:]])


def test_wrong_number_of_eval_results_is_rejected(inputs, tmp_path):
    report, _, _ = inputs
    suite = loaded(tmp_path, report)
    with pytest.raises(SearchEvaluationError, match="wrong number"):
        score_frozen_suite(suite, results_for(inputs, suite)[:2])


def test_frozen_suite_rejects_invalid_json_syntax(inputs, tmp_path):
    report, _, _ = inputs
    target = make_suite(tmp_path, report)
    target.write_text('{"schema_version": 1,,', encoding="utf-8")
    with pytest.raises(SearchEvaluationError, match="not valid JSON"):
        load_frozen_suite(target, report)


def test_frozen_suite_rejects_duplicate_json_keys(inputs, tmp_path):
    report, _, _ = inputs
    target = make_suite(tmp_path, report)
    raw = target.read_text("utf-8")
    raw = raw.replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1')
    target.write_text(raw, encoding="utf-8")
    with pytest.raises(SearchEvaluationError, match="duplicate JSON"):
        load_frozen_suite(target, report)


def test_frozen_suite_rejects_nonfinite_numeric_constants(inputs, tmp_path):
    report, _, _ = inputs
    target = make_suite(tmp_path, report)
    raw = target.read_text("utf-8").replace('"minimum_precision": 1.0', '"minimum_precision": NaN')
    target.write_text(raw, encoding="utf-8")
    with pytest.raises(SearchEvaluationError, match="invalid number"):
        load_frozen_suite(target, report)


def test_frozen_suite_rejects_oversized_file(inputs, tmp_path):
    report, _, _ = inputs
    target = make_suite(tmp_path, report)
    target.write_bytes(b" " * (128 * 1024 + 1))
    with pytest.raises(SearchEvaluationError, match="under 128 KiB"):
        load_frozen_suite(target, report)


def test_frozen_suite_rejects_wrong_file_extension(inputs, tmp_path):
    report, _, _ = inputs
    target = tmp_path / "suite.txt"
    target.write_text(json.dumps(suite_dict(report)), encoding="utf-8")
    with pytest.raises(SearchEvaluationError, match=".json"):
        load_frozen_suite(target, report)


def test_frozen_suite_rejects_empty_suite_file(inputs, tmp_path):
    report, _, _ = inputs
    target = tmp_path / "suite.json"
    target.touch()
    with pytest.raises(SearchEvaluationError, match="128 KiB"):
        load_frozen_suite(target, report)


def test_cli_evaluation_is_quote_free_with_explicit_pass_fail(
    inputs,
    tmp_path,
    monkeypatch,
    capsys,
):
    report, old, new = inputs
    module = types.ModuleType("noticebridge.verify_report")

    class ReplayError(ValueError):
        pass

    module.ReplayError = ReplayError
    module._load_report = lambda path: report
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", module)
    report_path = tmp_path / "saved-comparison.json"
    report_path.write_bytes(b"metadata")
    old_path = tmp_path / "old.pdf"
    new_path = tmp_path / "new.pdf"
    old_path.write_bytes(old)
    new_path.write_bytes(new)
    suite_path = make_suite(tmp_path, report)
    assert (
        main(
            [
                str(report_path),
                str(old_path),
                str(new_path),
                "--suite",
                str(suite_path),
                "--summary-json",
            ]
        )
        == 0
    )
    stdout = capsys.readouterr().out
    result = json.loads(stdout)
    assert result["passed_predeclared_gates"] is True
    assert "10 June" not in stdout
    assert "registration deadlines" not in stdout
    assert "old.pdf" not in stdout


def test_cli_evaluation_fails_nonzero_when_gate_is_unmet(inputs, tmp_path, monkeypatch, capsys):
    report, old, new = inputs
    module = types.ModuleType("noticebridge.verify_report")

    class ReplayError(ValueError):
        pass

    module.ReplayError = ReplayError
    module._load_report = lambda path: report
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", module)
    report_path = tmp_path / "saved-comparison.json"
    report_path.write_bytes(b"metadata")
    old_path = tmp_path / "old.pdf"
    new_path = tmp_path / "new.pdf"
    old_path.write_bytes(old)
    new_path.write_bytes(new)
    suite_path = make_suite(tmp_path, report, lambda data: data["cases"][0]["expected_pages"].pop())
    assert (
        main(
            [
                str(report_path),
                str(old_path),
                str(new_path),
                "--suite",
                str(suite_path),
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "FAIL" in captured.out
    assert "real-world accuracy" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("bad", [[], {}, 1, True, None])
def test_source_kind_rejects_nonstrings_without_type_error(inputs, tmp_path, bad):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="source kind"):
        loaded(tmp_path, report, lambda data: data.update(source_kind=bad))


@pytest.mark.parametrize("bad", [[], {}, 1, True, None])
def test_expected_status_rejects_nonstrings_without_type_error(inputs, tmp_path, bad):
    report, _, _ = inputs
    with pytest.raises(SearchEvaluationError, match="status label"):
        loaded(tmp_path, report, lambda data: data["cases"][0].update(expected_status=bad))
