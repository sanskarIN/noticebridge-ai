"""Repository integration tests using the established real collection audit fixture."""

import json

import pytest
from test_chat_collection_audit import artifacts as artifacts
from test_chat_collection_audit import encode

from noticebridge import chat_collection_audit as audit
from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_bundle_cli as cli
from noticebridge.chat_collection_bundle_inspect import inspect_collection
from noticebridge.chat_collection_overlap import recompute_overlap
from noticebridge.chat_collection_quality_audit import recompute_quality
from noticebridge.chat_collection_question_audit import recompute_brief
from noticebridge.chat_collection_reference_audit import recompute_reference_index
from noticebridge.chat_collection_usage_audit import recompute_usage


@pytest.fixture
def assembled(artifacts, tmp_path):
    snapshot_wire, packet_wire, pdfs = artifacts
    raw = encode(snapshot_wire)
    snapshot = audit.parse_snapshot(raw)
    ids = snapshot.ids
    root = tmp_path / "bundle"
    root.mkdir()
    contents = {
        "snapshot": snapshot_wire,
        "packet": packet_wire,
        "quality": recompute_quality(snapshot, ids),
        "references": recompute_reference_index(snapshot, ids),
        "overlap": recompute_overlap(snapshot, {
            "documentIds": ids, "minimumLength": 1, "physicalPage": None,
        }),
        "usage": recompute_usage(packet_wire, snapshot, ids),
        "question_brief": recompute_brief(packet_wire, snapshot, 0, 0),
    }
    for role, value in contents.items():
        (root / bundle.ARTIFACTS[role].filename).write_bytes(encode(value))
    return root, pdfs, snapshot


def verify(root, pdfs):
    return bundle.verify_bundle(root, bundle.create_manifest(root), inspect_collection, pdfs=pdfs)


def test_recompute_all_real_artifacts(assembled):
    root, pdfs, _ = assembled
    report = verify(root, pdfs)
    assert report["status"] == "consistent_with_review_flags"
    assert report["documents"] == 2
    assert report["question_turns"] == 1
    assert report["pdf_byte_set_matches"] is True
    assert report["native_coverage_limited"] is True
    assert not report["missing_required_roles"]
    assert not report["limited_scope_roles"]
    assert {check["role"] for check in report["checks"]} == {
        "snapshot", "packet", "quality", "references", "overlap", "usage", "question_brief",
    }
    serialized = bundle.canonical_json(report)
    for private in (b"Private note", b"INR 500", b"INR 350", b"Application fee", b"a.pdf"):
        assert private not in serialized


@pytest.mark.parametrize("role,field,value", [
    ("quality", "flagged_fragments", 1000),
    ("references", "total_occurrences", 1000),
    ("overlap", "shared_groups", 1000),
    ("usage", "citations", 1000),
    ("packet", "authority_verified", True),
    ("question_brief", "authority_verified", True),
])
def test_repinning_forged_report_does_not_make_it_valid(assembled, role, field, value):
    root, pdfs, _ = assembled
    path = root / bundle.ARTIFACTS[role].filename
    row = json.loads(path.read_bytes())
    row[field] = value
    path.write_bytes(encode(row))
    with pytest.raises(audit.AuditError):
        verify(root, pdfs)


def test_legitimate_narrow_scope_not_promoted_to_full_coverage(assembled):
    root, pdfs, snapshot = assembled
    (root / "quality.json").write_bytes(encode(recompute_quality(snapshot, snapshot.ids[:1])))
    (root / "overlap.json").write_bytes(encode(recompute_overlap(snapshot, {
        "documentIds": snapshot.ids, "minimumLength": 2, "physicalPage": 1,
    })))
    report = verify(root, pdfs)
    assert report["status"] == "incomplete"
    assert report["limited_scope_roles"] == ["overlap", "quality"]


def test_wrong_question_report_role_rejected(assembled):
    root, pdfs, _ = assembled
    (root / "question-brief.json").rename(root / "question-difference.json")
    with pytest.raises(bundle.BundleError):
        verify(root, pdfs)


