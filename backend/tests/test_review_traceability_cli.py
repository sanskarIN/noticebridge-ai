"""Private traceability CLI verifies the exact blinded human source chain."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge.review_packets import blank_submission, validate_packet
from noticebridge.review_rounds import make_rounds
from noticebridge.review_traceability import TraceabilityError
from noticebridge.review_traceability_cli import (
    TraceabilityCliError,
    build,
    main,
    verify,
)
from noticebridge.review_wire import canonical_bytes, canonical_digest, private_read

SOURCE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


def write(path, value):
    path.write_bytes(canonical_bytes(value) + b"\n")
    return path


def human(packet, person):
    form = blank_submission(packet, person)
    for case, item in zip(packet["cases"], form["decisions"], strict=True):
        paired = len({ref["role"] for ref in case["source_references"]}) == 2
        item.update(
            relation="same_requirement" if paired else "insufficient_context",
            change_kind="none" if paired else "unknown",
            inspection="both_pages_checked" if paired else "partially_checked",
            note="Inspected both source documents",
        )
    form["independence_attested"] = True
    return form


@pytest.fixture
def layout(tmp_path):
    root = validate_packet(json.loads(SOURCE.read_text()))
    plan, rounds = make_rounds(root, ["Reviewer_A", "Reviewer_B", "Reviewer_C"], max_cases=2)
    rootfile = write(tmp_path / "packet.json", root)
    planfile = write(tmp_path / "plan.json", plan)
    roundsdir = tmp_path / "rounds"
    reviewsdir = tmp_path / "reviews"
    roundsdir.mkdir()
    reviewsdir.mkdir()
    for row, packet in zip(plan["rounds"], rounds, strict=True):
        name = row["round_id"]
        write(roundsdir / (name + ".json"), packet)
        write(
            reviewsdir / (name + "-first.json"),
            human(packet, row["assigned_reviewer_pseudonyms"][0]),
        )
        write(
            reviewsdir / (name + "-second.json"),
            human(packet, row["assigned_reviewer_pseudonyms"][1]),
        )
    index = tmp_path / "trace.json"
    return {
        "packet_file": rootfile,
        "plan_file": planfile,
        "rounds_dir": roundsdir,
        "reviews_dir": reviewsdir,
        "output": index,
        "root": root,
        "plan": plan,
    }


def options(layout):
    return {
        key: value
        for key, value in layout.items()
        if key in ("packet_file", "plan_file", "rounds_dir", "reviews_dir", "output")
    }


def machine_key(root):
    return {
        "kind": "noticebridge-review-coordinator-key",
        "schema_version": 1,
        "source_fingerprints": root["source_fingerprints"],
        "authority_verified": False,
        "packet_sha256": canonical_digest(root),
        "batch_key": root["batch_key"],
        "scope": root["scope"],
        "private_coordinator_key": True,
        "mapping": [
            {
                "case_id": case["case_id"],
                "finding_id": f"f{i + 1}",
                "machine_status": "possible_change",
                "machine_category": "general",
                "machine_match_method": "deterministic",
            }
            for i, case in enumerate(root["cases"])
        ],
    }


def test_build_creates_replayable_index(layout):
    args = options(layout)
    summary = build(**args)
    assert args["output"].is_file()
    assert summary["all_cases_have_two_reviews"] is True
    checked = verify(args["output"], **{k: v for k, v in args.items() if k != "output"})
    assert checked == summary
    assert summary["release_approved"] is False
    assert "machine_status" not in json.dumps(summary)


def test_repeated_build_refuses_to_overwrite(layout):
    args = options(layout)
    build(**args)
    original = args["output"].read_bytes()
    with pytest.raises(TraceabilityCliError, match="exists"):
        build(**args)
    assert args["output"].read_bytes() == original


def test_partial_rounds_do_not_count_as_complete(layout):
    plan = layout["plan"]
    missing = plan["rounds"][1]["round_id"]
    (layout["reviews_dir"] / (missing + "-second.json")).unlink()
    summary = build(**options(layout))
    assert summary["all_cases_have_two_reviews"] is False
    assert summary["review_pairs_recorded"] == len(plan["rounds"]) - 1


def test_missing_both_submissions_does_not_crash(layout):
    first = layout["plan"]["rounds"][0]["round_id"]
    for part in ("first", "second"):
        (layout["reviews_dir"] / (first + "-" + part + ".json")).unlink()
    summary = build(**options(layout))
    assert summary["all_cases_have_two_reviews"] is False
    assert summary["resolution_counts"]["unreviewed"] == 2


def test_coordinator_mapping_is_explicit_opt_in(layout):
    keyfile = write(layout["packet_file"].parent / "coordinator.json", machine_key(layout["root"]))
    summary = build(**options(layout), coordinator=keyfile)
    index = private_read(layout["output"])
    assert index["private_coordinator_only"] is True
    assert index["coordinator_key_sha256"] == canonical_digest(machine_key(layout["root"]))
    assert summary["real_world_accuracy_proven"] is False
    assert "coordinator_key_sha256" not in summary


def test_private_index_does_not_contain_source_quotes(layout):
    build(**options(layout))
    raw = layout["output"].read_text()
    assert "quote_sha256" in raw
    assert "review_instruction" not in raw
    assert "Inspected both source documents" not in raw


def test_strict_source_round_packet_tamper_detected(layout):
    name = layout["plan"]["rounds"][0]["round_id"]
    path = layout["rounds_dir"] / (name + ".json")
    raw = json.loads(path.read_text())
    raw["cases"][0]["source_references"][0]["quote"] = "Injected source text"
    write(path, raw)
    with pytest.raises(TraceabilityCliError, match="routing"):
        build(**options(layout))
    assert not layout["output"].exists()


def test_mismatched_human_pseudonym_detected(layout):
    name = layout["plan"]["rounds"][0]["round_id"]
    path = layout["reviews_dir"] / (name + "-first.json")
    raw = json.loads(path.read_text())
    raw["reviewer_pseudonym"] = "Reviewer_NotAssigned"
    write(path, raw)
    with pytest.raises(TraceabilityError):
        build(**options(layout))
    assert not layout["output"].exists()


def test_broken_human_review_is_not_taken_as_consensus(layout):
    name = layout["plan"]["rounds"][0]["round_id"]
    path = layout["reviews_dir"] / (name + "-first.json")
    raw = json.loads(path.read_text())
    raw["independence_attested"] = False
    write(path, raw)
    with pytest.raises(TraceabilityError):
        build(**options(layout))


def test_corrupt_saved_index_fails_full_source_replay(layout):
    args = options(layout)
    build(**args)
    saved = json.loads(args["output"].read_text())
    saved["human_resolution_counts"]["recorded_consensus"] = 999
    write(args["output"], saved)
    with pytest.raises(TraceabilityError):
        verify(args["output"], **{k: v for k, v in args.items() if k != "output"})


def test_missing_directory_rejected(layout):
    args = options(layout)
    args["rounds_dir"] = args["rounds_dir"] / "not-existing"
    with pytest.raises(TraceabilityCliError, match="directory"):
        build(**args)


def test_symlink_review_directory_rejected(layout, tmp_path):
    link = tmp_path / "reviews-symlink"
    link.symlink_to(layout["reviews_dir"])
    args = options(layout)
    args["reviews_dir"] = link
    with pytest.raises(TraceabilityCliError, match="unsafe"):
        build(**args)


def test_path_traversal_round_id_never_read_from_unverified_plan(layout, tmp_path):
    raw = json.loads(layout["plan_file"].read_text())
    raw["rounds"][0]["round_id"] = "../../some-private-json"
    write(layout["plan_file"], raw)
    with pytest.raises(TraceabilityCliError, match="routing"):
        build(**options(layout))


def test_pretend_machine_verified_round_plan_rejected(layout):
    raw = json.loads(layout["plan_file"].read_text())
    raw["release_approved"] = True
    write(layout["plan_file"], raw)
    with pytest.raises(TraceabilityCliError, match="routing"):
        build(**options(layout))


def test_cli_build_stdout_quote_free(layout, capsys):
    args = options(layout)
    command = [
        "build",
        "--packet",
        str(args["packet_file"]),
        "--plan",
        str(args["plan_file"]),
        "--rounds-dir",
        str(args["rounds_dir"]),
        "--reviews-dir",
        str(args["reviews_dir"]),
        "--output",
        str(args["output"]),
    ]
    assert main(command) == 0
    captured = capsys.readouterr()
    assert not captured.err
    assert "Reviewer_A" not in captured.out
    assert "source_references" not in captured.out
    assert json.loads(captured.out)["case_count"] == len(layout["root"]["cases"])


def test_cli_verify_in_subprocess(layout):
    args = options(layout)
    build(**args)
    command = [
        sys.executable,
        "-m",
        "noticebridge.review_traceability_cli",
        "verify",
        "--packet",
        str(args["packet_file"]),
        "--plan",
        str(args["plan_file"]),
        "--rounds-dir",
        str(args["rounds_dir"]),
        "--reviews-dir",
        str(args["reviews_dir"]),
        "--index",
        str(args["output"]),
    ]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["all_cases_have_two_reviews"] is True
    assert "Reviewer_A" not in proc.stdout


def test_output_private_permissions(layout):
    build(**options(layout))
    if os.name == "posix":
        assert (layout["output"].stat().st_mode & 0o777) == 0o600


def test_input_packet_symlink_rejected(layout, tmp_path):
    link = tmp_path / "link.json"
    link.symlink_to(layout["packet_file"])
    args = options(layout)
    args["packet_file"] = link
    with pytest.raises(TraceabilityCliError):
        build(**args)


def test_index_verification_cannot_be_skipped_by_missing_input(layout):
    args = options(layout)
    build(**args)
    args["packet_file"].unlink()
    with pytest.raises(TraceabilityCliError):
        verify(args["output"], **{k: v for k, v in args.items() if k != "output"})
