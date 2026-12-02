"""Fresh history operations tested without network or PDF parser dependencies."""

from pathlib import Path

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_bundle_archive as archive
from noticebridge import chat_collection_bundle_history as history
from noticebridge import chat_collection_bundle_history_ops as ops
from noticebridge import chat_collection_bundle_history_ops_cli as cli


def inspect(files, pdfs):
    return bundle.Inspection(
        1, False, None if pdfs is None else True,
        tuple(bundle.Check(role) for role in files), 1 if "packet" in files else None,
    )


def create_archive(root, marker, *, receipt=True, pdfs=None, packet=True):
    for spec in bundle.ARTIFACTS.values():
        (root / spec.filename).unlink(missing_ok=True)
    for role in ("snapshot", "packet") if packet else ("snapshot",):
        (root / bundle.ARTIFACTS[role].filename).write_bytes(
            f"private {role} {marker}".encode(),
        )
    manifest = bundle.create_manifest(root)
    saved = None
    if receipt:
        saved = bundle.canonical_json(bundle.verify_bundle(root, manifest, inspect, pdfs=pdfs))
    return archive.pack_archive(root, manifest, receipt=saved)


@pytest.fixture
def setup(tmp_path):
    source = tmp_path / "private-source"
    source.mkdir()
    directory = tmp_path / "private-history"
    directory.mkdir()
    pdf = tmp_path / "private-document.pdf"
    pdf.write_bytes(b"fictional")
    versions = (
        create_archive(source, "one"),
        create_archive(source, "two", pdfs=[pdf]),
        create_archive(source, "three", receipt=False, packet=False),
    )
    for number, raw in enumerate(versions, 1):
        (directory / history.filename(number)).write_bytes(raw)
    index = history.create_history(directory)
    return source, directory, index, versions, pdf


def test_replay_selected_receipts_and_verify_without_receipt(setup):
    _, directory, index, _, pdf = setup
    report = ops.replay_history(directory, index, (
        ops.Selection(3, False), ops.Selection(2, pdfs=(pdf,)), ops.Selection(1),
    ), inspect, expected_history_sha256=bundle.digest(index))
    assert report["selected_versions"] == [1, 2, 3]
    assert report["unselected_versions"] == []
    assert report["replayed_versions"] == [1, 2]
    assert report["all_replayed_observations_match"] is True
    assert report["receipt_mismatch_versions"] == []
    assert report["status_counts"]["incomplete"] == 3
    assert report["expected_history_digest_matched"] is True
    assert report["all_archive_bytes_verified"] is True
    assert report["versions"][1]["pdf_byte_set_matches"] is True
    assert report["versions"][2]["observations_match"] is None
    assert ops.exit_status(report) == 4
    raw = ops.encode_result(report)
    assert b"private" not in raw
    assert b"fictional" not in raw
    for key in ("history_authenticated", "authority_verified", "answer_accuracy_verified",
                "chronology_verified", "previous_audits_reused", "retrieval_replayed",
                "native_extraction_replayed", "historical_pdf_selection_identity_verified"):
        assert report[key] is False


def test_detect_changed_receipt_observations(setup):
    _, directory, index, _, pdf = setup

    def mismatch(files, pdfs):
        return bundle.Inspection(2, True, False, tuple(bundle.Check(role) for role in files), 2)

    report = ops.replay_history(directory, index, (ops.Selection(2, pdfs=(pdf,)),), mismatch)
    assert report["receipt_mismatch_versions"] == [2]
    assert report["all_replayed_observations_match"] is False
    assert report["versions"][0]["status"] == "pdf_set_mismatch"
    assert "documents" in report["versions"][0]["changed_summary_fields"]
    assert "pdf_byte_set_matches" in report["versions"][0]["changed_summary_fields"]
    assert ops.exit_status(report) == 6


def test_verification_does_not_replay_saved_receipt(setup):
    _, directory, index, _, _ = setup
    report = ops.replay_history(directory, index, (ops.Selection(2, False),), inspect)
    assert report["replayed_versions"] == []
    assert report["all_replayed_observations_match"] is None
    assert report["versions"][0]["saved_observations_recomputed"] is False
    assert report["versions"][0]["pdf_bytes_checked"] is False
    assert report["unselected_versions"] == [1, 3]


