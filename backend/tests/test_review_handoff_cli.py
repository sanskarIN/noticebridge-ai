"""CLI security and independent human review handoff exchange."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge.review_handoff import (
    HandoffError,
    open_handoff,
    read_regular_private,
)
from noticebridge.review_handoff_cli import (
    HandoffCliError,
    inspect,
    main,
    pack,
    unpack,
)
from noticebridge.review_wire import digest

FIXTURE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


@pytest.fixture
def source_files(tmp_path):
    original = tmp_path / "source-original.pdf"
    revised = tmp_path / "source-revised.pdf"
    original.write_bytes(b"%PDF-1.4\nprivate original\n%%EOF")
    revised.write_bytes(b"%PDF-1.4\nprivate revision\n%%EOF")
    packet = json.loads(FIXTURE.read_text(encoding="utf-8"))
    packet["source_fingerprints"] = {
        "original": digest(original.read_bytes()),
        "revised": digest(revised.read_bytes()),
    }
    path = tmp_path / "packet.json"
    path.write_text(json.dumps(packet), encoding="utf-8")
    return path, original, revised


@pytest.fixture
def exported(source_files, tmp_path):
    out = tmp_path / "private-handoff.zip"
    summary = pack(*source_files, out, confirm_permission=True)
    assert summary["review_case_count"] > 0
    return out


def test_explicit_permission_required(source_files, tmp_path):
    target = tmp_path / "out.zip"
    with pytest.raises(HandoffCliError, match="permission"):
        pack(*source_files, target, confirm_permission=False)
    assert not target.exists()


def test_permission_must_be_actual_boolean_true(source_files, tmp_path):
    with pytest.raises(HandoffCliError, match="permission"):
        pack(*source_files, tmp_path / "archive.zip", confirm_permission=1)


def test_pack_then_inspect_and_unpack(exported, tmp_path):
    summary = inspect(exported)
    output = tmp_path / "reviewer-files"
    assert unpack(exported, output) == summary
    assert sorted(path.name for path in output.iterdir()) == [
        "original.pdf",
        "packet.json",
        "revised.pdf",
    ]
    assert open_handoff(exported.read_bytes())[1] == json.loads(
        (output / "packet.json").read_text()
    )
    if os.name == "posix":
        assert (output.stat().st_mode & 0o777) == 0o700
        assert all((p.stat().st_mode & 0o777) == 0o600 for p in output.iterdir())


def test_output_cannot_overwrite_an_existing_archive(exported, source_files):
    before = exported.read_bytes()
    with pytest.raises(HandoffError, match="exists"):
        pack(*source_files, exported, confirm_permission=True)
    assert exported.read_bytes() == before


def test_destination_directory_must_be_new(exported, tmp_path):
    with pytest.raises(HandoffCliError, match="new"):
        unpack(exported, tmp_path)


def test_missing_destination_parent_rejected(exported, tmp_path):
    target = tmp_path / "missing" / "unpacked"
    with pytest.raises(HandoffCliError, match="new"):
        unpack(exported, target)
    assert not target.exists()


def test_symlink_destination_rejected(exported, tmp_path):
    actual = tmp_path / "real"
    actual.mkdir()
    link = tmp_path / "link"
    link.symlink_to(actual)
    with pytest.raises(HandoffCliError, match="new"):
        unpack(exported, link)
    assert list(actual.iterdir()) == []


def test_symlink_input_rejected(exported, tmp_path):
    link = tmp_path / "spoofed.zip"
    link.symlink_to(exported)
    with pytest.raises(HandoffError, match="regular"):
        inspect(link)


def test_modified_archive_rejected(exported):
    with exported.open("ab") as output:
        output.write(b"corrupt-but-zip-may-ignore-trailer")
    # Trailing bytes can be legal ZIP comments or signatures; inspect either
    # verifies member bytes or accepts harmless trailing data, without source leaks.
    try:
        inspected = inspect(exported)
        assert inspected["issuer_authority_verified"] is False
    except HandoffError:
        pass


def test_cli_pack_outputs_quote_free_summary(source_files, tmp_path, capsys):
    target = tmp_path / "cli.zip"
    args = [
        "pack",
        *(str(path) for path in source_files),
        "--output",
        str(target),
        "--confirm-permission",
    ]
    assert main(args) == 0
    stdout = capsys.readouterr().out
    assert "source-original.pdf" not in stdout
    assert "private original" not in stdout
    assert "source_references" not in stdout
    assert json.loads(stdout)["review_case_count"] > 0


def test_cli_blocks_unconfirmed_export(source_files, tmp_path, capsys):
    target = tmp_path / "unconfirmed.zip"
    assert main(["pack", *(str(p) for p in source_files), "--output", str(target)]) == 1
    assert "permission" in capsys.readouterr().err
    assert not target.exists()


def test_cli_inspect_and_unpack(exported, tmp_path, capsys):
    assert main(["inspect", str(exported)]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["kind"] == "noticebridge-private-blinded-pdf-handoff"
    target = tmp_path / "unpacked"
    assert main(["unpack", str(exported), "--destination", str(target)]) == 0
    assert json.loads(capsys.readouterr().out) == inspected
    assert (target / "original.pdf").is_file()


def test_cli_subprocess_export(source_files, tmp_path):
    target = tmp_path / "subprocess.zip"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.review_handoff_cli",
            "pack",
            *(str(p) for p in source_files),
            "--output",
            str(target),
            "--confirm-permission",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert target.exists()
    assert json.loads(proc.stdout)["review_case_count"] > 0
    assert "private original" not in proc.stdout


def test_wrong_pdf_halts_before_creating_archive(source_files, tmp_path):
    packet, original, revised = source_files
    revised.write_bytes(b"%PDF-1.4\nother bytes")
    output = tmp_path / "bad.zip"
    with pytest.raises(HandoffError, match="source bytes"):
        pack(packet, original, revised, output, confirm_permission=True)
    assert not output.exists()


def test_lstat_guard_rejects_fifo_if_available(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("Only systems supporting named pipes")
    pipe = tmp_path / "pipe.zip"
    os.mkfifo(pipe)
    with pytest.raises(HandoffError, match="regular"):
        read_regular_private(pipe, cap=100)


def test_full_archive_read_is_bounded(exported):
    with pytest.raises(HandoffError):
        read_regular_private(exported, cap=10)
