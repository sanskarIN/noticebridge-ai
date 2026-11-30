"""End-to-end byte lineage across NoticeBridge private evidence artifacts.

These scenarios use two real, synthetically generated local PDFs. The
source-linked comparison is created in memory: no issuer authority, independent
human annotations or official application status is inferred from the tests.
"""

from __future__ import annotations

import copy
import hashlib
import json

import pytest

from noticebridge.evidence_assurance import AssuranceError, build_assurance, export_assurance
from noticebridge.evidence_assurance_cli import create_assurance_file
from noticebridge.evidence_integrity_process import run_quote_integrity_audit
from noticebridge.evidence_manifest import (
    EvidenceManifestError, create_manifest, inspect_artifact,
    validate_manifest, verify_manifest,
)
from noticebridge.evidence_manifest_cli import check_file, create_file, verify_file
from noticebridge.page_coverage import CoverageAtlasError, build_page_atlas
from noticebridge.page_coverage_cli import export_page_atlas
from test_evidence_assurance import comparison


@pytest.fixture
def originals(tmp_path, monkeypatch):
    report, a, b = comparison()
    first = tmp_path / "source-original.pdf"
    second = tmp_path / "source-revised.pdf"
    first.write_bytes(a)
    second.write_bytes(b)
    import noticebridge.page_coverage_cli as coverage_cli
    import noticebridge.evidence_assurance_cli as assurance_cli
    monkeypatch.setattr(coverage_cli, "_report", lambda _: report)
    monkeypatch.setattr(assurance_cli, "_read_comparison", lambda _: report)
    return report, a, b, first, second, tmp_path


def make_atlas(originals):
    report, _, _, _, _, tmp_path = originals
    path = tmp_path / "page-atlas.json"
    summary = export_page_atlas(tmp_path / "comparison.json", path)
    assert summary["total_pages"] == 2
    assert summary["issuer_identity_verified"] is False
    assert path.is_file()
    return path


def make_assurance(originals, *, max_quotes=1500):
    _, _, _, first, second, tmp_path = originals
    path = tmp_path / "source-assurance.json"
    summary = create_assurance_file(
        tmp_path / "comparison.json", first, second, path,
        max_quotes=max_quotes,
    )
    assert summary["issuer_identity_verified"] is False
    assert summary["release_approved"] is False
    assert path.is_file()
    return path


def source_inventory(originals, *extra):
    _, _, _, first, second, _ = originals
    return [("original_pdf", first), ("revised_pdf", second), *extra]


def test_complete_source_atlas_assurance_inventory_round_trip(originals):
    report, a, b, first, second, tmp_path = originals
    atlas_path = make_atlas(originals)
    assurance_path = make_assurance(originals)
    rows = source_inventory(originals, ("page_atlas", atlas_path),
                            ("independent_assurance", assurance_path))
    manifest = create_manifest(rows)
    assert manifest["kind"] == "noticebridge-private-source-artifact-manifest"
    assert manifest["entry_count"] == 4
    assert manifest["relationships"]["source_links_checked"] == 4
    assert manifest["issuer_identity_verified"] is False
    assert manifest["independent_human_review_verified"] is False
    assert manifest["release_approved"] is False
    assert validate_manifest(manifest) == manifest
    result = verify_manifest(manifest, rows)
    assert result["hashes_rechecked"] is True
    assert result["entry_count"] == 4
    assert result["issuer_identity_verified"] is False
    assert result["release_approved"] is False
    assert a.startswith(b"%PDF-") and b.startswith(b"%PDF-")
    assert report.documents[0].sha256 == hashlib.sha256(a).hexdigest()
    assert report.documents[1].sha256 == hashlib.sha256(b).hexdigest()


def test_manifest_never_discloses_source_text_or_private_paths(originals):
    _, _, _, first, second, tmp_path = originals
    atlas = make_atlas(originals)
    assurance = make_assurance(originals)
    manifest = create_manifest(source_inventory(originals,
                                 ("page_atlas", atlas), ("independent_assurance", assurance)))
    serialized = json.dumps(manifest)
    assert "Fictional registration closes" not in serialized
    assert "20 December 2026" not in serialized
    assert "25 December 2026" not in serialized
    assert str(tmp_path) not in serialized
    assert first.name not in serialized
    assert second.name not in serialized
    assert "source-assurance.json" not in serialized


def test_integrated_assurance_agrees_with_report_atlas_and_independent_worker(originals):
    report, a, b, *_ = originals
    atlas = build_page_atlas(report)
    audit = run_quote_integrity_audit(report, original=a, revised=b)
    assurance = build_assurance(report, original=a, revised=b)
    assert assurance["coverage_summary"] == atlas["summary"]
    assert assurance["source_fingerprints"] == audit["source_fingerprints"]
    assert assurance["source_fingerprints"] == {
        row["role"]: row["sha256"] for row in atlas["documents"]
    }
    assert assurance["independent_quote_audit"]["native_bbox_matches"] == audit["native_bbox_matches"]
    assert assurance["independent_quote_audit"]["checked"] == audit["assessed_count"]
    assert assurance["independent_quote_audit"]["manual_review_count"] == audit["manual_review_count"]
    assert len(assurance["page_queue"]) == len(atlas["queue"])
    assert all(row["official_authority_verified"] is False for row in assurance["page_queue"])