@pytest.mark.parametrize("selection", [
    (), [], (None,), (ops.Selection(True),), (ops.Selection(0),),
    (ops.Selection(4),), (ops.Selection(1), ops.Selection(1, False)),
    (ops.Selection(3),), (ops.Selection(1, 1),),
    (ops.Selection(1, False, ()),), (ops.Selection(1, False, ("path",)),),
    (ops.Selection(2),), (ops.Selection(1, pdfs=(Path("x"),)),),
    (ops.Selection(3, False, (Path("x"),)),),
    (ops.Selection(1, False, (Path("x"),) * 7),),
])
def test_bad_selection_rejected_before_any_audit(setup, selection):
    _, directory, index, _, _ = setup
    calls = []
    with pytest.raises(bundle.BundleError):
        ops.replay_history(directory, index, selection, lambda *args: calls.append(args))
    assert calls == []


@pytest.mark.parametrize("damage", ["replace", "delete", "extra", "symlink", "rewrite-index"])
def test_unselected_archive_damage_prevents_all_audits(setup, damage):
    _, directory, index, versions, _ = setup
    path = directory / history.filename(3)
    if damage == "replace":
        path.write_bytes(versions[0])
    elif damage == "delete":
        path.unlink()
    elif damage == "extra":
        (directory / history.filename(4)).write_bytes(versions[0])
    elif damage == "symlink":
        path.unlink()
        try:
            path.symlink_to(directory / history.filename(1))
        except OSError:
            pytest.skip("Symlink unsupported")
    else:
        index = history.history_for(history.parse_history(index)[:2])
    calls = []
    with pytest.raises(bundle.BundleError):
        ops.replay_history(directory, index, (ops.Selection(1),),
                           lambda *args: calls.append(args))
    assert calls == []


def test_detect_unselected_change_during_audit(setup):
    _, directory, index, versions, _ = setup

    def mutating(files, pdfs):
        (directory / history.filename(3)).write_bytes(versions[0])
        return inspect(files, pdfs)

    with pytest.raises(bundle.BundleError):
        ops.replay_history(directory, index, (ops.Selection(1),), mutating)


def test_wrong_external_history_pin_rejects_before_audit(setup):
    _, directory, index, _, _ = setup
    with pytest.raises(bundle.BundleError):
        ops.replay_history(directory, index, (ops.Selection(1),), inspect,
                           expected_history_sha256="0" * 64)


def test_extension_preserves_original_and_creates_valid_prefix(setup, tmp_path):
    source, directory, index, versions, _ = setup
    candidate = create_archive(source, "four")
    destination = tmp_path / "extended"
    result = ops.extend_history(directory, index, candidate, destination,
                                expected_history_sha256=bundle.digest(index),
                                expected_candidate_sha256=bundle.digest(candidate))
    new_index = (destination / ops.INDEX_NAME).read_bytes()
    assert result["new_history_sha256"] == bundle.digest(new_index)
    assert result["append_only_inventory"] is True
    assert result["expected_candidate_digest_matched"] is True
    assert result["expected_history_digest_matched"] is True
    assert result["appended_version"] == 4
    assert history.create_history(directory) == index
    assert history.create_history(destination) == new_index
    assert history.verify_history(destination, new_index)["version_count"] == 4
    assert history.compare_history_prefix(index, new_index)["state"] == "appended"
    for number, raw in enumerate(versions, 1):
        assert (directory / history.filename(number)).read_bytes() == raw
        assert (destination / history.filename(number)).read_bytes() == raw
    assert (destination / history.filename(4)).read_bytes() == candidate
    assert not result["saved_observations_recomputed"]
    assert b"private" not in ops.encode_result(result)


@pytest.mark.parametrize("damage", ["duplicate", "invalid", "wrong-hash", "old-hash", "old-file",
                                     "nested-destination", "existing-destination", "size"])
