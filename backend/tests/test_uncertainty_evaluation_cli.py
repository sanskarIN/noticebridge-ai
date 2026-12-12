"""Private CLI: frozen plan lifecycle, exact replay and quote-free terminal I/O."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

import pytest

from noticebridge import uncertainty_evaluation_cli as cli
from noticebridge.review_wire import canonical_bytes
from noticebridge.uncertainty_evaluation import default_thresholds

BASE = Path(__file__).resolve().parents[2]
FIXTURE = BASE / "devtools/uncertainty"


@pytest.fixture
def inputs(tmp_path):
    dataset = tmp_path / "data.json"
    data = json.loads((FIXTURE / "synthetic-data.json").read_text())
    dataset.write_bytes(canonical_bytes(data) + b"\n")
    return {"data": dataset, "value": data, "dir": tmp_path}


def plan(inputs, *, name="plan.json") -> Path:
    target = inputs["dir"] / name
    assert cli.main(["plan", "--dataset", str(inputs["data"]), "--output", str(target)]) == 0
    return target


def score(inputs, recorded_plan: Path, *, name="results.json") -> Path:
    target = inputs["dir"] / name
    assert (
        cli.main(
            [
                "assess",
                "--dataset",
                str(inputs["data"]),
                "--plan",
                str(recorded_plan),
                "--output",
                str(target),
            ]
        )
        == 0
    )
    return target


def test_plan_assess_verify_summary_round_trip(inputs, capsys):
    frozen = plan(inputs)
    computed = score(inputs, frozen)
    output = json.loads(computed.read_text())
    assert output["kind"] == "noticebridge-private-uncertainty-assessment"
    assert output["heldout_cases"] == 36
    assert output["release_approved"] is False
    assert (
        cli.main(
            [
                "verify",
                "--dataset",
                str(inputs["data"]),
                "--plan",
                str(frozen),
                "--assessment",
                str(computed),
            ]
        )
        == 0
    )
    assert (
        cli.main(
            ["summary", "--dataset", str(inputs["data"]), "--plan", str(frozen), "--summary-json"]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert summary["heldout_cases"] == 36
    assert summary["release_approved"] is False


def test_default_plan_policy_is_exactly_explicit_guardrails(inputs):
    frozen = plan(inputs)
    policy = json.loads(frozen.read_text())
    assert policy["thresholds"] == asdict(default_thresholds())
    assert policy["operator_predeclared"] is True
    assert policy["release_approved"] is False


def test_plan_accepts_only_complete_user_thresholds(inputs):
    thresholds = inputs["dir"] / "thresholds.json"
    expected = asdict(default_thresholds())
    expected["min_heldout_cases"] = 10
    thresholds.write_bytes(canonical_bytes(expected))
    target = inputs["dir"] / "custom-plan.json"
    assert (
        cli.main(
            [
                "plan",
                "--dataset",
                str(inputs["data"]),
                "--thresholds",
                str(thresholds),
                "--output",
                str(target),
            ]
        )
        == 0
    )
    assert json.loads(target.read_text())["thresholds"] == expected


def test_partial_threshold_policy_rejected(inputs, capsys):
    thresholds = inputs["dir"] / "thresholds.json"
    thresholds.write_text('{"min_heldout_cases":10}')
    assert (
        cli.main(
            [
                "plan",
                "--dataset",
                str(inputs["data"]),
                "--thresholds",
                str(thresholds),
                "--output",
                str(inputs["dir"] / "plan.json"),
            ]
        )
        == 1
    )
    assert "inconsistent" in capsys.readouterr().err


def test_duplicate_destination_not_overwritten(inputs, capsys):
    path = inputs["dir"] / "plan.json"
    path.write_text("DO NOT OVERWRITE")
    assert cli.main(["plan", "--dataset", str(inputs["data"]), "--output", str(path)]) == 1
    assert path.read_text() == "DO NOT OVERWRITE"
    assert "private" in capsys.readouterr().err


def test_saved_assessment_not_overwritten(inputs, capsys):
    frozen = plan(inputs)
    output = score(inputs, frozen)
    contents = output.read_bytes()
    assert (
        cli.main(
            [
                "assess",
                "--dataset",
                str(inputs["data"]),
                "--plan",
                str(frozen),
                "--output",
                str(output),
            ]
        )
        == 1
    )
    assert output.read_bytes() == contents
    assert "private" in capsys.readouterr().err


def test_fingerprint_bound_plan_rejects_modified_dataset(inputs, capsys):
    frozen = plan(inputs)
    data = inputs["value"]
    data["rows"][7]["machine_result"] = "confirmed_change"
    inputs["data"].write_bytes(canonical_bytes(data))
    assert cli.main(["summary", "--dataset", str(inputs["data"]), "--plan", str(frozen)]) == 1
    assert "inconsistent" in capsys.readouterr().err


def test_replay_rejects_edited_precision(inputs):
    frozen = plan(inputs)
    result = score(inputs, frozen)
    data = json.loads(result.read_text())
    data["micro"]["confirmed_precision"]["point"] = 0.75
    result.write_bytes(canonical_bytes(data))
    assert (
        cli.main(
            [
                "verify",
                "--dataset",
                str(inputs["data"]),
                "--plan",
                str(frozen),
                "--assessment",
                str(result),
            ]
        )
        == 1
    )


def test_replay_rejects_extra_claim_fields(inputs):
    frozen = plan(inputs)
    result = score(inputs, frozen)
    record = json.loads(result.read_text())
    record["issuer_is_official"] = True
    result.write_bytes(canonical_bytes(record))
    assert (
        cli.main(
            [
                "verify",
                "--dataset",
                str(inputs["data"]),
                "--plan",
                str(frozen),
                "--assessment",
                str(result),
            ]
        )
        == 1
    )


def test_json_summary_is_quote_free(inputs, capsys):
    frozen = plan(inputs)
    assert cli.main(["summary", "--dataset", str(inputs["data"]), "--plan", str(frozen)]) == 0
    printed = capsys.readouterr().out.splitlines()[-1]
    summary = json.loads(printed)
    assert "original_sha256" not in printed
    assert "revised_sha256" not in printed
    assert "human_result" not in printed
    assert "case_id" not in printed
    assert "ocr_involved" not in printed
    assert summary["failed_gates"]


def test_text_console_does_not_print_source_identifiers(inputs, capsys):
    frozen = plan(inputs)
    score(inputs, frozen)
    text = capsys.readouterr().out
    assert "Held-out cases:" in text
    assert "not verified" in text.lower()
    assert inputs["value"]["rows"][0]["case_id"] not in text
    assert inputs["value"]["rows"][0]["original_sha256"] not in text


@pytest.mark.parametrize(
    ("text", "description"),
    [
        ("{}", "incomplete"),
        ("[]", "array"),
        ("null", "null"),
        ('{"kind":"one","kind":"two"}', "duplicate fields"),
        ('{"number":NaN}', "non-finite constant"),
        ('{"number":1e999}', "non-finite exponent"),
        ("not JSON", "malformed"),
        ("", "empty"),
    ],
)
def test_invalid_dataset_input_fails_without_traceback(inputs, capsys, text, description):
    inputs["data"].write_text(text)
    assert (
        cli.main(
            ["plan", "--dataset", str(inputs["data"]), "--output", str(inputs["dir"] / "plan.json")]
        )
        == 1
    )
    errors = capsys.readouterr().err
    assert "evaluation failed" in errors.lower(), description
    assert "traceback" not in errors.lower()


def test_symlink_dataset_not_followed(inputs, capsys):
    if not hasattr(os, "symlink"):
        pytest.skip("Symbolic links are unsupported")
    alias = inputs["dir"] / "link.json"
    alias.symlink_to(inputs["data"])
    assert (
        cli.main(["plan", "--dataset", str(alias), "--output", str(inputs["dir"] / "plan.json")])
        == 1
    )
    assert "could not be safely imported" in capsys.readouterr().err


def test_output_has_private_mode_on_posix(inputs):
    frozen = plan(inputs)
    if os.name == "posix":
        assert frozen.stat().st_mode & 0o777 == 0o600


def test_python_module_subprocess_does_not_need_network_or_model(inputs):
    target = inputs["dir"] / "frozen.json"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BASE / "backend")
    env["HTTP_PROXY"] = "http://127.0.0.1:0"
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.uncertainty_evaluation_cli",
            "plan",
            "--dataset",
            str(inputs["data"]),
            "--output",
            str(target),
        ],
        text=True,
        capture_output=True,
        timeout=30,
        env=env,
    )
    assert run.returncode == 0, run.stderr
    assert target.is_file()
    assert "traceback" not in run.stderr.lower()
    assert "source" not in run.stdout.lower()


def test_declared_threshold_summary_cannot_prove_prior_chronology(inputs, capsys):
    assert (
        cli.main(
            [
                "plan",
                "--dataset",
                str(inputs["data"]),
                "--output",
                str(inputs["dir"] / "plan.json"),
                "--summary-json",
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["operator_predeclared"] is True
    assert result["chronological_predeclaration_independently_proven"] is False
    assert result["release_approved"] is False


def test_plan_cannot_be_used_for_another_source_cohort(inputs):
    frozen = plan(inputs)
    data = deepcopy(inputs["value"])
    data["split_sha256"] = "a" * 64
    inputs["data"].write_bytes(canonical_bytes(data))
    assert cli.main(["summary", "--dataset", str(inputs["data"]), "--plan", str(frozen)]) == 1


def test_operator_note_is_bounded_without_echoing_private_words(inputs, capsys):
    words = "A PRIVATE REVIEWER COMMENT SHOULD NOT BE SHOWN "
    assert (
        cli.main(
            [
                "plan",
                "--dataset",
                str(inputs["data"]),
                "--note",
                words * 20,
                "--output",
                str(inputs["dir"] / "plan.json"),
            ]
        )
        == 1
    )
    assert words not in capsys.readouterr().err