def test_pdf_bytes_checked_independently(assembled):
    root, pdfs, _ = assembled
    assert verify(root, None)["status"] == "incomplete"
    assert verify(root, pdfs[:1])["status"] == "pdf_set_mismatch"
    assert verify(root, pdfs[::-1])["pdf_byte_set_matches"] is True


def test_cli_pins_audits_and_refuses_overwrite(assembled, tmp_path, capsys):
    root, pdfs, _ = assembled
    manifest = tmp_path / "manifest.json"
    output = tmp_path / "audit.json"
    pin = ["pin", str(root), "--output", str(manifest)]
    assert cli.main(pin) == 0
    pinned = manifest.read_bytes()
    assert cli.main(pin) == 2
    args = ["verify", str(root), str(manifest), "--output", str(output),
            "--expect-manifest-sha256", bundle.digest(pinned)]
    assert cli.main(args + ["--pdf", str(pdfs[0]), "--pdf", str(pdfs[1])]) == 5
    saved = output.read_bytes()
    assert json.loads(saved)["expected_manifest_digest_matched"] is True
    assert cli.main(args) == 2
    assert output.read_bytes() == saved
    output.unlink()
    assert cli.main(args) == 4
    output.unlink()
    assert cli.main(args + ["--pdf", str(pdfs[0])]) == 3
    captured = capsys.readouterr()
    assert "Private note" not in captured.out + captured.err
    assert str(root) not in captured.out + captured.err
    assert "INR 500" not in captured.out + captured.err


def test_cli_reserved_artifact_names(assembled):
    root, _, _ = assembled
    target = root / "labels.json"
    assert cli.main(["pin", str(root), "--output", str(target)]) == 2
    assert not target.exists()


def test_cli_manifest_diff(assembled, tmp_path, capsys):
    root, _, _ = assembled
    baseline = tmp_path / "baseline.json"
    candidate = tmp_path / "candidate.json"
    output = tmp_path / "difference.json"
    assert cli.main(["pin", str(root), "--output", str(baseline)]) == 0
    (root / "question-brief.json").unlink()
    assert cli.main(["pin", str(root), "--output", str(candidate)]) == 0
    args = ["diff", str(baseline), str(candidate), "--output", str(output)]
    assert cli.main(args) == 0
    report = json.loads(output.read_bytes())
    assert report["counts"]["removed"] == 1
    assert report["artifact_bytes_verified"] is False
    assert cli.main(args) == 2
    assert "Private note" not in capsys.readouterr().out


def test_evaluation_labels_and_metrics_recomputed(assembled):
    from noticebridge import chat_collection_evaluation_audit as evaluation

    root, pdfs, snapshot = assembled
    source_id = snapshot.ids[0]
    source = snapshot.sources[source_id]
    fragment = source.fragments[(1, 1)]
    labels_raw = encode({
        "format": "noticebridge-collection-retrieval-labels",
        "version": 1,
        "policy": evaluation.LABEL_POLICY,
        "authority_verified": False,
        "source_ids": snapshot.ids,
        "cases": [{
            "document_id": source_id,
            "question": "Application fee on page 1?",
            "include_context": False,
            "label": "evidence",
            "note": "Private evaluation note",
            "expected": [{"page": 1, "ordinal": 1, "text_sha256": fragment.text_sha256}],
        }],
    })
    (root / "labels.json").write_bytes(labels_raw)
    report = verify(root, pdfs)
    assert "labels_without_recorded_evaluation" in report["incomplete_reasons"]
    labels = evaluation.parse_labels(labels_raw, snapshot)
    scored = evaluation.score(labels[0], source, [{"page": 1, "ordinal": 1}])
    report_wire = {
        "format": "noticebridge-collection-retrieval-evaluation",
        "version": 1,
        "policy": evaluation.LABEL_POLICY,
        "authority_verified": False,
        "labels_sha256": bundle.digest(labels_raw),
        "metrics": evaluation.summarize([scored]),
        "observations": [scored.evaluation_wire()],
    }
    (root / "evaluation.json").write_bytes(encode(report_wire))
    result = verify(root, pdfs)
    assert result["human_label_independence_verified"] is False
    assert result["answer_accuracy_verified"] is False
    assert "evaluation" in {item["role"] for item in result["checks"]}
    assert "labels_without_recorded_evaluation" not in result["incomplete_reasons"]
    assert b"Private evaluation note" not in bundle.canonical_json(result)
    report_wire["metrics"]["microRecall"] = 0
    (root / "evaluation.json").write_bytes(encode(report_wire))
    with pytest.raises(audit.AuditError):
        verify(root, pdfs)


