"""Portable archive contract: byte pinning, malformed ZIPs and private restoration."""

import io
import json
import os
import stat
import warnings
import zipfile
from pathlib import Path

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_bundle_archive as archive
from noticebridge import chat_collection_bundle_archive_cli as cli

PRIVATE = b"private applicant information, never put in public summaries"
ROLES = {"snapshot", "packet", "quality", "references", "overlap", "usage"}


@pytest.fixture
def inputs(tmp_path):
    root = tmp_path / "private"
    root.mkdir()
    for role in ROLES:
        (root / bundle.ARTIFACTS[role].filename).write_bytes(PRIVATE + role.encode())
    manifest = bundle.create_manifest(root)
    receipt = bundle.canonical_json(bundle.verify_bundle(
        root, manifest, lambda files, pdfs: bundle.Inspection(
            2, False, True, tuple(bundle.Check(role) for role in files), 1,
        ), pdfs=[Path("fictional.pdf")],
    ))
    return root, manifest, receipt


def packed(inputs, *, receipt=True):
    root, manifest, saved = inputs
    return archive.pack_archive(root, manifest, receipt=saved if receipt else None)


def contents(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as stream:
        return {name: stream.read(name) for name in stream.namelist()}


def custom_zip(entries, *, change=None, comment=b"", compression=zipfile.ZIP_STORED):
    """Build a foreign ZIP independently of production encoding."""
    stream = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(stream, "w", compression=compression) as out:
            out.comment = comment
            for name, raw in entries:
                info = zipfile.ZipInfo(name, archive.ZIP_EPOCH)
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o600) << 16
                info.compress_type = compression
                if change is not None:
                    change(info)
                out.writestr(info, raw)
    return stream.getvalue()


def test_round_trip_exact_content_and_fixed_names(inputs, tmp_path):
    root, manifest, receipt = inputs
    raw = packed(inputs)
    restored = archive.read_archive(raw)
    assert restored.manifest == manifest
    assert restored.receipt == receipt
    assert restored.sha256 == bundle.digest(raw)
    assert set(restored.artifacts) == ROLES
    for role, data in restored.artifacts.items():
        assert data == (root / bundle.ARTIFACTS[role].filename).read_bytes()
    destination = tmp_path / "new"
    archive.unpack_archive(raw, destination)
    assert bundle.create_manifest(destination) == manifest
    assert (destination / archive.RECEIPT_NAME).read_bytes() == receipt
    assert (destination / archive.MANIFEST_NAME).read_bytes() == manifest
    assert archive.pack_archive(destination, manifest, receipt=receipt) == raw
    if os.name != "nt":
        assert stat.S_IMODE(destination.stat().st_mode) == 0o700
        assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in destination.iterdir())


def test_deterministic_with_unrelated_files_and_different_times(inputs):
    root, manifest, receipt = inputs
    original = packed(inputs)
    (root / "private.pdf").write_bytes(b"PDF contents not included")
    (root / "notes.txt").write_bytes(b"not part of bundle")
    (root / "folder").mkdir()
    for role in ROLES:
        os.utime(root / bundle.ARTIFACTS[role].filename, (1000, 1000))
    assert archive.pack_archive(root, manifest, receipt=receipt) == original
    assert b"PDF contents not included" not in original
    assert b"not part of bundle" not in original
    with zipfile.ZipFile(io.BytesIO(original)) as stream:
        assert stream.namelist() == sorted(stream.namelist())
        assert all(item.compress_type == zipfile.ZIP_STORED for item in stream.infolist())


def test_inspection_does_not_claim_recomputation_or_disclose_private_text(inputs):
    _, manifest, receipt = inputs
    raw = packed(inputs)
    report = archive.inspect_archive(
        raw, expected_archive_sha256=bundle.digest(raw),
        expected_manifest_sha256=bundle.digest(manifest),
        expected_receipt_sha256=bundle.digest(receipt),
    )
    assert report["artifact_bytes_verified"] is True
    assert report["canonical_archive_verified"] is True
    assert report["receipt_structure_consistent"] is True
    assert report["archive_bytes"] == len(raw)
    for key in ("authority_verified", "answer_accuracy_verified", "pdf_bytes_verified",
                "archive_authenticated", "native_extraction_replayed", "retrieval_replayed",
                "saved_observations_recomputed"):
        assert report[key] is False
    for key in ("expected_archive_digest_matched", "expected_manifest_digest_matched",
                "expected_receipt_digest_matched"):
        assert report[key] is True
    assert PRIVATE not in bundle.canonical_json(report)
    assert str(inputs[0]).encode() not in bundle.canonical_json(report)


