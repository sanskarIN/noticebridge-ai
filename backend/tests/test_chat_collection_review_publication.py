"""Local publication must be exclusive, bounded to fixed names and recoverable."""

import json

import pytest

from noticebridge import chat_collection_relocation_review_cli as cli
from noticebridge.chat_collection_bundle import BundleError


@pytest.mark.parametrize("filename", sorted(cli.OUTPUT_NAMES))
def test_publication_produces_exact_bytes_and_audit(tmp_path, filename):
    output = tmp_path / "output"
    payload = b'{"format":"fixture"}\n'
    report = {"authority_verified": False, "count": 3}
    cli.publish_output(output, filename, payload, report)
    assert {item.name for item in output.iterdir()} == {filename, "audit.json"}
    assert (output / filename).read_bytes() == payload
    assert json.loads((output / "audit.json").read_bytes()) == report


@pytest.mark.parametrize("filename", ["../escape.json", "audit.json", "x.json", "a/b.json", ""])
def test_unknown_name_does_not_create_destination(tmp_path, filename):
    output = tmp_path / "output"
    with pytest.raises(BundleError):
        cli.publish_output(output, filename, b"{}", {})
    assert not output.exists()
    assert not (tmp_path / "escape.json").exists()


def test_no_selected_rows_produces_audit_only(tmp_path):
    output = tmp_path / "output"
    cli.publish_output(output, "review.json", None, {"selected": 0})
    assert list(output.iterdir()) == [output / "audit.json"]
    assert json.loads((output / "audit.json").read_bytes()) == {"selected": 0}


def test_existing_directory_not_modified(tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    existing = output / "review.json"
    existing.write_bytes(b"private existing data")
    with pytest.raises(FileExistsError):
        cli.publish_output(output, "review.json", b"replacement", {})
    assert existing.read_bytes() == b"private existing data"
    assert not (output / "audit.json").exists()


def test_existing_file_not_modified(tmp_path):
    output = tmp_path / "output"
    output.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        cli.publish_output(output, "review.json", b"replacement", {})
    assert output.read_bytes() == b"existing"


@pytest.mark.parametrize("fail_at", [1, 2])
def test_publication_rolls_back_on_write_failure(tmp_path, monkeypatch, fail_at):
    output = tmp_path / "output"
    original = cli.publish_file
    calls = []

    def fail(path, raw):
        calls.append(path.name)
        if len(calls) == fail_at:
            raise OSError("synthetic write failure")
        original(path, raw)

    monkeypatch.setattr(cli, "publish_file", fail)
    with pytest.raises(OSError, match="synthetic write failure"):
        cli.publish_output(output, "review.json", b"{}", {})
    assert not output.exists()
    assert len(calls) == fail_at


def test_retry_after_ordinary_failure(tmp_path, monkeypatch):
    output = tmp_path / "output"
    with monkeypatch.context() as patch:
        def fail(path, raw):
            raise OSError("temporary failure")

        patch.setattr(cli, "publish_file", fail)
        with pytest.raises(OSError):
            cli.publish_output(output, "selection.json", b"{}", {})
    cli.publish_output(output, "selection.json", b"{}", {})
    assert (output / "selection.json").read_bytes() == b"{}"


def test_invalid_audit_rolls_back(tmp_path):
    output = tmp_path / "output"
    with pytest.raises((TypeError, ValueError)):
        cli.publish_output(output, "review.json", b"{}", {"unsupported": object()})
    assert not output.exists()


def test_existing_symlink_destination_not_followed(tmp_path):
    actual = tmp_path / "actual"
    actual.mkdir()
    output = tmp_path / "output"
    try:
        output.symlink_to(actual, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks unavailable")
    with pytest.raises(FileExistsError):
        cli.publish_output(output, "review.json", b"{}", {})
    assert not list(actual.iterdir())
    assert output.is_symlink()
