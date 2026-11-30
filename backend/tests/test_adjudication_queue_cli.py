"""No-clobber independent adjudication shell workflow with blind source separation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge.adjudication_queue import AdjudicationQueueError
from noticebridge.adjudication_queue_cli import (
    AdjudicationCliError,
    finalize,
    main,
    prepare,
    verify,
)
from noticebridge.review_packets import blank_submission, validate_packet
from noticebridge.review_wire import canonical_digest, private_read

FIXTURE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


def review(root, reviewer, *, disagree=False):
    form = blank_submission(root, reviewer)
    for index, (case, decision) in enumerate(zip(root["cases"], form["decisions"], strict=True)):
        paired = len({ref["role"] for ref in case["source_references"]}) == 2
        if index == 0 and disagree and paired:
            relation, kind, inspected = "material_change", "deadline", "both_pages_checked"
        else:
            relation = "same_requirement" if paired else "insufficient_context"
            kind = "none" if paired else "unknown"
            inspected = "both_pages_checked" if paired else "partially_checked"
        decision.update(
            relation=relation,
            change_kind=kind,
            inspection=inspected,
            note="Read all displayed source evidence",
        )
    form["independence_attested"] = True
    return form


@pytest.fixture
def files(tmp_path):
    root = validate_packet(json.loads(FIXTURE.read_text()))
    names = {
        "packet": tmp_path / "packet.json",
        "first": tmp_path / "first.json",
        "second": tmp_path / "second.json",
    }
    values = {
        "packet": root,
        "first": review(root, "Reviewer_001"),
        "second": review(root, "Reviewer_002", disagree=True),
    }
    for label, path in names.items():
        path.write_text(json.dumps(values[label]))
    return names


def options(files, tmp_path):
    return dict(
        packet_path=files["packet"],
        first_path=files["first"],
        second_path=files["second"],
        queue_output=tmp_path / "queue.json",
        blind_output=tmp_path / "blind.json",
        coordinator_output=tmp_path / "coordinator.json",
        adjudicator="Adjudicator_003",
    )


@pytest.fixture
def prepared(files, tmp_path):
    args = options(files, tmp_path)
    summary = prepare(**args)
    assert summary["unresolved_cases"] >= 1
    return args


def third_form(prepared, tmp_path, *, attested=True):
    blind = private_read(prepared["blind_output"])
    form = review(blind, "Adjudicator_003")
    form["independence_attested"] = attested
    target = tmp_path / "third.json"
    target.write_text(json.dumps(form))
    return target


def finalize_args(prepared, third, tmp_path):
    return dict(
        packet_path=prepared["packet_path"],
        first_path=prepared["first_path"],
        second_path=prepared["second_path"],
        queue_path=prepared["queue_output"],
        blind_path=prepared["blind_output"],
        coordinator_path=prepared["coordinator_output"],
        third_path=third,
        adjudication_output=tmp_path / "adjudication.json",
        reconciliation_output=tmp_path / "reconciliation.json",
    )


def test_prepare_creates_three_distinct_private_files(prepared):
    for name in ["queue_output", "blind_output", "coordinator_output"]:
        assert prepared[name].exists()
        if os.name == "posix":
            assert prepared[name].stat().st_mode & 0o777 == 0o600


def test_coordinator_labels_are_not_in_third_review_packet(prepared):
    blind = prepared["blind_output"].read_text()
    key = prepared["coordinator_output"].read_text()
    assert "machine_status" not in blind
    assert "first_relation" not in blind
    assert "Reviewer_001" not in blind
    assert "first_relation" in key
    assert "private_coordinator_only" in key


def test_status_works_without_third_review(prepared):
    report = verify(
        prepared["packet_path"],
        prepared["first_path"],
        prepared["second_path"],
        queue_path=prepared["queue_output"],
        blind_path=prepared["blind_output"],
        coordinator_path=prepared["coordinator_output"],
    )
    assert report["answered_cases"] == 0
    assert report["completed_review"] is False
    assert report["release_approved"] is False


def test_status_accepts_submitted_third_review(prepared, tmp_path):
    third = third_form(prepared, tmp_path)
    report = verify(
        prepared["packet_path"],
        prepared["first_path"],
        prepared["second_path"],
        queue_path=prepared["queue_output"],
        blind_path=prepared["blind_output"],
        coordinator_path=prepared["coordinator_output"],
        third_path=third,
    )
    assert report["completed_review"] is True
    assert report["answered_cases"] == report["required_cases"]


def test_finalization_exports_independent_adjudication(prepared, tmp_path):
    third = third_form(prepared, tmp_path)
    args = finalize_args(prepared, third, tmp_path)
    result = finalize(**args)
    assert result["adjudicated_cases"] >= 1
    assert result["release_approved"] is False
    assert result["source_authority_verified"] is False
    official = private_read(args["adjudication_output"])
    assert official["independence_attested"] is True
    assert official["method"] == "independent_manual_pdf_inspection"
    assert canonical_digest(official) == result["adjudication_sha256"]


def test_export_never_overwrites_existing_review(prepared, tmp_path):
    third = third_form(prepared, tmp_path)
    args = finalize_args(prepared, third, tmp_path)
    args["adjudication_output"].write_text("KEEP ME")
    with pytest.raises(AdjudicationCliError):
        finalize(**args)
    assert args["adjudication_output"].read_text() == "KEEP ME"
    assert not args["reconciliation_output"].exists()


def test_no_partial_outputs_when_second_target_exists(prepared, tmp_path):
    third = third_form(prepared, tmp_path)
    args = finalize_args(prepared, third, tmp_path)
    args["reconciliation_output"].write_text("DO NOT DELETE")
    with pytest.raises(AdjudicationCliError):
        finalize(**args)
    assert not args["adjudication_output"].exists()
    assert args["reconciliation_output"].read_text() == "DO NOT DELETE"


def test_premade_queues_cannot_be_replaced(files, tmp_path):
    args = options(files, tmp_path)
    args["blind_output"].write_text("BEFORE")
    with pytest.raises(AdjudicationCliError):
        prepare(**args)
    assert args["blind_output"].read_text() == "BEFORE"
    assert not args["queue_output"].exists()
    assert not args["coordinator_output"].exists()


def test_initial_incomplete_review_is_blocked(files, tmp_path):
    original = json.loads(files["first"].read_text())
    original["independence_attested"] = False
    files["first"].write_text(json.dumps(original))
    with pytest.raises(AdjudicationCliError):
        prepare(**options(files, tmp_path))


def test_unattested_third_review_cannot_publish_outputs(prepared, tmp_path):
    third = third_form(prepared, tmp_path, attested=False)
    args = finalize_args(prepared, third, tmp_path)
    with pytest.raises(AdjudicationQueueError):
        finalize(**args)
    assert not args["adjudication_output"].exists()


def test_reviewer_vote_tamper_after_queue_freeze_detected(prepared, tmp_path):
    second = json.loads(prepared["second_path"].read_text())
    for row in second["decisions"]:
        if row["relation"] == "same_requirement":
            row.update(
                relation="material_change", change_kind="fee", inspection="both_pages_checked"
            )
            break
    prepared["second_path"].write_text(json.dumps(second))
    with pytest.raises(AdjudicationQueueError):
        verify(
            prepared["packet_path"],
            prepared["first_path"],
            prepared["second_path"],
            queue_path=prepared["queue_output"],
            blind_path=prepared["blind_output"],
            coordinator_path=prepared["coordinator_output"],
        )


def test_cli_prepare_uses_quote_free_stdout(files, tmp_path, capsys):
    args = options(files, tmp_path)
    command = [
        "prepare",
        "--packet",
        str(args["packet_path"]),
        "--first",
        str(args["first_path"]),
        "--second",
        str(args["second_path"]),
        "--adjudicator",
        args["adjudicator"],
        "--queue",
        str(args["queue_output"]),
        "--blinded",
        str(args["blind_output"]),
        "--coordinator",
        str(args["coordinator_output"]),
    ]
    assert main(command) == 0
    captured = capsys.readouterr()
    assert "source_references" not in captured.out
    assert "Reviewer_001" not in captured.out
    assert json.loads(captured.out)["unresolved_cases"] >= 1


def test_cli_finalization_subprocess(prepared, tmp_path):
    third = third_form(prepared, tmp_path)
    args = finalize_args(prepared, third, tmp_path)
    command = [
        sys.executable,
        "-m",
        "noticebridge.adjudication_queue_cli",
        "finalize",
        "--packet",
        str(args["packet_path"]),
        "--first",
        str(args["first_path"]),
        "--second",
        str(args["second_path"]),
        "--queue",
        str(args["queue_path"]),
        "--blinded",
        str(args["blind_path"]),
        "--coordinator",
        str(args["coordinator_path"]),
        "--third",
        str(args["third_path"]),
        "--adjudication",
        str(args["adjudication_output"]),
        "--reconciliation",
        str(args["reconciliation_output"]),
    ]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["release_approved"] is False
    assert args["adjudication_output"].exists()
    assert args["reconciliation_output"].exists()


def test_cli_verify_unfinished_source_returns_nonzero(files, tmp_path, capsys):
    root = json.loads(files["packet"].read_text())
    root["source_fingerprints"]["original"] = "q" * 64
    files["packet"].write_text(json.dumps(root))
    args = options(files, tmp_path)
    command = [
        "prepare",
        "--packet",
        str(args["packet_path"]),
        "--first",
        str(args["first_path"]),
        "--second",
        str(args["second_path"]),
        "--adjudicator",
        args["adjudicator"],
        "--queue",
        str(args["queue_output"]),
        "--blinded",
        str(args["blind_output"]),
        "--coordinator",
        str(args["coordinator_output"]),
    ]
    assert main(command) == 1
    assert "failed" in capsys.readouterr().err


@pytest.mark.parametrize("alias", ["Reviewer_001", "Reviewer_002", "bad name"])
def test_cli_rejects_invalid_third_review_alias(files, tmp_path, alias):
    args = options(files, tmp_path)
    args["adjudicator"] = alias
    with pytest.raises(AdjudicationQueueError):
        prepare(**args)
