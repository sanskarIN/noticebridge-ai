"""Private blinded PDF source handoffs: integrity, ZIP safety and reproducibility."""

from __future__ import annotations

import copy
import io
import json
import os
import stat
import zipfile
from pathlib import Path

import pytest

from noticebridge.review_handoff import (
    HANDOFF_KIND,
    HANDOFF_VERSION,
    HandoffError,
    create_handoff,
    handoff_summary,
    open_handoff,
    read_regular_private,
    write_private_archive,
)
from noticebridge.review_packets import validate_packet
from noticebridge.review_wire import canonical_bytes, digest

ROOT = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


@pytest.fixture
def sources():
    first = b"%PDF-1.4\n% original fictional notice for independent review\n%%EOF\n"
    second = b"%PDF-1.4\n% revised fictional notice for independent review\n%%EOF\n"
    packet = json.loads(ROOT.read_text(encoding="utf-8"))
    packet["source_fingerprints"] = {"original": digest(first), "revised": digest(second)}
    validate_packet(packet)
    return packet, first, second


@pytest.fixture
def handoff(sources):
    return create_handoff(*sources)


def rezip(
    data: bytes,
    overrides=None,
    *,
    compression=zipfile.ZIP_STORED,
    duplicates=(),
    omit=(),
    extra=None,
    flags=None,
):
    """Rebuild a deliberately malformed archive for a single trust-boundary test."""
    overrides = overrides or {}
    with zipfile.ZipFile(io.BytesIO(data), "r") as original:
        pieces = {name: original.read(name) for name in original.namelist()}
    pieces.update(overrides)
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", compression=compression) as output:
        for name, value in pieces.items():
            if name in omit:
                continue
            info = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            info.compress_type = compression
            if flags is not None:
                info.create_system = 3
                info.external_attr = flags << 16
            output.writestr(info, value)
        for name in duplicates:
            output.writestr(name, pieces[name])
        if extra is not None:
            output.writestr(*extra)
    return result.getvalue()


def test_round_trip_preserves_source_bytes_exactly(sources, handoff):
    packet, original, revised = sources
    manifest, restored, pdfs = open_handoff(handoff)
    assert restored == packet
    assert pdfs == {"original": original, "revised": revised}
    assert manifest["kind"] == HANDOFF_KIND
    assert manifest["schema_version"] == HANDOFF_VERSION


def test_handoff_is_deterministic_and_has_no_paths_or_caller_names(sources):
    first = create_handoff(*sources)
    assert first == create_handoff(*sources)
    with zipfile.ZipFile(io.BytesIO(first)) as archive:
        assert sorted(archive.namelist()) == sorted(
            [
                "manifest.json",
                "packet.json",
                "original.pdf",
                "revised.pdf",
            ]
        )
        assert all(entry.date_time == (2020, 1, 1, 0, 0, 0) for entry in archive.infolist())
        assert all(entry.compress_type == zipfile.ZIP_STORED for entry in archive.infolist())


def test_summary_never_contains_private_source_text(handoff):
    summary = handoff_summary(handoff)
    encoded = json.dumps(summary)
    assert summary["review_case_count"] >= 1
    assert summary["issuer_authority_verified"] is False
    assert summary["distribution_permission_verified"] is False
    assert "source_references" not in encoded
    assert "quote" not in encoded
    assert "reviewer_pseudonym" not in encoded


@pytest.mark.parametrize("role", ["original", "revised"])
def test_replacing_pdf_changes_fingerprint(sources, role):
    packet, original, revised = sources
    value = {"original": original, "revised": revised}
    value[role] += b"modified"
    with pytest.raises(HandoffError, match="source bytes"):
        create_handoff(packet, value["original"], value["revised"])


@pytest.mark.parametrize("role", ["original", "revised"])
def test_packet_refuses_altered_expected_pdf_hash(sources, role):
    packet, original, revised = sources
    packet = copy.deepcopy(packet)
    packet["source_fingerprints"][role] = "a" * 64
    with pytest.raises(HandoffError, match="source bytes"):
        create_handoff(packet, original, revised)


