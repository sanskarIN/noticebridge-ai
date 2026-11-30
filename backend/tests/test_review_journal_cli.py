"""No-clobber and offline CLI integration for independent reviewer journals."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge.review_journal_cli import JournalCliError, command, main

SOURCE = Path(__file__).resolve().parents[2] / "devtools" / "review" / "synthetic-packet.json"


@pytest.fixture
def setup(tmp_path):
    packet = tmp_path / "packet.json"
    packet.write_bytes(SOURCE.read_bytes())
    payload = json.loads(packet.read_text())
    ids = [
        (case["case_id"], len({ref["role"] for ref in case["source_references"]}) == 2)
        for case in payload["cases"]
    ]
    return packet, ids, tmp_path


def _run(*args):
    return main([str(arg) for arg in args])


def _make_journal(setup):
    packet, _, root = setup
    path = root / "00.json"
    assert _run("init", "--packet", packet, "--reviewer", "Reviewer_001", "--output", path) == 0
    return path


def test_cli_init_creates_new_no_clobber_private_journal(setup, capsys):
    packet, _, root = setup
    path = _make_journal(setup)
    assert path.exists()
    data = json.loads(path.read_text())
    assert data["events"] == []
    assert data["authority_verified"] is False
    assert "Application deadline" not in capsys.readouterr().out
    assert _run("init", "--packet", packet, "--reviewer", "Reviewer_001", "--output", path) == 1


def test_cli_updates_immutably_and_verifies_result(setup, capsys):
    packet, ids, root = setup
    previous = _make_journal(setup)
    original_content = previous.read_bytes()
    selected = next(name for name, paired in ids if paired)
    output = root / "01.json"
    assert (
        _run(
            "decide",
            "--packet",
            packet,
            "--journal",
            previous,
            "--case",
            selected,
            "--relation",
            "material_change",
            "--change-kind",
            "deadline",
            "--inspection",
            "both_pages_checked",
            "--note",
            "Checked both copies",
            "--output",
            output,
        )
        == 0
    )
    assert previous.read_bytes() == original_content
    assert json.loads(output.read_text())["events"][0]["action"] == "decide"
    assert _run("verify", "--packet", packet, "--journal", output) == 0
    text = capsys.readouterr().out
    assert "Application deadline" not in text
    assert "Checked both copies" not in text
    assert "hall ticket" not in text


def test_cli_can_note_and_clear_one_case(setup):
    packet, ids, root = setup
    old = _make_journal(setup)
    case = ids[0][0]
    note = root / "01.json"
    assert (
        _run(
            "note",
            "--packet",
            packet,
            "--journal",
            old,
            "--case",
            case,
            "--note",
            "See source PDF",
            "--output",
            note,
        )
        == 0
    )
    clean = root / "02.json"
    assert (
        _run("clear", "--packet", packet, "--journal", note, "--case", case, "--output", clean) == 0
    )
    assert len(json.loads(clean.read_text())["events"]) == 2


def test_cannot_submit_without_manual_attestation(setup):
    packet, _, root = setup
    old = _make_journal(setup)
    output = root / "submission.json"
    assert (
        _run(
            "submit",
            "--packet",
            packet,
            "--journal",
            old,
            "--output",
            output,
            "--confirm-human-review",
        )
        == 1
    )
    assert not output.exists()


def test_cli_can_reach_complete_submission_only_after_human_actions(setup, capsys):
    packet, ids, root = setup
    old = _make_journal(setup)
    for i, (name, paired) in enumerate(ids, start=1):
        out = root / f"review-{i}.json"
        assert (
            _run(
                "decide",
                "--packet",
                packet,
                "--journal",
                old,
                "--case",
                name,
                "--relation",
                "material_change" if paired else "insufficient_context",
                "--change-kind",
                "fee" if paired else "unknown",
                "--inspection",
                "both_pages_checked" if paired else "partially_checked",
                "--output",
                out,
            )
            == 0
        )
        old = out
    ready = root / "attested.json"
    assert _run("attest", "--packet", packet, "--journal", old, "--output", ready) == 0
    final = root / "complete.json"
    assert (
        _run(
            "submit",
            "--packet",
            packet,
            "--journal",
            ready,
            "--output",
            final,
            "--confirm-human-review",
        )
        == 0
    )
    data = json.loads(final.read_text())
    assert data["independence_attested"] is True
    assert len(data["decisions"]) == len(ids)
    assert "Application deadline" not in capsys.readouterr().out


def test_cli_refuses_overwrite_and_does_not_mutate_existing_file(setup):
    packet, ids, root = setup
    old = _make_journal(setup)
    dest = root / "existing.json"
    dest.write_text("DO NOT CHANGE")
    assert (
        _run("clear", "--packet", packet, "--journal", old, "--case", ids[0][0], "--output", dest)
        == 1
    )
    assert dest.read_text() == "DO NOT CHANGE"


def test_cli_merges_disjoint_branches(setup):
    packet, ids, root = setup
    base = _make_journal(setup)
    a = root / "a.json"
    b = root / "b.json"
    for case, destination in ((ids[0][0], a), (ids[1][0], b)):
        assert (
            _run(
                "clear",
                "--packet",
                packet,
                "--journal",
                base,
                "--case",
                case,
                "--output",
                destination,
            )
            == 0
        )
    merged = root / "merged.json"
    assert (
        _run(
            "merge",
            "--packet",
            packet,
            "--base",
            base,
            "--first",
            a,
            "--second",
            b,
            "--output",
            merged,
        )
        == 0
    )
    assert len(json.loads(merged.read_text())["events"]) == 2


@pytest.mark.parametrize(
    "change",
    [
        lambda data: data.update(kind="fake"),
        lambda data: data.update(head_sha256="f" * 64),
        lambda data: data["events"].append({}),
    ],
)
def test_cli_rejects_invalid_journal(setup, change):
    packet, _, root = setup
    path = _make_journal(setup)
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))
    with pytest.raises(JournalCliError):
        command(["verify", "--packet", str(packet), "--journal", str(path)])


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink test")
def test_cli_refuses_packet_symlink(setup, tmp_path):
    packet, _, root = setup
    link = root / "alias.json"
    link.symlink_to(packet)
    with pytest.raises(JournalCliError):
        command(
            [
                "init",
                "--packet",
                str(link),
                "--reviewer",
                "Reviewer_001",
                "--output",
                str(root / "output.json"),
            ]
        )


def test_cli_subprocess_is_offline_and_quote_free(setup):
    packet, _, root = setup
    dest = root / "worker.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.review_journal_cli",
            "init",
            "--packet",
            str(packet),
            "--reviewer",
            "Reviewer_001",
            "--output",
            str(dest),
        ],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert dest.exists()
    payload = json.loads(result.stdout)
    assert payload["total_cases"] == 5
    assert payload["source_pdf_authority_verified"] is False
    assert "Application deadline" not in result.stdout


def test_cli_output_does_not_include_reviewer_notes(setup, capsys):
    packet, ids, root = setup
    old = _make_journal(setup)
    out = root / "note.json"
    assert (
        _run(
            "note",
            "--packet",
            packet,
            "--journal",
            old,
            "--case",
            ids[0][0],
            "--note",
            "A confidential note",
            "--output",
            out,
        )
        == 0
    )
    assert "A confidential note" not in capsys.readouterr().out
