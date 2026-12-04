"""Complete local paired-review routing CLI smoke and negative tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge.review_packets import blank_submission
from noticebridge.review_rounds import ReviewRoundsError
from noticebridge.review_rounds_cli import ReviewRoundsCliError, command, main
from noticebridge.review_wire import canonical_bytes

FIXTURE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


def _call(*args):
    return main([str(item) for item in args])


@pytest.fixture
def workspace(tmp_path):
    packet = tmp_path / "packet.json"
    packet.write_bytes(FIXTURE.read_bytes())
    plan = tmp_path / "plan.json"
    return packet, plan, tmp_path


def prepare(workspace, *, max_cases=2):
    packet, plan, root = workspace
    assert (
        _call(
            "plan",
            "--packet",
            packet,
            "--reviewer",
            "Reviewer_001",
            "--reviewer",
            "Reviewer_002",
            "--reviewer",
            "Reviewer_003",
            "--max-cases",
            max_cases,
            "--output",
            plan,
        )
        == 0
    )
    batches = json.loads(plan.read_text())["rounds"]
    directory = root / "rounds"
    directory.mkdir()
    for batch in batches:
        target = directory / (batch["round_id"] + ".json")
        assert (
            _call(
                "packet",
                "--packet",
                packet,
                "--plan",
                plan,
                "--round",
                batch["round_id"],
                "--output",
                target,
            )
            == 0
        )
    return packet, plan, root, directory, batches


def review_pair(batch, pseudonyms):
    forms = [blank_submission(batch, reviewer) for reviewer in pseudonyms]
    for form in forms:
        for row in form["decisions"]:
            item = next(c for c in batch["cases"] if c["case_id"] == row["case_id"])
            both = len({r["role"] for r in item["source_references"]}) == 2
            row["relation"] = "same_requirement" if both else "insufficient_context"
            row["change_kind"] = "none" if both else "unknown"
            row["inspection"] = "both_pages_checked" if both else "partially_checked"
        form["independence_attested"] = True
    return forms


def test_plan_and_round_packets_created_with_no_overwrite(workspace):
    _, plan, _, directory, batches = prepare(workspace)
    assert len(batches) == 3
    assert all((directory / (row["round_id"] + ".json")).exists() for row in batches)
    saved = plan.read_bytes()
    assert (
        _call(
            "plan",
            "--packet",
            workspace[0],
            "--reviewer",
            "Reviewer_001",
            "--reviewer",
            "Reviewer_002",
            "--output",
            plan,
        )
        == 1
    )
    assert plan.read_bytes() == saved


def test_cli_plan_summary_omits_private_source_quotes(workspace, capsys):
    prepare(workspace)
    output = capsys.readouterr().out
    assert "Application deadline" not in output
    assert "hall ticket" not in output
    assert "Confirmed" not in output
    assert "source_authority_verified" in output


def test_cli_verifies_all_round_files(workspace):
    packet, plan, _, directory, batches = prepare(workspace)
    result = command(
        ["verify", "--packet", str(packet), "--plan", str(plan), "--rounds-dir", str(directory)]
    )
    assert result["blinded_round_packets_verified"] == len(batches)
    assert result["release_approved"] is False


def test_cli_assessment_can_report_unreviewed_batches(workspace):
    packet, plan, root, directory, batches = prepare(workspace)
    reviews = root / "reviews"
    reviews.mkdir()
    outcome = root / "assessment.json"
    result = command(
        [
            "assess",
            "--packet",
            str(packet),
            "--plan",
            str(plan),
            "--rounds-dir",
            str(directory),
            "--reviews-dir",
            str(reviews),
            "--output",
            str(outcome),
        ]
    )
    assert result["completed_round_count"] == 0
    assert result["unreviewed_round_count"] == len(batches)
    assert result["all_rounds_completed"] is False
    assert json.loads(outcome.read_text())["release_approved"] is False


def test_cli_assessment_reports_fully_collected_human_review_forms(workspace):
    packet, plan, root, directory, batches = prepare(workspace)
    reviews = root / "reviews"
    reviews.mkdir()
    for entry in batches:
        batch = json.loads((directory / (entry["round_id"] + ".json")).read_text())
        pair = review_pair(batch, entry["assigned_reviewer_pseudonyms"])
        for role, submission in zip(("first", "second"), pair, strict=True):
            (reviews / (entry["round_id"] + f"-{role}.json")).write_bytes(
                canonical_bytes(submission) + b"\n"
            )
    target = root / "assessment.json"
    result = command(
        [
            "assess",
            "--packet",
            str(packet),
            "--plan",
            str(plan),
            "--rounds-dir",
            str(directory),
            "--reviews-dir",
            str(reviews),
            "--output",
            str(target),
        ]
    )
    assert result["all_rounds_completed"] is True
    assert result["completed_case_count"] == 5
    assert result["release_approved"] is False
    assert json.loads(target.read_text())["cases_with_recorded_label_agreement"] == 5


def test_missing_review_form_does_not_count_as_two_completed_reviews(workspace):
    packet, plan, root, directory, batches = prepare(workspace)
    reviews = root / "reviews"
    reviews.mkdir()
    first = batches[0]
    source = json.loads((directory / (first["round_id"] + ".json")).read_text())
    form = review_pair(source, first["assigned_reviewer_pseudonyms"])[0]
    (reviews / (first["round_id"] + "-first.json")).write_bytes(canonical_bytes(form))
    outcome = root / "assessment.json"
    result = command(
        [
            "assess",
            "--packet",
            str(packet),
            "--plan",
            str(plan),
            "--rounds-dir",
            str(directory),
            "--reviews-dir",
            str(reviews),
            "--output",
            str(outcome),
        ]
    )
    assert result["completed_case_count"] == 0
    assert result["all_rounds_completed"] is False


def test_changes_to_round_packet_are_detected_before_assessment(workspace):
    packet, plan, root, directory, batches = prepare(workspace)
    path = directory / (batches[0]["round_id"] + ".json")
    invalid = json.loads(path.read_text())
    invalid["source_fingerprints"]["original"] = "0" * 64
    path.write_bytes(canonical_bytes(invalid))
    with pytest.raises((ReviewRoundsCliError, ValueError)):
        command(
            ["verify", "--packet", str(packet), "--plan", str(plan), "--rounds-dir", str(directory)]
        )


def test_bad_requested_round_does_not_write_anything(workspace):
    packet, plan, root, _, _ = prepare(workspace)
    destination = root / "missing.json"
    with pytest.raises(ReviewRoundsCliError, match="does not exist"):
        command(
            [
                "packet",
                "--packet",
                str(packet),
                "--plan",
                str(plan),
                "--round",
                "round-9999",
                "--output",
                str(destination),
            ]
        )
    assert not destination.exists()


def test_wrong_review_pseudonym_rejected_before_export(workspace):
    packet, plan, root, directory, batches = prepare(workspace)
    reviews = root / "reviews"
    reviews.mkdir()
    first = batches[0]
    source = json.loads((directory / (first["round_id"] + ".json")).read_text())
    wrong = review_pair(source, ["Reviewer_999", "Reviewer_998"])
    for side, submission in zip(("first", "second"), wrong, strict=True):
        (reviews / (first["round_id"] + f"-{side}.json")).write_bytes(canonical_bytes(submission))
    with pytest.raises((ReviewRoundsCliError, ReviewRoundsError)):
        command(
            [
                "assess",
                "--packet",
                str(packet),
                "--plan",
                str(plan),
                "--rounds-dir",
                str(directory),
                "--reviews-dir",
                str(reviews),
                "--output",
                str(root / "failed.json"),
            ]
        )
    assert not (root / "failed.json").exists()


def test_cli_subprocess_runs_without_network_or_source_echo(workspace):
    packet, plan, _ = workspace
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.review_rounds_cli",
            "plan",
            "--packet",
            str(packet),
            "--reviewer",
            "Reviewer_001",
            "--reviewer",
            "Reviewer_002",
            "--output",
            str(plan),
        ],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["reviews_required_per_case"] == 2
    assert "Application deadline" not in result.stdout
    assert not result.stderr


@pytest.mark.skipif(os.name == "nt", reason="POSIX file symlink behavior")
def test_source_packet_symlink_is_not_modified(workspace):
    packet, plan, root = workspace
    link = root / "symlink.json"
    link.symlink_to(packet)
    assert (
        _call(
            "plan",
            "--packet",
            link,
            "--reviewer",
            "Reviewer_001",
            "--reviewer",
            "Reviewer_002",
            "--output",
            plan,
        )
        == 1
    )
    assert not plan.exists()
    assert packet.read_bytes() == FIXTURE.read_bytes()