@pytest.mark.parametrize("invalid", [b"", b"not pdf", b"x%PDF-1.4", b"0" * (10 * 1024 * 1024 + 1)])
def test_invalid_original_pdf_rejected(sources, invalid):
    packet, _, revised = sources
    with pytest.raises(HandoffError):
        create_handoff(packet, invalid, revised)


@pytest.mark.parametrize("invalid", ["", "abc", 100, [], {}, None])
def test_invalid_payload_type_rejected(sources, invalid):
    packet, _, revised = sources
    with pytest.raises(HandoffError):
        create_handoff(packet, invalid, revised)


def test_packet_rejects_leaked_prediction_fields(sources):
    packet, original, revised = sources
    packet = copy.deepcopy(packet)
    packet["private_coordinator_key"] = {"machine_status": "confirmed_change"}
    with pytest.raises(HandoffError, match="packet"):
        create_handoff(packet, original, revised)


@pytest.mark.parametrize("name", ["packet.json", "manifest.json", "original.pdf", "revised.pdf"])
def test_missing_required_member_rejected(handoff, name):
    with pytest.raises(HandoffError, match="four unique"):
        open_handoff(rezip(handoff, omit=(name,)))


@pytest.mark.parametrize("name", ["packet.json", "manifest.json", "original.pdf", "revised.pdf"])
def test_duplicate_member_rejected(handoff, name):
    with pytest.warns(UserWarning, match="Duplicate name"):
        corrupt = rezip(handoff, duplicates=(name,))
    with pytest.raises(HandoffError, match="four unique"):
        open_handoff(corrupt)


@pytest.mark.parametrize(
    "member",
    [
        ("../secret.pdf", b"%PDF-1.4"),
        ("/tmp/original.pdf", b"%PDF-1.4"),
        ("coordinator-key.json", b"{}"),
        ("evil\\name.pdf", b"%PDF-1.4"),
        ("notes.txt", b"private"),
        ("a/b/c", b"hello"),
    ],
)
def test_unknown_or_traversing_member_rejected(handoff, member):
    with pytest.raises(HandoffError, match="four unique"):
        open_handoff(rezip(handoff, extra=member))


@pytest.mark.parametrize("name", ["original.pdf", "revised.pdf", "packet.json"])
def test_any_changed_member_rejected(handoff, name):
    with pytest.raises(HandoffError):
        open_handoff(rezip(handoff, overrides={name: b"tampered"}))


def test_manifest_order_does_not_change_binding(handoff):
    with zipfile.ZipFile(io.BytesIO(handoff)) as z:
        manifest = json.loads(z.read("manifest.json"))
    manifest["members"].reverse()
    with pytest.raises(HandoffError, match="inventory"):
        open_handoff(
            rezip(
                handoff,
                overrides={
                    "manifest.json": canonical_bytes(manifest) + b"\n",
                },
            )
        )


@pytest.mark.parametrize(
    "key",
    [
        "private_coordinator_key_included",
        "machine_labels_included",
        "issuer_authority_verified",
        "reviewer_identity_verified",
        "distribution_permission_verified",
    ],
)
def test_import_cannot_claim_unverified_authority(handoff, key):
    with zipfile.ZipFile(io.BytesIO(handoff)) as z:
        manifest = json.loads(z.read("manifest.json"))
    manifest[key] = True
    with pytest.raises(HandoffError, match="unsupported authority"):
        open_handoff(
            rezip(
                handoff,
                overrides={
                    "manifest.json": canonical_bytes(manifest) + b"\n",
                },
            )
        )


