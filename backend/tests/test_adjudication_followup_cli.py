"""No-clobber and privacy guarantees for third-review correction work queue."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge import adjudication_followup_cli as cli
from noticebridge.review_wire import private_write
from noticebridge.stability_inspection_adjudication import resolve_adjudication

ROOT = Path(__file__).resolve().parents[2] / "devtools" / "stability-inspection"
NAMES = ("index", "first-round", "blank", "done", "result")


@pytest.fixture
def sources(tmp_path):
    paths = []
    for name in NAMES:
        target = tmp_path / f"{name}.json"
        target.write_bytes((ROOT / f"adjudicator-{name}.json").read_bytes())
        paths.append(target)
    return tmp_path, paths


def run(sources):
    root, paths = sources
    target = root / "followup.json"
    summary = cli.prepare_files(*paths, target)
    return summary, json.loads(target.read_text()), target


def test_creates_private_source_followup_file(sources):
    summary, queue, target = run(sources)
    assert target.exists()
    assert summary["case_count"] == 2
    assert queue["case_count"] == 2
    assert queue["kind"] == "noticebridge-private-adjudication-followup"
    assert not summary["release_approved"]


def test_no_overwrite_of_existing_human_followup(sources):
    root, paths = sources
    target = root / "followup.json"
    target.write_text("valuable private work")
    with pytest.raises(cli.FollowupCliError, match="already exists"):
        cli.prepare_files(*paths, target)
    assert target.read_text() == "valuable private work"


def test_no_overwrite_on_repeated_invocation(sources):
    root, paths = sources
    run(sources)
    previous = (root / "followup.json").read_bytes()
    with pytest.raises(cli.FollowupCliError):
        cli.prepare_files(*paths, root / "followup.json")
    assert (root / "followup.json").read_bytes() == previous


def test_missing_input_does_not_create_output(sources):
    root, paths = sources
    with pytest.raises(cli.FollowupCliError):
        cli.prepare_files(*paths[:3], root / "absent.json", paths[4], root / "followup.json")
    assert not (root / "followup.json").exists()


def test_modified_source_pdf_fingerprint_fails_closed(sources):
    root, paths = sources
    data = json.loads(paths[2].read_text())
    data["source_fingerprints"]["original"] = "f" * 64
    replacement = root / "wrong.json"
    private_write(replacement, data)
    with pytest.raises(cli.FollowupCliError):
        cli.prepare_files(paths[0], paths[1], replacement, *paths[3:], root / "followup.json")


def test_saved_result_reuse_with_different_third_review_is_rejected(sources):
    root, paths = sources
    changed = json.loads(paths[3].read_text())
    changed["answers"][0]["quotation_check"] = "uncertain"
    third = root / "changed-third.json"
    private_write(third, changed)
    with pytest.raises(cli.FollowupCliError):
        cli.prepare_files(*paths[:3], third, paths[4], root / "followup.json")


def test_matching_new_result_accepts_changed_human_decision(sources):
    root, paths = sources
    changed = json.loads(paths[3].read_text())
    changed["answers"][0]["quotation_check"] = "absent"
    third = root / "changed-third.json"
    private_write(third, changed)
    records = [json.loads(path.read_text()) for path in paths]
    result = resolve_adjudication(*records[:3], changed)
    newest = root / "newest-result.json"
    private_write(newest, result)
    summary = cli.prepare_files(*paths[:3], third, newest, root / "followup.json")
    assert summary["counts"]["source_correction"] == 1


def test_symlink_target_does_not_replace_private_existing_data(sources):
    root, paths = sources
    protected = root / "protected.json"
    protected.write_text("secret")
    alias = root / "followup.json"
    alias.symlink_to(protected)
    with pytest.raises(cli.FollowupCliError):
        cli.prepare_files(*paths, alias)
    assert protected.read_text() == "secret"


def test_invalid_report_does_not_emit_private_source_quote(sources, capsys):
    root, paths = sources
    damaged = root / "missing-private-report.json"
    status = cli.main(
        [
            "--index",
            str(paths[0]),
            "--first-round",
            str(paths[1]),
            "--blank",
            str(paths[2]),
            "--completed",
            str(paths[3]),
            "--result",
            str(damaged),
            "--output",
            str(root / "followup.json"),
        ]
    )
    assert status == 1
    printed = capsys.readouterr()
    assert damaged.name not in printed.err
    assert "Deadline 13 January 2027" not in printed.err


def test_machine_readable_stdout_is_quote_free(sources, capsys):
    root, paths = sources
    status = cli.main(
        [
            "--index",
            str(paths[0]),
            "--first-round",
            str(paths[1]),
            "--blank",
            str(paths[2]),
            "--completed",
            str(paths[3]),
            "--result",
            str(paths[4]),
            "--output",
            str(root / "followup.json"),
        ]
    )
    assert status == 0
    stdout = capsys.readouterr().out
    summary = json.loads(stdout)
    assert summary["counts"]["publisher_verification_only"] == 2
    assert "Deadline 13 January" not in stdout
    assert "source_locators" not in stdout
    assert "release_approved" in stdout


def test_private_queue_is_not_reported_as_official_confirmation(sources):
    _summary, queue, _path = run(sources)
    assert all(item["requires_manual_action"] for item in queue["cases"])
    assert all(item["issuer_authenticity_verified"] is False for item in queue["cases"])
    assert queue["human_followup_required"] is True
    assert queue["release_approved"] is False


def test_subprocess_cli_creates_replayable_json(sources):
    root, paths = sources
    argv = [sys.executable, "-m", "noticebridge.adjudication_followup_cli"]
    for key, path in zip(
        ("index", "first-round", "blank", "completed", "result"), paths, strict=True
    ):
        argv.extend([f"--{key}", str(path)])
    argv.extend(["--output", str(root / "followup.json")])
    process = subprocess.run(argv, text=True, capture_output=True, timeout=15, check=False)
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout)["case_count"] == 2
    assert not process.stderr
    assert "source_references" not in process.stdout
    assert (root / "followup.json").exists()
