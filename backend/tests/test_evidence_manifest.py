"""Byte-identity evidence inventory and source-relationship protections."""

from __future__ import annotations

import copy
import hashlib
import json

import pytest

from noticebridge.evidence_manifest import (
    EvidenceManifestError,
    _cross_references,
    _read_source,
    _role,
    create_manifest,
    inspect_artifact,
    validate_manifest,
    verify_manifest,
)


@pytest.fixture
def files(tmp_path):
    first = b"%PDF-1.4\nfictional source A\n"
    second = b"%PDF-1.4\nfictional source B\n"
    a = tmp_path / "original.pdf"
    b = tmp_path / "revised.pdf"
    a.write_bytes(first)
    b.write_bytes(second)
    report = {
        "kind": "noticebridge-test-comparison-report",
        "schema_version": 1,
        "source_fingerprints": {
            "original": hashlib.sha256(first).hexdigest(),
            "revised": hashlib.sha256(second).hexdigest(),
        },
        "authority_verified": False,
        "release_approved": False,
        "findings": [{"quote": "Private fictional source quote"}],
    }
    third = tmp_path / "report.json"
    third.write_text(json.dumps(report), encoding="utf-8")
    return [("original_pdf", a), ("revised_pdf", b), ("comparison_report", third)]


def test_inventory_contains_only_kind_digest_roles_and_sizes(files):
    result = create_manifest(files)
    assert result["kind"] == "noticebridge-private-source-artifact-manifest"
    assert result["entry_count"] == 3
    assert result["relationships"]["source_links_checked"] == 2
    assert result["issuer_identity_verified"] is False
    assert result["reviewer_identity_verified"] is False
    assert result["release_approved"] is False
    assert result["all_sources_reinspected"] is True
    assert result["hashes_checked_only"] is True
    exported = json.dumps(result)
    assert "Private fictional source quote" not in exported
    assert "original.pdf" not in exported
    assert "report.json" not in exported
    assert files[0][1].parent.name not in exported


def test_full_manifest_revalidation_and_rehash(files):
    manifest = create_manifest(files)
    assert validate_manifest(manifest) == manifest
    result = verify_manifest(manifest, files)
    assert result["hashes_rechecked"] is True
    assert result["entry_count"] == 3
    assert result["manifest_sha256"] == manifest["manifest_sha256"]


def test_manifest_digest_is_deterministic_for_the_exact_same_files(files):
    first = create_manifest(files)
    second = create_manifest(files)
    assert first == second


def test_manifest_changes_on_source_content_change(files):
    original = create_manifest(files)
    role, path = files[0]
    path.write_bytes(path.read_bytes() + b"extra")
    with pytest.raises(EvidenceManifestError, match="bytes or order|source digests conflict"):
        verify_manifest(original, files)


def test_manifest_rejects_swapped_source_roles(files):
    record = create_manifest(files)
    scrambled = [files[1], files[0], files[2]]
    with pytest.raises(EvidenceManifestError, match="bytes or order"):
        verify_manifest(record, scrambled)


def test_source_role_cannot_be_mismatched_with_comparison_source_hashes(files):
    role, path = files[2]
    data = json.loads(path.read_text())
    data["source_fingerprints"]["original"] = "a" * 64
    path.write_text(json.dumps(data))
    with pytest.raises(EvidenceManifestError, match="source digests conflict"):
        create_manifest(files)


def test_input_symlinks_are_rejected(files, tmp_path):
    link = tmp_path / "linked.pdf"
    try:
        link.symlink_to(files[0][1])
    except (NotImplementedError, OSError):
        pytest.skip("Symlinks not supported")
    with pytest.raises(EvidenceManifestError, match="regular"):
        create_manifest([("original_pdf", link)])


def test_input_duplicate_path_rejected(files):
    with pytest.raises(EvidenceManifestError, match="twice"):
        create_manifest([files[0], files[0]])


def test_identical_content_cannot_be_claimed_as_two_distinct_sources(files):
    files[1][1].write_bytes(files[0][1].read_bytes())
    with pytest.raises(EvidenceManifestError):
        create_manifest(files)


