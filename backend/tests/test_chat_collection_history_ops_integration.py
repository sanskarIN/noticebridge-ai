"""Fresh history replay with the actual independent collection audit modules."""

import json

import pytest
from test_chat_collection_bundle_integration import artifacts as artifacts
from test_chat_collection_bundle_integration import assembled as assembled

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_bundle_archive as archive
from noticebridge import chat_collection_bundle_history as history
from noticebridge import chat_collection_bundle_history_ops as ops
from noticebridge import chat_collection_bundle_history_ops_cli as cli
from noticebridge.chat_collection_bundle_inspect import inspect_collection


@pytest.fixture
def real_history(assembled, tmp_path):
    root, pdfs, _ = assembled
    directory = tmp_path / "history"
    directory.mkdir()
    manifest = bundle.create_manifest(root)
    receipt = bundle.canonical_json(bundle.verify_bundle(root, manifest,
        inspect_collection, pdfs=pdfs))
    checked = archive.pack_archive(root, manifest, receipt=receipt)
    (directory / history.filename(1)).write_bytes(checked)
    no_pdf_receipt = bundle.canonical_json(bundle.verify_bundle(root, manifest, inspect_collection))
    unchecked = archive.pack_archive(root, manifest, receipt=no_pdf_receipt)
    (directory / history.filename(2)).write_bytes(unchecked)
    index = history.create_history(directory)
    return directory, index, pdfs, checked, unchecked


def test_replay_real_audits_preserves_distinction_between_pdf_check_modes(real_history):
    directory, index, pdfs, _, _ = real_history
    report = ops.replay_history(directory, index, (
        ops.Selection(1, pdfs=tuple(pdfs)), ops.Selection(2),
    ), inspect_collection)
    assert report["all_replayed_observations_match"] is True
    assert report["versions"][0]["status"] == "consistent_with_review_flags"
    assert report["versions"][1]["status"] == "incomplete"
    assert report["versions"][0]["pdf_byte_set_matches"] is True
    assert report["versions"][1]["pdf_byte_set_matches"] is None
    assert not report["retrieval_replayed"]
    assert not report["native_extraction_replayed"]
    assert b"Application fee" not in bundle.canonical_json(report)


def test_replay_with_changed_pdf_selection_detects_observation_change(real_history, tmp_path):
    directory, index, pdfs, _, _ = real_history
    wrong = tmp_path / "wrong.pdf"
    wrong.write_bytes(b"%PDF-1.7\nWrong fictional bytes")
    report = ops.replay_history(directory, index, (ops.Selection(1, pdfs=(pdfs[0], wrong)),),
                                inspect_collection)
    assert report["receipt_mismatch_versions"] == [1]
    assert report["versions"][0]["pdf_byte_set_matches"] is False
    assert report["versions"][0]["status"] == "pdf_set_mismatch"
    assert ops.exit_status(report) == 6


def test_actual_cli_history_replays_then_rejects_output_overwrite(real_history, tmp_path):
    directory, index, pdfs, _, _ = real_history
    index_path = tmp_path / "history.json"
    index_path.write_bytes(index)
    output = tmp_path / "audit.json"
    args = ["audit", str(directory), str(index_path), "--replay", "1", "--replay", "2",
            "--pdf", "1", str(pdfs[0]), "--pdf", "1", str(pdfs[1]), "--output", str(output)]
    assert cli.main(args) == 4
    assert json.loads(output.read_bytes())["all_replayed_observations_match"] is True
    old = output.read_bytes()
    assert cli.main(args) == 2
    assert output.read_bytes() == old
