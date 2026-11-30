"""Private file inventory CLI: deterministic creation, no overwrite, safe errors."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from test_evidence_manifest import files as files

from noticebridge import evidence_manifest_cli as cli


def specifications(files):
    return [f"{role}={path}" for role, path in files]


def test_cli_create_check_verify_roundtrip(files, tmp_path, capsys):
    manifest = tmp_path / "manifest.json"
    assert (
        cli.main(["--summary-json", "create", "--output", str(manifest), *specifications(files)])
        == 0
    )
    output = json.loads(capsys.readouterr().out)
    assert output["operation"] == "create"
    assert output["entry_count"] == 3
    assert output["source_links_checked"] == 2
    assert output["hashes_rechecked"] is True
    assert output["issuer_identity_verified"] is False
    assert output["release_approved"] is False
    assert manifest.exists()
    assert cli.main(["--summary-json", "check", "--manifest", str(manifest)]) == 0
    checked = json.loads(capsys.readouterr().out)
    assert checked["operation"] == "check"
    assert checked["hashes_rechecked"] is False
    assert (
        cli.main(["--summary-json", "verify", "--manifest", str(manifest), *specifications(files)])
        == 0
    )
    verified = json.loads(capsys.readouterr().out)
    assert verified["operation"] == "verify"
    assert verified["hashes_rechecked"] is True
    assert verified["manifest_sha256"] == output["manifest_sha256"]


def test_cli_default_output_does_not_repeat_private_path_or_quote(files, tmp_path, capsys):
    destination = tmp_path / "private.json"
    assert cli.main(["create", "--output", str(destination), *specifications(files)]) == 0
    text = capsys.readouterr().out
    assert "Inventory create" in text
    assert "issuer identity" in text
    for _, path in files:
        assert path.name not in text
    assert "Private fictional source quote" not in text


def test_cli_never_overwrites_an_existing_report(files, tmp_path):
    destination = tmp_path / "private.json"
    cli.create_file(files, destination)
    previous = destination.read_bytes()
    with pytest.raises(cli.InventoryCliError):
        cli.create_file(files, destination)
    assert destination.read_bytes() == previous


def test_cli_cannot_overwrite_existing_non_json_file(files, tmp_path):
    target = tmp_path / "private.txt"
    target.write_text("KEEP ME")
    with pytest.raises(cli.InventoryCliError):
        cli.create_file(files, target)
    assert target.read_text() == "KEEP ME"


def test_cli_disallows_missing_role_prefix(files, tmp_path, capsys):
    args = ["create", "--output", str(tmp_path / "never.json"), str(files[0][1])]
    assert cli.main(args) == 1
    assert "artifact_role=local_file" in capsys.readouterr().err


def test_cli_rejects_unknown_role_without_echoing_source_path(files, tmp_path, capsys):
    private = str(tmp_path / "MyPrivateSourceName.json")
    assert (
        cli.main(
            ["create", "--output", str(tmp_path / "new.json"), f"official_certificate={private}"]
        )
        == 1
    )
    stderr = capsys.readouterr().err
    assert "Unknown evidence role" in stderr
    assert "MyPrivateSourceName" not in stderr


def test_cli_source_change_refuses_to_say_verified(files, tmp_path, capsys):
    destination = tmp_path / "manifest.json"
    cli.create_file(files, destination)
    files[1][1].write_bytes(files[1][1].read_bytes() + b"next")
    assert cli.main(["verify", "--manifest", str(destination), *specifications(files)]) == 1
    text = capsys.readouterr()
    assert "no longer match" in text.err
    assert "verified" not in text.out.lower()


def test_cli_invalid_manifest_cannot_be_verified(files, tmp_path):
    destination = tmp_path / "manifest.json"
    destination.write_text("not JSON")
    with pytest.raises(cli.InventoryCliError, match="invalid or local source"):
        cli.verify_file(files, destination)


def test_cli_missing_source_in_verify_cannot_trust_old_manifest(files, tmp_path):
    destination = tmp_path / "manifest.json"
    cli.create_file(files, destination)
    files[0][1].unlink()
    with pytest.raises(cli.InventoryCliError):
        cli.verify_file(files, destination)


def test_cli_reverse_source_order_is_detected(files, tmp_path):
    path = tmp_path / "manifest.json"
    cli.create_file(files, path)
    with pytest.raises(cli.InventoryCliError):
        cli.verify_file(files[::-1], path)


def test_cli_manifest_cannot_claim_release_approval(files, tmp_path):
    path = tmp_path / "manifest.json"
    cli.create_file(files, path)
    payload = json.loads(path.read_text())
    payload["release_approved"] = True
    path.write_text(json.dumps(payload))
    with pytest.raises(cli.InventoryCliError):
        cli.check_file(path)


def test_cli_manifest_cannot_add_private_paths_to_source_records(files, tmp_path):
    path = tmp_path / "manifest.json"
    cli.create_file(files, path)
    payload = json.loads(path.read_text())
    payload["entries"][0]["filename"] = "private-person.pdf"
    path.write_text(json.dumps(payload))
    with pytest.raises(cli.InventoryCliError):
        cli.check_file(path)


def test_cli_manifest_duplicate_root_keys_are_rejected(files, tmp_path):
    path = tmp_path / "manifest.json"
    cli.create_file(files, path)
    text = path.read_text()
    content = text.replace('"entry_count":3', '"entry_count":3,"entry_count":3')
    path.write_text(content)
    with pytest.raises(cli.InventoryCliError):
        cli.check_file(path)


def test_cli_manifest_json_schema_is_not_trust_anonymous_assessment(files, tmp_path):
    manifest = tmp_path / "manifest.json"
    cli.create_file(files, manifest)
    summary = cli.check_file(manifest)
    assert summary["hashes_rechecked"] is False
    assert summary["issuer_identity_verified"] is False


def test_untrusted_filenames_and_quotes_do_not_appear_in_errors(files, tmp_path, capsys):
    path = tmp_path / "PrivateReviewerEmail@example.com.pdf"
    path.write_bytes(b"secret source statement")
    assert (
        cli.main(["create", "--output", str(tmp_path / "never.json"), f"original_pdf={path}"]) == 1
    )
    stderr = capsys.readouterr().err
    assert "PrivateReviewerEmail" not in stderr
    assert "secret source statement" not in stderr


def test_python_subprocess_produces_quote_free_summary(files, tmp_path):
    destination = tmp_path / "manifest.json"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "noticebridge.evidence_manifest_cli",
            "--summary-json",
            "create",
            "--output",
            str(destination),
            *specifications(files),
        ],
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == ""
    payload = json.loads(proc.stdout)
    assert payload["entry_count"] == 3
    assert payload["release_approved"] is False
    assert "Private fictional source quote" not in proc.stdout


def test_saving_a_manifest_does_not_modify_any_inputs(files, tmp_path):
    first = [(role, path, path.read_bytes()) for role, path in files]
    cli.create_file(files, tmp_path / "manifest.json")
    for _role, path, contents in first:
        assert path.read_bytes() == contents


def test_result_cannot_fake_source_byte_check_after_mutation(files, tmp_path):
    destination = tmp_path / "manifest.json"
    cli.create_file(files, destination)
    original = json.loads(destination.read_text())
    files[0][1].write_bytes(files[0][1].read_bytes() + b"one")
    assert original["entry_count"] == 3
    with pytest.raises(cli.InventoryCliError):
        cli.verify_file(files, destination)


def test_many_missing_or_ambiguous_role_assignments_fail_without_creating_file(files, tmp_path):
    destination = tmp_path / "never.json"
    invalid_specs = ["bad=x", "original_pdf", "=missing", "", "undefined=foo"]
    for specification in invalid_specs:
        assert cli.main(["create", "--output", str(destination), specification]) == 1
    assert not destination.exists()


def test_check_does_not_read_original_sources_again(files, tmp_path, monkeypatch):
    target = tmp_path / "manifest.json"
    cli.create_file(files, target)
    from noticebridge import evidence_manifest as module

    monkeypatch.setattr(module, "create_manifest", lambda *_: pytest.fail("unexpected disk rehash"))
    assert cli.check_file(target)["hashes_rechecked"] is False


def test_verify_does_rehash_original_sources_again(files, tmp_path, monkeypatch):
    target = tmp_path / "manifest.json"
    cli.create_file(files, target)
    from noticebridge import evidence_manifest as module

    calls = []
    original = module.inspect_artifact

    def counted(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "inspect_artifact", counted)
    cli.verify_file(files, target)
    assert len(calls) == 3