def test_receipt_is_optional_but_expectation_requires_it(inputs):
    raw = packed(inputs, receipt=False)
    report = archive.inspect_archive(raw)
    assert report["receipt_sha256"] is None
    assert report["receipt_structure_consistent"] is None
    assert report["expected_receipt_digest_matched"] is False
    with pytest.raises(bundle.BundleError):
        archive.read_archive(raw, expected_receipt_sha256=bundle.digest(inputs[2]))
    with pytest.raises(bundle.BundleError):
        archive.pack_archive(inputs[0], inputs[1], expected_receipt_sha256="0" * 64)


@pytest.mark.parametrize("which", ["archive", "manifest", "receipt"])
@pytest.mark.parametrize("expected", ["0" * 64, "G" * 64, "a" * 63, "", True, 5])
def test_wrong_or_malformed_external_digests_rejected(inputs, which, expected):
    with pytest.raises(bundle.BundleError):
        archive.read_archive(packed(inputs), **{f"expected_{which}_sha256": expected})


@pytest.mark.parametrize("which", ["manifest", "receipt"])
def test_pack_rejects_incorrect_expected_digest(inputs, which):
    with pytest.raises(bundle.BundleError):
        archive.pack_archive(inputs[0], inputs[1], receipt=inputs[2],
                             **{f"expected_{which}_sha256": "0" * 64})


@pytest.mark.parametrize("role", sorted(ROLES))
@pytest.mark.parametrize("mutation", ["delete", "replace", "append"])
def test_pack_refuses_stale_pins(inputs, role, mutation):
    root, manifest, receipt = inputs
    path = root / bundle.ARTIFACTS[role].filename
    if mutation == "delete":
        path.unlink()
    elif mutation == "replace":
        path.write_bytes(b"x" * path.stat().st_size)
    else:
        path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(bundle.BundleError):
        archive.pack_archive(root, manifest, receipt=receipt)


@pytest.mark.parametrize("name", ["../private", "../../snapshot.json", "/etc/passwd",
                                  "C:/secret", "C:\\secret", "folder/snapshot.json",
                                  "folder/", "SNAPSHOT.JSON", "snapshot.json ",
                                  "snapshot.json:extra", "private.pdf", "unknown.json"])
def test_extra_or_path_like_members_rejected_without_writing(inputs, tmp_path, name):
    entries = contents(packed(inputs))
    entries[name] = b"unexpected"
    raw = custom_zip(sorted(entries.items()))
    dest = tmp_path / "should-not-exist"
    with pytest.raises(bundle.BundleError):
        archive.unpack_archive(raw, dest)
    assert not dest.exists()


@pytest.mark.parametrize("name", ["manifest.json", "snapshot.json", "packet.json", "quality.json",
                                  "references.json", "usage.json", "overlap.json"])
def test_missing_required_archive_members_rejected(inputs, name):
    entries = contents(packed(inputs))
    del entries[name]
    with pytest.raises(bundle.BundleError):
        archive.read_archive(custom_zip(sorted(entries.items())))


@pytest.mark.parametrize("name", ["manifest.json", "snapshot.json", "receipt.json"])
def test_duplicate_members_rejected(inputs, name):
    entries = list(contents(packed(inputs)).items())
    duplicate = next(pair for pair in entries if pair[0] == name)
    entries.append(duplicate)
    with pytest.raises(bundle.BundleError):
        archive.read_archive(custom_zip(sorted(entries)))


@pytest.mark.parametrize("name", ["snapshot.json", "packet.json", "quality.json", "overlap.json",
                                  "references.json", "usage.json"])
def test_tampered_member_even_with_valid_zip_crc_rejected(inputs, name):
    entries = contents(packed(inputs))
    entries[name] = b"!" * len(entries[name])
    with pytest.raises(bundle.BundleError):
        archive.read_archive(custom_zip(sorted(entries.items())))


