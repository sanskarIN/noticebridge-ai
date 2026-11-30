"""Private acceptance-plan/candidate lifecycle and no publication side effects."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from release_fixtures import corpus_with_pair, human_reviews

from noticebridge.release_gate_cli import main
from noticebridge.review_wire import private_read, private_write


def frozen_file(tmp_path):
    path = tmp_path / "source-corpus.json"
    private_write(path, corpus_with_pair().to_dict())
    return path


def workflow(tmp_path, capsys=None):
    corpus = frozen_file(tmp_path)
    plan = tmp_path / "acceptance-plan.json"
    candidate = tmp_path / "candidate-evidence.json"
    assert (
        main(
            [
                "plan",
                "--corpus",
                str(corpus),
                "--candidate",
                "offline-build-2026",
                "--output",
                str(plan),
            ]
        )
        == 0
    )
    assert (
        main(
            ["candidate", "--corpus", str(corpus), "--plan", str(plan), "--output", str(candidate)]
        )
        == 0
    )
    if capsys:
        capsys.readouterr()
    return corpus, plan, candidate


def test_create_plan_and_blank_candidate_file(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    assert plan.is_file()
    assert candidate.is_file()
    raw = private_read(candidate)
    assert raw["ci_jobs"]["linux_backend"] == "not_run"
    assert raw["manual_windows_smoke"] is False
    assert raw["engineer_release_approved"] is False
    assert private_read(plan)["approved_for_release"] is False


def test_validate_plan_and_candidate_with_cli(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    assert main(["check-plan", "--corpus", str(corpus), "--plan", str(plan)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["predeclared"] is True
    assert result["release_approved"] is False
    assert (
        main(
            [
                "check-candidate",
                "--corpus",
                str(corpus),
                "--plan",
                str(plan),
                "--candidate",
                str(candidate),
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["reported_ci_passes"] == 0
    assert summary["ci_statuses_independently_verified"] is False


def test_assessment_with_no_human_labels_fails_required_gates(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    output = tmp_path / "assessment.json"
    assert (
        main(
            [
                "assess",
                "--corpus",
                str(corpus),
                "--plan",
                str(plan),
                "--candidate",
                str(candidate),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["command"] == "assess"
    assert summary["engineering_gates_passed"] is False
    assert "minimum_reviewed_cases" in summary["failed_gates"]
    assert summary["release_approved"] is False
    assert private_read(output)["release_approved"] is False


def test_real_reconciliation_is_imported_and_scored_without_quotations(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    human = tmp_path / "review.json"
    private_write(human, human_reviews())
    output = tmp_path / "assessment.json"
    assert (
        main(
            [
                "assess",
                "--corpus",
                str(corpus),
                "--plan",
                str(plan),
                "--candidate",
                str(candidate),
                "--review",
                str(human),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    result = private_read(output)
    summary = json.loads(capsys.readouterr().out)
    assert summary["evaluated_review_batches"] == 1
    assert summary["human_review_cases"] == 5
    assert result["pair_metrics"]["true_positive"] == 1
    assert "Present the admission ticket" not in json.dumps(result)


def test_cannot_replace_plan_after_it_is_written(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    original = plan.read_bytes()
    assert (
        main(["plan", "--corpus", str(corpus), "--candidate", "different", "--output", str(plan)])
        == 1
    )
    assert plan.read_bytes() == original


def test_cannot_replace_candidate_with_new_defaults(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    original = candidate.read_bytes()
    assert (
        main(
            ["candidate", "--corpus", str(corpus), "--plan", str(plan), "--output", str(candidate)]
        )
        == 1
    )
    assert candidate.read_bytes() == original


def test_cannot_replace_existing_assessment_file(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    output = tmp_path / "assessment.json"
    args = [
        "assess",
        "--corpus",
        str(corpus),
        "--plan",
        str(plan),
        "--candidate",
        str(candidate),
        "--output",
        str(output),
    ]
    assert main(args) == 0
    original = output.read_bytes()
    assert main(args) == 1
    assert output.read_bytes() == original


def test_imported_candidate_cannot_claim_automatic_release_approval(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    raw = private_read(candidate)
    raw["engineer_release_approved"] = True
    candidate.unlink()
    private_write(candidate, raw)
    assert (
        main(
            [
                "check-candidate",
                "--corpus",
                str(corpus),
                "--plan",
                str(plan),
                "--candidate",
                str(candidate),
            ]
        )
        == 1
    )
    assert "release" in capsys.readouterr().err.lower()


def test_mismatched_plan_cannot_be_assessed(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    raw = private_read(candidate)
    raw["plan_sha256"] = "a" * 64
    candidate.unlink()
    private_write(candidate, raw)
    output = tmp_path / "assessment.json"
    assert (
        main(
            [
                "assess",
                "--corpus",
                str(corpus),
                "--plan",
                str(plan),
                "--candidate",
                str(candidate),
                "--output",
                str(output),
            ]
        )
        == 1
    )
    assert not output.exists()


def test_mismatched_review_fingerprints_cannot_be_scored(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    report = human_reviews()
    report["source_fingerprints"]["original"] = "a" * 64
    human = tmp_path / "review.json"
    private_write(human, report)
    output = tmp_path / "assessment.json"
    assert (
        main(
            [
                "assess",
                "--corpus",
                str(corpus),
                "--plan",
                str(plan),
                "--candidate",
                str(candidate),
                "--review",
                str(human),
                "--output",
                str(output),
            ]
        )
        == 1
    )
    assert not output.exists()


def test_duplicate_review_files_are_rejected_before_scoring(tmp_path, capsys):
    corpus, plan, candidate = workflow(tmp_path, capsys)
    human = tmp_path / "review.json"
    private_write(human, human_reviews())
    output = tmp_path / "result.json"
    assert (
        main(
            [
                "assess",
                "--corpus",
                str(corpus),
                "--plan",
                str(plan),
                "--candidate",
                str(candidate),
                "--review",
                str(human),
                "--review",
                str(human),
                "--output",
                str(output),
            ]
        )
        == 1
    )
    assert not output.exists()


def test_invalid_json_source_snapshot_rejected_before_outputs(tmp_path, capsys):
    corpus = tmp_path / "broken.json"
    corpus.write_text("NOT JSON", encoding="utf-8")
    target = tmp_path / "plan.json"
    assert (
        main(["plan", "--corpus", str(corpus), "--candidate", "run", "--output", str(target)]) == 1
    )
    assert not target.exists()


def test_no_cli_action_automatically_writes_remote_repository(tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("Release gate commands must not call remote web APIs")

    monkeypatch.setattr("socket.create_connection", no_network)
    corpus, plan, candidate = workflow(tmp_path)
    assert main(["check-plan", "--corpus", str(corpus), "--plan", str(plan)]) == 0


@pytest.mark.parametrize(
    "command", ["plan", "candidate", "check-plan", "check-candidate", "assess"]
)
def test_command_must_include_explicit_source_inputs(command):
    with pytest.raises(SystemExit) as exc:
        main([command])
    assert exc.value.code == 2


def test_subprocess_plan_generates_private_json_without_remote_action(tmp_path):
    corpus = frozen_file(tmp_path)
    plan = tmp_path / "plan.json"
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.release_gate_cli",
            "plan",
            "--corpus",
            str(corpus),
            "--candidate",
            "self-attested-run",
            "--output",
            str(plan),
        ],
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert run.returncode == 0
    assert run.stderr == ""
    assert json.loads(run.stdout)["release_approved"] is False
    assert private_read(plan)["approved_for_release"] is False


def test_subprocess_invalid_corpus_is_redacted_error(tmp_path):
    target = tmp_path / "empty.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.release_gate_cli",
            "plan",
            "--corpus",
            str(target),
            "--candidate",
            "a",
            "--output",
            str(tmp_path / "plan.json"),
        ],
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 1
    assert "Release gate failed" in result.stderr
    assert "Application deadline" not in result.stderr