@pytest.mark.parametrize("changed_role", ["original_pdf", "revised_pdf"])
def test_changing_either_pdf_after_inventory_invalidates_every_derived_source_link(
    originals, changed_role,
):
    atlas = make_atlas(originals)
    assurance = make_assurance(originals)
    rows = source_inventory(originals, ("page_atlas", atlas),
                            ("independent_assurance", assurance))
    pinned = create_manifest(rows)
    path = next(path for role, path in rows if role == changed_role)
    path.write_bytes(path.read_bytes() + b"\n% private test source modification")
    with pytest.raises(EvidenceManifestError):
        verify_manifest(pinned, rows)
    with pytest.raises(EvidenceManifestError, match="conflict"):
        create_manifest(rows)


def test_a_new_source_revision_requires_recomputing_all_derived_artifacts(originals):
    atlas = make_atlas(originals)
    assurance = make_assurance(originals)
    rows = source_inventory(originals, ("page_atlas", atlas),
                            ("independent_assurance", assurance))
    previous = create_manifest(rows)
    assert previous["relationships"]["source_links_checked"] == 4
    old_data = assurance.read_bytes()
    payload = json.loads(old_data)
    payload["source_fingerprints"]["revised"] = "f" * 64
    assurance.write_text(json.dumps(payload))
    with pytest.raises(EvidenceManifestError, match="conflict"):
        create_manifest(rows)
    assert previous["entry_count"] == 4


def test_assurance_alone_cannot_claim_it_has_authenticated_any_issuer(originals):
    _, a, b, _, _, tmp_path = originals
    report = originals[0]
    exported = tmp_path / "assurance.json"
    result = export_assurance(report, original=a, revised=b, output=exported)
    payload = json.loads(exported.read_text())
    assert result["no_source_quotes_exported"] is True
    assert result["issuer_identity_verified"] is False
    assert result["release_approved"] is False
    assert payload["issuer_identity_verified"] is False
    assert payload["official_changes_verified"] is False
    assert payload["pdf_text_layer_complete"] is False
    assert payload["release_approved"] is False
    assert all(not page["official_authority_verified"] for page in payload["page_queue"])


def test_manifest_rejects_assurance_export_with_wrong_registered_kind(originals):
    atlas = make_atlas(originals)
    with pytest.raises(EvidenceManifestError, match="role"):
        inspect_artifact(atlas, "independent_assurance", 0)


def test_manifest_rejects_atlas_with_wrong_registered_kind(originals):
    assurance = make_assurance(originals)
    with pytest.raises(EvidenceManifestError, match="role"):
        inspect_artifact(assurance, "page_atlas", 0)


def test_manifest_rejects_modified_page_atlas_source_fingerprint(originals):
    atlas = make_atlas(originals)
    payload = json.loads(atlas.read_text())
    payload["documents"][0]["sha256"] = "0" * 64
    # Nested atlas document hashes are now linked to the physical PDF bytes.
    atlas.write_text(json.dumps(payload))
    with pytest.raises(EvidenceManifestError, match="conflict"):
        create_manifest(source_inventory(originals, ("page_atlas", atlas)))



def test_assurance_report_must_reference_original_pdf_bytes_in_role_order(originals):
    report, a, b, *_ = originals
    with pytest.raises(AssuranceError):
        build_assurance(report, original=b, revised=a)
    assert report.documents[0].sha256 == hashlib.sha256(a).hexdigest()
    assert report.documents[1].sha256 == hashlib.sha256(b).hexdigest()


def test_page_atlas_rejects_report_with_a_forged_source_role(originals):
    report, *_ = originals
    clone = copy.deepcopy(report)
    clone.documents[1].id = "original"
    with pytest.raises(CoverageAtlasError):
        build_page_atlas(clone)


def test_assurance_does_not_mutate_source_report_when_evidence_checks_fail(originals):
    report, a, b, *_ = originals
    source = copy.deepcopy(report)
    report.findings[0].revised.text = "Claim that is absent from actual PDF"
    snapshot = copy.deepcopy(report)
    assessed = build_assurance(report, original=a, revised=b)
    assert report == snapshot
    assert assessed["independent_quote_audit"]["manual_review_count"] >= 1
    assert source.findings[0].revised.text != report.findings[0].revised.text
    assert assessed["issuer_identity_verified"] is False


def test_no_finding_report_does_not_claim_sources_are_equivalent(originals):
    report, a, b, *_ = originals
    report = copy.deepcopy(report)
    report.findings.clear()
    report.checklist.clear()
    result = build_assurance(report, original=a, revised=b)
    assert result["independent_quote_audit"]["checked"] == 0
    assert result["coverage_summary"]["pages_with_source_linked_findings"] == 0
    assert result["pdf_text_layer_complete"] is False
    assert result["official_changes_verified"] is False
    assert result["issuer_identity_verified"] is False