def test_extension_rejects_invalid_input_without_modifying_original(setup, tmp_path,
    damage, monkeypatch):
    source, directory, index, versions, _ = setup
    candidate = create_archive(source, "new")
    destination = tmp_path / "new"
    kwargs = {}
    if damage == "duplicate":
        candidate = versions[1]
    elif damage == "invalid":
        candidate = b"invalid"
    elif damage == "wrong-hash":
        kwargs["expected_candidate_sha256"] = "0" * 64
    elif damage == "old-hash":
        kwargs["expected_history_sha256"] = "0" * 64
    elif damage == "old-file":
        (directory / history.filename(2)).write_bytes(versions[0])
    elif damage == "nested-destination":
        destination = directory / "new"
    elif damage == "existing-destination":
        destination.mkdir()
        (destination / "keep").write_bytes(b"keep")
    elif damage == "size":
        monkeypatch.setattr(ops, "MAX_HISTORY_BYTES", len(candidate))
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    with pytest.raises((bundle.BundleError, OSError)):
        ops.extend_history(directory, index, candidate, destination, **kwargs)
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before
    if damage == "existing-destination":
        assert (destination / "keep").read_bytes() == b"keep"
    else:
        assert not destination.exists()


@pytest.mark.parametrize("fail_at", [1, 2, 3, 4, 5])
def test_extension_rolls_back_ordinary_publication_errors(setup, tmp_path, monkeypatch, fail_at):
    source, directory, index, _, _ = setup
    candidate = create_archive(source, "new")
    destination = tmp_path / "new"
    real_publish = ops.publish_file
    calls = 0

    def fail_publish(path, raw):
        nonlocal calls
        calls += 1
        if calls == fail_at:
            raise OSError("synthetic disk failure")
        real_publish(path, raw)

    monkeypatch.setattr(ops, "publish_file", fail_publish)
    with pytest.raises(OSError):
        ops.extend_history(directory, index, candidate, destination)
    assert not destination.exists()
    assert history.create_history(directory) == index


def test_extension_refuses_symlink_parent(setup, tmp_path):
    source, directory, index, _, _ = setup
    link = tmp_path / "link"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink unsupported")
    with pytest.raises(bundle.BundleError):
        ops.extend_history(directory, index, create_archive(source, "new"), link / "destination")
    assert not (tmp_path / "destination").exists()


@pytest.mark.parametrize("replay,verify,pdfs", [
    ([1, 1], [], []), ([1], [1], []), ([], [2], [["1", "path"]]),
    ([1], [], [["true", "path"]]), ([1], [], [["17", "path"]]),
])
def test_cli_rejects_ambiguous_selections(replay, verify, pdfs):
    with pytest.raises(bundle.BundleError):
        cli.selections(replay, verify, pdfs)


def test_cli_groups_independent_pdf_inputs_by_version():
    rows = cli.selections([2], [1], [["2", "a.pdf"], ["2", "b.pdf"]])
    assert rows == (ops.Selection(1, False), ops.Selection(2, True, (Path("a.pdf"), Path("b.pdf"))))


def test_cli_append_and_no_overwrite(setup, tmp_path, capsys):
    source, directory, index, _, _ = setup
    index_path = tmp_path / "old.json"
    index_path.write_bytes(index)
    candidate_path = tmp_path / "candidate.zip"
    candidate_path.write_bytes(create_archive(source, "new"))
    destination = tmp_path / "new"
    args = ["append", str(directory), str(index_path), str(candidate_path), str(destination)]
    assert cli.main(args) == 0
    assert cli.main(args) == 2
    assert history.verify_history(destination, (destination / ops.INDEX_NAME).read_bytes())[
        "version_count"] == 4
    captured = capsys.readouterr()
    assert "New history created" in captured.out
    assert str(tmp_path) not in captured.err


@pytest.mark.parametrize("mismatch,counts,expected", [
    ([1], {}, 6), ([], {"pdf_set_mismatch": 1}, 3),
    ([], {"incomplete": 1, "consistent_with_review_flags": 2}, 4),
    ([], {"consistent_with_review_flags": 1}, 5), ([], {}, 0),
])
def test_exit_status_precedence(mismatch, counts, expected):
    report = {"receipt_mismatch_versions": mismatch,
              "status_counts": {**dict.fromkeys(ops.STATUS_NAMES, 0), **counts}}
    assert ops.exit_status(report) == expected