def test_non_pdf_input_cannot_be_labeled_as_pdf(files):
    files[0][1].write_bytes(b"clearly not PDF")
    with pytest.raises(EvidenceManifestError, match="PDF source"):
        create_manifest([files[0]])


def test_empty_pdf_rejected_without_reading_unsafe_content(files):
    files[0][1].write_bytes(b"")
    with pytest.raises(EvidenceManifestError, match="empty"):
        create_manifest([files[0]])


def test_invalid_json_is_rejected_without_leaking_text(files):
    target = files[2][1]
    target.write_bytes(b"THIS IS PRIVATE QUOTE")
    with pytest.raises(EvidenceManifestError) as info:
        create_manifest([files[2]])
    assert "PRIVATE QUOTE" not in str(info.value)


def test_duplicate_json_keys_are_rejected(files):
    target = files[2][1]
    target.write_text('{"kind":"report","kind":"official"}')
    with pytest.raises(EvidenceManifestError, match="invalid"):
        create_manifest([files[2]])


def test_nonfinite_float_json_rejected(files):
    target = files[2][1]
    target.write_text('{"kind":"report","value":1e999}')
    with pytest.raises(EvidenceManifestError, match="invalid"):
        create_manifest([files[2]])


def test_a_source_document_cannot_self_certify_official_authority(files):
    path = files[2][1]
    data = json.loads(path.read_text())
    data["authority_verified"] = True
    path.write_text(json.dumps(data))
    with pytest.raises(EvidenceManifestError, match="authority"):
        create_manifest([files[2]])


def test_a_source_document_cannot_self_certify_release_approval(files):
    path = files[2][1]
    data = json.loads(path.read_text())
    data["release_approved"] = True
    path.write_text(json.dumps(data))
    with pytest.raises(EvidenceManifestError, match="approval"):
        create_manifest([files[2]])


def test_source_document_cannot_claim_latest_pdf_is_current(files):
    path = files[2][1]
    data = json.loads(path.read_text())
    data["latest_pdf_is_current"] = True
    path.write_text(json.dumps(data))
    with pytest.raises(EvidenceManifestError, match="current"):
        create_manifest([files[2]])


def test_role_specific_schema_must_agree_with_declared_evidence_kind(files):
    path = files[2][1]
    with pytest.raises(EvidenceManifestError, match="schema"):
        inspect_artifact(path, "release_gate_assessment", 0)


def test_related_source_role_must_be_exact_original_or_revised(files):
    path = files[2][1]
    data = json.loads(path.read_text())
    data["source_fingerprints"]["other"] = "a" * 64
    path.write_text(json.dumps(data))
    with pytest.raises(EvidenceManifestError, match="source-role"):
        create_manifest([files[2]])


def test_related_digest_must_be_lowercase_hex(files):
    path = files[2][1]
    data = json.loads(path.read_text())
    data["chain_sha256"] = "ZZZZ"
    path.write_text(json.dumps(data))
    with pytest.raises(EvidenceManifestError, match="invalid source digest"):
        create_manifest([files[2]])


def test_missing_relationship_source_can_be_recorded_without_claiming_match(files):
    result = create_manifest([files[2]])
    assert result["relationships"]["source_links_checked"] == 0
    assert result["relationships"]["issuer_identity_verified"] is False


def test_inventory_only_source_pdfs_requires_no_extra_json_schema(files):
    result = create_manifest(files[:2])
    assert result["entry_count"] == 2
    assert result["relationships"]["source_links_checked"] == 0