@pytest.mark.parametrize("change", [
    lambda info: setattr(info, "date_time", (2026, 1, 1, 0, 0, 0)),
    lambda info: setattr(info, "external_attr", (stat.S_IFLNK | 0o777) << 16),
    lambda info: setattr(info, "external_attr", (stat.S_IFREG | 0o644) << 16),
    lambda info: setattr(info, "external_attr", (stat.S_IFIFO | 0o600) << 16),
    lambda info: setattr(info, "create_system", 0),
    lambda info: setattr(info, "comment", b"private comment"),
    lambda info: setattr(info, "extra", b"\x99\x99\x01\x00x"),
    lambda info: setattr(info, "internal_attr", 1),
    lambda info: setattr(info, "create_version", 30),
])
def test_foreign_zip_metadata_not_accepted(inputs, change):
    with pytest.raises(bundle.BundleError):
        archive.read_archive(custom_zip(list(contents(packed(inputs)).items()), change=change))


def test_noncanonical_member_order_rejected(inputs):
    entries = list(contents(packed(inputs)).items())
    with pytest.raises(bundle.BundleError):
        archive.read_archive(custom_zip(entries[::-1]))


def test_zip_comment_and_compressed_archive_rejected(inputs):
    entries = list(contents(packed(inputs)).items())
    for raw in (custom_zip(entries, comment=b"private"),
                custom_zip(entries, compression=zipfile.ZIP_DEFLATED)):
        with pytest.raises(bundle.BundleError):
            archive.read_archive(raw)


@pytest.mark.parametrize("transform", [
    lambda raw: b"prefix" + raw,
    lambda raw: raw + b"trailing bytes",
    lambda raw: raw + raw,
    lambda raw: raw[:-1],
    lambda raw: raw[:100],
    lambda raw: b"not a zip",
    lambda raw: b"",
    lambda raw: bytearray(raw),
])
def test_malformed_or_hidden_archive_data_rejected(inputs, transform):
    with pytest.raises(bundle.BundleError):
        archive.read_archive(transform(packed(inputs)))


def test_receipt_structure_cannot_be_forged_by_repacking(inputs):
    entries = contents(packed(inputs))
    receipt = json.loads(entries[archive.RECEIPT_NAME])
    receipt["authority_verified"] = True
    entries[archive.RECEIPT_NAME] = bundle.canonical_json(receipt)
    with pytest.raises(bundle.BundleError):
        archive.read_archive(custom_zip(sorted(entries.items())))
    with pytest.raises(bundle.BundleError):
        archive.pack_archive(inputs[0], inputs[1], receipt=entries[archive.RECEIPT_NAME])


def test_repinning_requires_independent_expected_digest_for_detection(inputs):
    root, old_manifest, _ = inputs
    old = packed(inputs, receipt=False)
    (root / "snapshot.json").write_bytes(b"changed but repinned")
    new_manifest = bundle.create_manifest(root)
    new = archive.pack_archive(root, new_manifest)
    assert archive.inspect_archive(new)["artifact_bytes_verified"] is True
    assert archive.inspect_archive(new)["archive_authenticated"] is False
    with pytest.raises(bundle.BundleError):
        archive.inspect_archive(new, expected_archive_sha256=bundle.digest(old))
    with pytest.raises(bundle.BundleError):
        archive.inspect_archive(new, expected_manifest_sha256=bundle.digest(old_manifest))


@pytest.mark.parametrize("existing", ["directory", "file", "populated"])
def test_restore_never_replaces_existing_destinations(inputs, tmp_path, existing):
    destination = tmp_path / "destination"
    if existing == "file":
        destination.write_bytes(b"keep")
    else:
        destination.mkdir()
        if existing == "populated":
            (destination / "keep.txt").write_bytes(b"keep")
    with pytest.raises(bundle.BundleError):
        archive.unpack_archive(packed(inputs), destination)
    if existing == "file":
        assert destination.read_bytes() == b"keep"
    elif existing == "populated":
        assert list(destination.iterdir()) == [destination / "keep.txt"]
        assert (destination / "keep.txt").read_bytes() == b"keep"
    else:
        assert list(destination.iterdir()) == []