def test_requires_manual_review_flag_cannot_be_disabled(handoff):
    with zipfile.ZipFile(io.BytesIO(handoff)) as z:
        manifest = json.loads(z.read("manifest.json"))
    manifest["requires_independent_manual_review"] = False
    with pytest.raises(HandoffError, match="authority"):
        open_handoff(
            rezip(
                handoff,
                overrides={
                    "manifest.json": canonical_bytes(manifest) + b"\n",
                },
            )
        )


def test_zip_deflate_is_rejected_even_when_content_matches(handoff):
    with pytest.raises(HandoffError, match="compressed"):
        open_handoff(rezip(handoff, compression=zipfile.ZIP_DEFLATED))


@pytest.mark.parametrize("mode", [stat.S_IFLNK | 0o777, stat.S_IFDIR | 0o700, stat.S_IFCHR | 0o600])
def test_zip_non_regular_files_rejected(handoff, mode):
    with pytest.raises(HandoffError, match="non-regular"):
        open_handoff(rezip(handoff, flags=mode))


@pytest.mark.parametrize("payload", [b"", b"\x00", b"not a zip", b"PK", b"x" * 200])
def test_non_zip_and_empty_archives_fail_closed(payload):
    with pytest.raises(HandoffError):
        open_handoff(payload)


@pytest.mark.parametrize("value", ["not bytes", None, [], {}, 1234, True])
def test_wrong_archive_type_rejected(value):
    with pytest.raises(HandoffError):
        open_handoff(value)


def test_private_writer_has_atomic_no_overwrite(handoff, tmp_path):
    output = tmp_path / "handoff.zip"
    assert write_private_archive(output, handoff) == digest(handoff)
    assert read_regular_private(output, cap=len(handoff) + 1) == handoff
    with pytest.raises(HandoffError, match="exists"):
        write_private_archive(output, handoff)
    assert output.read_bytes() == handoff
    if os.name == "posix":
        assert stat.S_IMODE(output.stat().st_mode) == 0o600


def test_private_writer_rejects_existing_symlink(handoff, tmp_path):
    secret = tmp_path / "secret.zip"
    secret.write_bytes(b"DO NOT MODIFY")
    link = tmp_path / "out.zip"
    link.symlink_to(secret)
    with pytest.raises(HandoffError, match="exists"):
        write_private_archive(link, handoff)
    assert secret.read_bytes() == b"DO NOT MODIFY"


def test_private_reader_rejects_symlink(handoff, tmp_path):
    path = tmp_path / "in.zip"
    path.write_bytes(handoff)
    symlink = tmp_path / "link.zip"
    symlink.symlink_to(path)
    with pytest.raises(HandoffError, match="regular"):
        read_regular_private(symlink, cap=len(handoff) + 1)


def test_private_reader_rejects_directory(tmp_path):
    with pytest.raises(HandoffError, match="regular"):
        read_regular_private(tmp_path, cap=100)


def test_private_reader_rejects_oversized_file(tmp_path):
    path = tmp_path / "over.zip"
    path.write_bytes(b"x" * 129)
    with pytest.raises(HandoffError, match="bounded"):
        read_regular_private(path, cap=128)


def test_untrusted_manifest_duplicate_keys_rejected(handoff):
    with zipfile.ZipFile(io.BytesIO(handoff)) as z:
        manifest = z.read("manifest.json")
    invalid = manifest.rstrip()[:-1] + b',"kind":"faked"}\n'
    with pytest.raises(HandoffError, match="strict JSON"):
        open_handoff(rezip(handoff, overrides={"manifest.json": invalid}))


def test_exported_zip_has_restricted_member_permissions(handoff):
    with zipfile.ZipFile(io.BytesIO(handoff)) as archive:
        assert all((info.external_attr >> 16) & 0o777 == 0o600 for info in archive.infolist())


def test_stored_pdf_bytes_are_not_logged_or_substituted(sources, capsys):
    packet, original, revised = sources
    archive = create_handoff(packet, original, revised)
    manifest, restored, files = open_handoff(archive)
    assert manifest and restored and files
    assert capsys.readouterr().out == ""
    assert capsys.readouterr().err == ""