def test_label_change_requires_new_evaluation(assembled):
    from noticebridge import chat_collection_evaluation_audit as evaluation

    root, pdfs, snapshot = assembled
    labels = {
        "format": "noticebridge-collection-retrieval-labels",
        "version": 1,
        "policy": evaluation.LABEL_POLICY,
        "authority_verified": False,
        "source_ids": snapshot.ids,
        "cases": [{"document_id": snapshot.ids[0], "question": "Unavailable value?",
                   "include_context": False, "label": "no_expected_match", "note": "",
                   "expected": []}],
    }
    raw = encode(labels)
    label_path = root / "labels.json"
    label_path.write_bytes(raw)
    parsed = evaluation.parse_labels(raw, snapshot)
    observation = evaluation.score(parsed[0], snapshot.sources[snapshot.ids[0]], [])
    (root / "evaluation.json").write_bytes(encode({
        "format": "noticebridge-collection-retrieval-evaluation",
        "version": 1,
        "policy": evaluation.LABEL_POLICY,
        "authority_verified": False,
        "labels_sha256": bundle.digest(raw),
        "metrics": evaluation.summarize([observation]),
        "observations": [observation.evaluation_wire()],
    }))
    assert "evaluation" in {item["role"] for item in verify(root, pdfs)["checks"]}
    labels["cases"][0]["note"] = "Independent review pending"
    label_path.write_bytes(encode(labels))
    with pytest.raises(audit.AuditError):
        verify(root, pdfs)


def test_receipt_cli_replays_real_audits_and_checks_pdf_selection(assembled, tmp_path, capsys):
    root, pdfs, _ = assembled
    manifest = tmp_path / "manifest.json"
    saved = tmp_path / "saved.json"
    checked = tmp_path / "receipt-check.json"
    replay = tmp_path / "replay.json"
    manifest.write_bytes(bundle.create_manifest(root))
    saved.write_bytes(bundle.canonical_json(verify(root, pdfs)))
    check_args = ["check-receipt", str(saved), str(manifest), "--output", str(checked),
                  "--expect-receipt-sha256", bundle.digest(saved.read_bytes())]
    assert cli.main(check_args) == 0
    result = json.loads(checked.read_bytes())
    assert result["receipt_structure_consistent"] is True
    assert result["artifact_bytes_verified"] is False
    assert cli.main(check_args) == 2
    args = ["replay", str(root), str(saved), str(manifest), "--output", str(replay)]
    assert cli.main(args) == 2
    assert not replay.exists()
    assert cli.main(args + ["--pdf", str(pdfs[1]), "--pdf", str(pdfs[0])]) == 5
    value = json.loads(replay.read_bytes())
    assert value["observations_match"] is True
    assert value["saved_observations_recomputed"] is True
    assert value["pdf_byte_set_matches"] is True
    assert value["historical_pdf_selection_identity_verified"] is False
    replay.unlink()
    assert cli.main(args + ["--pdf", str(pdfs[0])]) == 6
    value = json.loads(replay.read_bytes())
    assert value["observations_match"] is False
    assert value["replayed_status"] == "pdf_set_mismatch"
    assert "pdf_byte_set_matches" in value["changed_summary_fields"]
    captured = capsys.readouterr()
    assert "INR 500" not in captured.out + captured.err
    assert str(root) not in captured.out + captured.err


def test_cli_receipt_replay_rejects_repinning(assembled, tmp_path):
    root, pdfs, _ = assembled
    manifest = tmp_path / "manifest.json"
    saved = tmp_path / "saved.json"
    output = tmp_path / "replay.json"
    manifest.write_bytes(bundle.create_manifest(root))
    saved.write_bytes(bundle.canonical_json(verify(root, pdfs)))
    (root / "question-brief.json").unlink()
    args = ["replay", str(root), str(saved), str(manifest), "--output", str(output),
            "--pdf", str(pdfs[0]), "--pdf", str(pdfs[1])]
    assert cli.main(args) == 2
    assert not output.exists()
    manifest.write_bytes(bundle.create_manifest(root))
    assert cli.main(args) == 2
    assert not output.exists()