def test_review_queue_budget_preserves_document_source_fingerprints(originals):
    report, a, b, *_ = originals
    result = build_assurance(report, original=a, revised=b, max_queue=1)
    assert len(result["page_queue"]) == 1
    assert result["coverage_summary"]["omitted_pages"] == 1
    assert set(result["source_fingerprints"]) == {"original", "revised"}
    assert result["source_fingerprints"]["original"] == hashlib.sha256(a).hexdigest()
    assert result["source_fingerprints"]["revised"] == hashlib.sha256(b).hexdigest()


def test_quote_budget_is_observable_even_when_one_quote_matches(originals):
    report, a, b, *_ = originals
    result = build_assurance(report, original=a, revised=b, max_quotes=1)
    counts = result["independent_quote_audit"]
    assert counts["checked"] == 1
    assert counts["uninspected_by_budget"] == 1
    assert counts["native_bbox_matches"] == 1
    assert result["issuer_identity_verified"] is False


def test_manifest_cli_create_check_and_rehash_are_distinct_operations(originals):
    atlas = make_atlas(originals)
    assurance = make_assurance(originals)
    rows = source_inventory(originals, ("page_atlas", atlas),
                            ("independent_assurance", assurance))
    output = originals[-1] / "manifest.json"
    creation = create_file(rows, output)
    assert creation["operation"] == "create"
    assert creation["hashes_rechecked"] is True
    checked = check_file(output)
    assert checked["operation"] == "check"
    assert checked["hashes_rechecked"] is False
    verified = verify_file(rows, output)
    assert verified["operation"] == "verify"
    assert verified["hashes_rechecked"] is True
    assert checked["manifest_sha256"] == verified["manifest_sha256"]
    assert checked["issuer_identity_verified"] is False
    assert verified["release_approved"] is False


def test_saved_inventory_does_not_reveal_the_original_export_file_names(originals):
    atlas = make_atlas(originals)
    assurance = make_assurance(originals)
    rows = source_inventory(originals, ("page_atlas", atlas),
                            ("independent_assurance", assurance))
    destination = originals[-1] / "manifest.json"
    create_file(rows, destination)
    body = destination.read_text()
    assert "source-original.pdf" not in body
    assert "source-revised.pdf" not in body
    assert "page-atlas.json" not in body
    assert "source-assurance.json" not in body
    assert str(originals[-1]) not in body
    assert "Fictional registration" not in body


def test_tampering_with_inventory_digest_detected_before_comparison(originals):
    atlas = make_atlas(originals)
    rows = source_inventory(originals, ("page_atlas", atlas))
    pinned = create_manifest(rows)
    modified = copy.deepcopy(pinned)
    modified["manifest_sha256"] = "9" * 64
    with pytest.raises(EvidenceManifestError, match="digest"):
        validate_manifest(modified)


def test_inventory_cannot_be_upgraded_to_release_approval(originals):
    atlas = make_atlas(originals)
    rows = source_inventory(originals, ("page_atlas", atlas))
    pinned = create_manifest(rows)
    forged = copy.deepcopy(pinned)
    forged["release_approved"] = True
    with pytest.raises(EvidenceManifestError, match="release"):
        validate_manifest(forged)


def test_inventory_rejects_unsupported_source_role_for_new_assurance(originals):
    assurance = make_assurance(originals)
    with pytest.raises(EvidenceManifestError, match="role"):
        create_manifest(source_inventory(originals, ("issuer_authenticated", assurance)))


def test_existing_assurance_path_is_not_clobbered_by_a_second_export(originals):
    report, a, b, _, _, tmp_path = originals
    destination = tmp_path / "private-assurance.json"
    export_assurance(report, original=a, revised=b, output=destination)
    saved = destination.read_bytes()
    with pytest.raises(AssuranceError):
        export_assurance(report, original=a, revised=b, output=destination)
    assert destination.read_bytes() == saved


def test_imported_assurance_report_cannot_overwrite_a_pdf_source(originals):
    report, a, b, first, second, tmp_path = originals
    old = first.read_bytes()
    with pytest.raises(AssuranceError):
        export_assurance(report, original=a, revised=b, output=first)
    assert first.read_bytes() == old
    assert second.read_bytes() == b


def test_manually_relabeling_an_atlas_as_assurance_is_rejected(originals):
    atlas = make_atlas(originals)
    header = json.loads(atlas.read_text())
    header["kind"] = "noticebridge-independent-evidence-assurance"
    atlas.write_text(json.dumps(header))
    with pytest.raises(EvidenceManifestError, match="limitations"):
        create_manifest(source_inventory(originals, ("independent_assurance", atlas)))



def test_report_privacy_is_preserved_after_cross_feature_handoff(originals):
    report, a, b, *_ = originals
    atlas = build_page_atlas(report)
    assurance = build_assurance(report, original=a, revised=b)
    strings = (json.dumps(atlas), json.dumps(assurance))
    for value in strings:
        assert "Fictional registration closes" not in value
        assert "20 December 2026" not in value
        assert "25 December 2026" not in value
    assert atlas["issuer_identity_verified"] is False
    assert assurance["issuer_identity_verified"] is False