def test_restore_rolls_back_ordinary_failure(inputs, tmp_path, monkeypatch):
    destination = tmp_path / "new"
    original = archive.os.fsync
    writes = 0

    def fail_second(fd):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise OSError("private failure")
        original(fd)

    monkeypatch.setattr(archive.os, "fsync", fail_second)
    with pytest.raises(bundle.BundleError, match="Invalid collection bundle"):
        archive.unpack_archive(packed(inputs), destination)
    assert writes == 2
    assert not destination.exists()


def test_archive_publish_no_clobber_and_temp_cleanup(tmp_path):
    path = tmp_path / "archive.zip"
    archive.publish_file(path, b"first")
    with pytest.raises(bundle.BundleError):
        archive.publish_file(path, b"second")
    assert path.read_bytes() == b"first"
    assert list(tmp_path.iterdir()) == [path]


def test_archive_publish_failure_cleans_temporary_file(tmp_path, monkeypatch):
    def no_link(*args):
        raise OSError("unsupported")

    monkeypatch.setattr(archive.os, "link", no_link)
    with pytest.raises(bundle.BundleError):
        archive.publish_file(tmp_path / "new.zip", b"data")
    assert list(tmp_path.iterdir()) == []


def test_cli_full_workflow(inputs, tmp_path, capsys):
    root, manifest, receipt = inputs
    manifest_path = tmp_path / "m.json"
    receipt_path = tmp_path / "r.json"
    manifest_path.write_bytes(manifest)
    receipt_path.write_bytes(receipt)
    path = tmp_path / "bundle.zip"
    args = ["pack", str(root), str(manifest_path), "--receipt", str(receipt_path),
            "--output", str(path), "--expect-manifest-sha256", bundle.digest(manifest)]
    assert cli.main(args) == 0
    original = path.read_bytes()
    assert cli.main(args) == 2
    assert path.read_bytes() == original
    report = tmp_path / "report.json"
    assert cli.main(["inspect", str(path), "--output", str(report),
                     "--expect-archive-sha256", bundle.digest(original)]) == 0
    assert json.loads(report.read_bytes())["artifact_bytes_verified"] is True
    destination = tmp_path / "restored"
    assert cli.main(["unpack", str(path), str(destination),
                     "--expect-receipt-sha256", bundle.digest(receipt)]) == 0
    assert bundle.create_manifest(destination) == manifest
    assert cli.main(["unpack", str(path), str(destination)]) == 2
    captured = capsys.readouterr()
    assert PRIVATE.decode() not in captured.out + captured.err
    assert str(tmp_path) not in captured.out + captured.err


def test_cli_prevents_output_using_absent_artifact_filename(inputs, tmp_path):
    root, manifest, _ = inputs
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_bytes(manifest)
    target = root / "labels.json"
    assert cli.main(["pack", str(root), str(manifest_path), "--output", str(target)]) == 2
    assert not target.exists()


def test_archive_size_limit_before_zip_parsing(inputs, monkeypatch):
    raw = packed(inputs)
    monkeypatch.setattr(archive, "MAX_ARCHIVE", len(raw) - 1)
    with pytest.raises(bundle.BundleError):
        archive.read_archive(raw)


def test_archive_file_reader_rejects_symlink(tmp_path):
    target = tmp_path / "target"
    target.write_bytes(b"data")
    link = tmp_path / "link"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(bundle.BundleError):
        archive.read_archive_file(link)


def fake_inspection(files, pdfs):
    return bundle.Inspection(
        2, False, True if pdfs else None,
        tuple(bundle.Check(role) for role in files), 1,
    )


def test_in_memory_audit_identical_to_directory_audit(inputs):
    root, manifest, receipt = inputs
    pdfs = [Path("fixture.pdf")]
    expected = bundle.verify_bundle(root, manifest, fake_inspection, pdfs=pdfs)
    raw = packed(inputs)
    current = archive.audit_archive(raw, fake_inspection, pdfs=pdfs)
    assert current["audit"] == expected
    assert current["archive_sha256"] == bundle.digest(raw)
    assert current["receipt_sha256"] == bundle.digest(receipt)
    assert current["archived_receipt_replayed"] is False
    assert PRIVATE not in bundle.canonical_json(current)
    assert current["archive_authenticated"] is False