def test_cli_receipt_checks_do_not_publish_reserved_artifact(assembled, tmp_path):
    root, pdfs, _ = assembled
    manifest = tmp_path / "manifest.json"
    saved = tmp_path / "saved.json"
    manifest.write_bytes(bundle.create_manifest(root))
    saved.write_bytes(bundle.canonical_json(verify(root, pdfs)))
    # Replaying must not mutate the recognized input inventory.
    target = root / "labels.json"
    args = ["replay", str(root), str(saved), str(manifest), "--output", str(target),
            "--pdf", str(pdfs[0]), "--pdf", str(pdfs[1])]
    assert cli.main(args) == 2
    assert not target.exists()


def test_archive_real_audit_without_extraction(assembled, tmp_path):
    from noticebridge import chat_collection_bundle_archive as archive
    from noticebridge import chat_collection_bundle_archive_cli as archive_cli

    root, pdfs, _ = assembled
    manifest = bundle.create_manifest(root)
    original = verify(root, pdfs)
    saved = bundle.canonical_json(original)
    raw = archive.pack_archive(root, manifest, receipt=saved)
    result = archive.audit_archive(raw, inspect_collection, pdfs=pdfs)
    assert result["audit"] == original
    replay = archive.audit_archive(raw, inspect_collection, pdfs=pdfs, replay=True)
    assert replay["audit"]["observations_match"] is True
    path = tmp_path / "archive.zip"
    path.write_bytes(raw)
    output = tmp_path / "archive-audit.json"
    args = ["verify", str(path), "--output", str(output),
            "--pdf", str(pdfs[0]), "--pdf", str(pdfs[1])]
    assert archive_cli.main(args) == 5
    assert json.loads(output.read_bytes())["audit"] == original
    output.unlink()
    args[0] = "replay"
    assert archive_cli.main(args) == 5
    assert json.loads(output.read_bytes())["audit"]["observations_match"] is True
    assert b"Private note" not in output.read_bytes()


def test_archive_repinning_invalid_real_audit_fails_recomputation(assembled):
    from noticebridge import chat_collection_bundle_archive as archive

    root, pdfs, _ = assembled
    quality_path = root / "quality.json"
    quality = json.loads(quality_path.read_bytes())
    quality["flagged_fragments"] = 10000
    quality_path.write_bytes(encode(quality))
    raw = archive.pack_archive(root, bundle.create_manifest(root))
    # A correct new pin proves only that the archive contains these bytes.
    assert archive.inspect_archive(raw)["artifact_bytes_verified"] is True
    with pytest.raises(audit.AuditError):
        archive.audit_archive(raw, inspect_collection, pdfs=pdfs)


def test_archive_history_reports_real_manifest_changes(assembled, tmp_path):
    from noticebridge import chat_collection_bundle_archive as archive
    from noticebridge import chat_collection_bundle_history as history

    root, pdfs, _ = assembled
    directory = tmp_path / "history"
    directory.mkdir()
    manifest = bundle.create_manifest(root)
    saved = bundle.canonical_json(verify(root, pdfs))
    (directory / history.filename(1)).write_bytes(
        archive.pack_archive(root, manifest, receipt=saved),
    )
    (root / "question-brief.json").unlink()
    manifest = bundle.create_manifest(root)
    saved = bundle.canonical_json(verify(root, pdfs))
    (directory / history.filename(2)).write_bytes(
        archive.pack_archive(root, manifest, receipt=saved),
    )
    index = history.create_history(directory)
    result = history.verify_history(directory, index)
    assert result["versions_with_receipt"] == 2
    assert result["transitions"][0]["changed_roles"] == [
        {"role": "question_brief", "state": "removed"},
    ]
    assert result["previous_audits_reused"] is False
    assert result["saved_observations_recomputed"] is False