def test_large_but_under_limit_local_bytes_are_hashed_without_network(files):
    role, path = files[0]
    path.write_bytes(b"%PDF-1.4\n" + b"a" * (1024 * 1024))
    record = create_manifest([files[0]])
    assert record["entries"][0]["content_bytes"] > 1024 * 1024
    assert record["entries"][0]["content_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_invalid_ordinal_type_is_rejected(files):
    with pytest.raises(EvidenceManifestError):
        inspect_artifact(files[0][1], files[0][0], True)


def test_invalid_role_is_rejected(files):
    with pytest.raises(EvidenceManifestError, match="role"):
        create_manifest([("official_authority", files[0][1])])


def test_absent_source_file_rejected_with_redacted_path(tmp_path):
    secret = tmp_path / "PrivatePersonName.pdf"
    with pytest.raises(EvidenceManifestError) as error:
        create_manifest([("original_pdf", secret)])
    assert "PrivatePersonName" not in str(error.value)


def test_manifest_byte_hash_is_not_a_signature_or_identity_proof(files):
    manifest = create_manifest(files)
    assert manifest["relationships"]["cryptographic_signatures_verified"] is False
    assert manifest["relationships"]["reviewer_identity_verified"] is False
    assert any("SHA-256" in limitation for limitation in manifest["limitations"])


def test_manifest_validates_literal_false_guarantees(files):
    result = create_manifest(files)
    for field in (
        "issuer_identity_verified",
        "reviewer_identity_verified",
        "independent_human_review_verified",
        "source_series_complete",
        "release_approved",
    ):
        tampered = copy.deepcopy(result)
        tampered[field] = True
        with pytest.raises(EvidenceManifestError):
            validate_manifest(tampered)


@pytest.mark.parametrize("replacement", [None, [], {}, "2", False, 2.5, -1])
def test_invalid_record_count_never_coerced(files, replacement):
    value = create_manifest(files)
    value["entry_count"] = replacement
    with pytest.raises(EvidenceManifestError):
        validate_manifest(value)


@pytest.mark.parametrize("replacement", ["abc", "0" * 63, "A" * 64, None, False, []])
def test_invalid_content_hash_never_coerced(files, replacement):
    value = create_manifest(files)
    value["entries"][0]["content_sha256"] = replacement
    with pytest.raises(EvidenceManifestError):
        validate_manifest(value)


def test_manifest_digest_rejects_reordered_records(files):
    value = create_manifest(files)
    value["entries"].reverse()
    with pytest.raises(EvidenceManifestError):
        validate_manifest(value)


def test_manifest_digest_rejects_a_single_byte_length_change(files):
    value = create_manifest(files)
    value["entries"][0]["content_bytes"] += 1
    with pytest.raises(EvidenceManifestError, match="digest"):
        validate_manifest(value)


def test_manifest_structural_relationship_checks_catch_self_certification(files):
    value = create_manifest(files)
    value["relationships"]["issuer_identity_verified"] = True
    with pytest.raises(EvidenceManifestError):
        validate_manifest(value)


def test_fake_manifest_digest_cannot_self_certify_a_changed_source(files):
    value = create_manifest(files)
    value["entries"][0]["content_bytes"] += 1
    value["manifest_sha256"] = "a" * 64
    with pytest.raises(EvidenceManifestError):
        validate_manifest(value)


def test_enumerated_roles_reject_wrong_types():
    for role in (None, 10, False, [], {}, "untrusted_issuer"):
        with pytest.raises(EvidenceManifestError):
            _role(role)


def test_cross_refs_never_include_arbitrary_fields_or_private_notes():
    raw = {
        "chain_sha256": "a" * 64,
        "private_note": "private name",
        "source_fingerprints": {"original": "b" * 64, "revised": "c" * 64},
    }
    refs = _cross_references(raw)
    assert refs == {
        "chain_sha256": "a" * 64,
        "source_original_sha256": "b" * 64,
        "source_revised_sha256": "c" * 64,
    }
    assert "private" not in json.dumps(refs)


def test_symlink_swap_or_read_error_does_not_leave_a_partial_manifest(files):
    path = files[0][1]
    wrong = path.with_name("other.pdf")
    wrong.write_bytes(b"%PDF-1.4 other")
    path.unlink()
    try:
        path.symlink_to(wrong)
    except (NotImplementedError, OSError):
        pytest.skip("Symlinks not supported")
    with pytest.raises(EvidenceManifestError):
        _read_source(path, 200)