def test_in_memory_receipt_replay_and_changed_observations(inputs):
    pdfs = [Path("fixture.pdf")]
    raw = packed(inputs)
    report = archive.audit_archive(raw, fake_inspection, pdfs=pdfs, replay=True)
    assert report["archived_receipt_replayed"] is True
    assert report["audit"]["observations_match"] is True
    assert report["audit"]["saved_observations_recomputed"] is True
    assert report["audit"]["answer_accuracy_verified"] is False

    def changed(files, pdfs):
        return bundle.Inspection(2, True, False,
                                 tuple(bundle.Check(role) for role in files), 1)

    current = archive.audit_archive(raw, changed, pdfs=pdfs, replay=True)
    assert current["audit"]["observations_match"] is False
    assert current["audit"]["replayed_status"] == "pdf_set_mismatch"
    assert "pdf_byte_set_matches" in current["audit"]["changed_summary_fields"]
    assert "native_coverage_limited" in current["audit"]["changed_summary_fields"]


def test_receipt_replay_requires_original_pdf_selection_mode(inputs):
    with pytest.raises(bundle.BundleError):
        archive.audit_archive(packed(inputs), fake_inspection, replay=True)
    with pytest.raises(bundle.BundleError):
        archive.audit_archive(packed(inputs, receipt=False), fake_inspection, replay=True)
    with pytest.raises(bundle.BundleError):
        archive.audit_archive(packed(inputs), fake_inspection, replay="true")


@pytest.mark.parametrize("action", ["drop", "add", "mutate", "bytearray", "string"])
def test_in_memory_verify_rejects_wrong_inventory_before_auditor(inputs, action):
    _, manifest, _ = inputs
    files = archive.read_archive(packed(inputs)).artifacts
    if action == "drop":
        del files["packet"]
    elif action == "add":
        files["unknown"] = b"unknown"
    elif action == "mutate":
        files["packet"] = b"x" * len(files["packet"])
    elif action == "bytearray":
        files["packet"] = bytearray(files["packet"])
    else:
        files["packet"] = files["packet"].decode()

    def never(*args):
        pytest.fail("Unpinned data reached an auditor")

    with pytest.raises(bundle.BundleError):
        bundle.verify_artifacts(files, manifest, never)


def test_in_memory_verifier_does_not_mutate_callers_mapping(inputs):
    files = archive.read_archive(packed(inputs)).artifacts
    original = dict(files)

    def inspect(received, pdfs):
        outcome = fake_inspection(received, pdfs)
        received.clear()
        return outcome

    bundle.verify_artifacts(files, inputs[1], inspect, pdfs=[Path("fixture.pdf")])
    assert original == files


@pytest.mark.parametrize("field,offset,width,value", [
    ("disk", 4, 2, 1), ("directory_disk", 6, 2, 1),
    ("local_count", 8, 2, 65535), ("count", 10, 2, 65535),
    ("size", 12, 4, 0xffffffff), ("offset", 16, 4, 0xffffffff),
    ("comment", 20, 2, 5),
])
def test_zip_preflight_rejects_forged_eocd_before_library(inputs, monkeypatch,
                                                           field, offset, width, value):
    raw = bytearray(packed(inputs))
    start = len(raw) - 22 + offset
    raw[start:start + width] = value.to_bytes(width, "little")

    def never(*args, **kwargs):
        pytest.fail(f"Invalid {field} reached ZIP parser")

    monkeypatch.setattr(archive.zipfile, "ZipFile", never)
    with pytest.raises(bundle.BundleError):
        archive.read_archive(bytes(raw))


@pytest.mark.parametrize("offset,width,value", [
    (28, 2, 65535), (30, 2, 1), (32, 2, 1), (34, 2, 1), (42, 4, 0xffffffff),
])
def test_zip_preflight_rejects_bad_central_directory_headers(inputs, offset, width, value):
    raw = bytearray(packed(inputs))
    central = int.from_bytes(raw[-6:-2], "little")
    start = central + offset
    raw[start:start + width] = value.to_bytes(width, "little")
    with pytest.raises(bundle.BundleError):
        archive.read_archive(bytes(raw))
