"""Saved receipts are claims until checked against current pinned artifacts."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_bundle_receipt as receipt

ROLES = {"snapshot", "packet", "quality", "references", "overlap", "usage"}
SECRET = b"Confidential applicant and notice text"
PDFS = [Path("private-original.pdf"), Path("private-revision.pdf")]


def inspection(roles=ROLES, **kwargs):
    return replace(bundle.Inspection(
        2, False, True if "packet" in roles else None,
        tuple(bundle.Check(role) for role in roles), 1 if "packet" in roles else None,
    ), **kwargs)


def create(root, roles=ROLES, outcome=None, expected=False):
    for role in roles:
        (root / bundle.ARTIFACTS[role].filename).write_bytes(SECRET + role.encode())
    manifest = bundle.create_manifest(root)
    selected = outcome or inspection(roles)
    pdfs = PDFS if selected.pdf_set_matches is not None else None
    report = bundle.verify_bundle(
        root, manifest, lambda *_: selected, pdfs=pdfs,
        expected_manifest_sha256=bundle.digest(manifest) if expected else None,
    )
    return manifest, bundle.canonical_json(report)


@pytest.fixture
def artifacts(tmp_path):
    return create(tmp_path)


def test_receipt_validation_does_not_claim_fresh_verification(artifacts):
    manifest, raw = artifacts
    result = receipt.check_receipt(raw, manifest)
    assert result["receipt_structure_consistent"] is True
    assert result["receipt_sha256"] == bundle.digest(raw)
    assert result["manifest_sha256"] == bundle.digest(manifest)
    for key in receipt.UNVERIFIED_FIELDS + (
        "artifact_bytes_verified", "pdf_bytes_checked", "receipt_authenticated",
        "saved_observations_recomputed", "expected_receipt_digest_matched",
    ):
        assert result[key] is False


@pytest.mark.parametrize("key", receipt.UNVERIFIED_FIELDS)
@pytest.mark.parametrize("claim", [True, 0, None, "false"])
def test_claims_are_fixed_false(artifacts, key, claim):
    manifest, raw = artifacts
    data = json.loads(raw)
    data[key] = claim
    with pytest.raises(bundle.BundleError):
        receipt.parse_receipt(bundle.canonical_json(data), manifest)


@pytest.mark.parametrize("change", [
    lambda d: d.update(format="other"),
    lambda d: d.update(version=True),
    lambda d: d.update(version=1.0),
    lambda d: d.update(policy="trusted"),
    lambda d: d.update(expected_manifest_digest_matched=1),
    lambda d: d.update(manifest_sha256="a" * 64),
    lambda d: d.update(extra="private"),
    lambda d: d.pop("status"),
    lambda d: d.update(status="incomplete"),
    lambda d: d.update(incomplete_reasons=["pdf_bytes_unchecked"]),
    lambda d: d.update(missing_required_roles=["quality"]),
    lambda d: d.update(limited_scope_roles=["quality"]),
    lambda d: d.update(review_required_roles=["quality"]),
    lambda d: d.update(documents=True),
    lambda d: d.update(documents=7),
    lambda d: d.update(question_turns=None),
    lambda d: d.update(question_turns=0),
    lambda d: d.update(question_turns=25),
    lambda d: d.update(native_coverage_limited=0),
    lambda d: d.update(pdf_byte_set_matches=1),
    lambda d: d.update(pdf_byte_set_matches=False),
    lambda d: d.update(pdf_byte_set_matches=None),
    lambda d: d.update(checks=None),
    lambda d: d.update(checks=d["checks"][:-1]),
    lambda d: d["checks"].reverse(),
    lambda d: d["checks"][0].update(role=[]),
    lambda d: d["checks"][0].update(role="unknown"),
    lambda d: d["checks"][0].update(role=d["checks"][1]["role"]),
    lambda d: d["checks"][0].update(full_scope=1),
    lambda d: d["checks"][0].update(full_scope=False),
    lambda d: d["checks"][0].update(review_required=True),
    lambda d: d["checks"][0].update(extra=False),
    lambda d: d["artifacts"].reverse(),
    lambda d: d["artifacts"][0].update(bytes=True),
    lambda d: d["artifacts"][0].update(bytes=float(d["artifacts"][0]["bytes"])),
    lambda d: d["artifacts"][0].update(sha256="b" * 64),
    lambda d: d["artifacts"][0].update(path="private.pdf"),
])
def test_mutated_receipts_rejected(artifacts, change):
    manifest, raw = artifacts
    data = json.loads(raw)
    change(data)
    with pytest.raises(bundle.BundleError):
        receipt.parse_receipt(bundle.canonical_json(data), manifest)


@pytest.mark.parametrize("raw", [b"", b"{}", b"[]", b"\xff", b" " * 20000,
                                  b'{"version":NaN}', b'{"x":1,"x":2}'])
def test_invalid_receipt_json(artifacts, raw):
    with pytest.raises(bundle.BundleError):
        receipt.parse_receipt(raw, artifacts[0])


def test_overflow_in_nested_pins_is_rejected(artifacts):
    manifest, raw = artifacts
    raw = raw.replace(b'"bytes":', b'"bad":', 1)
    raw = raw.replace(b'"bad":', b'"bytes": 1e999, "bad":', 1)
    with pytest.raises(bundle.BundleError):
        receipt.parse_receipt(raw, manifest)


def test_duplicate_nested_key_is_rejected(artifacts):
    manifest, raw = artifacts
    raw = raw.replace(b'"full_scope": true', b'"full_scope": true, "full_scope": true', 1)
    with pytest.raises(bundle.BundleError):
        receipt.parse_receipt(raw, manifest)


def test_exact_manifest_bytes_required(artifacts):
    manifest, raw = artifacts
    compact = json.dumps(json.loads(manifest), separators=(",", ":")).encode()
    assert bundle.parse_manifest(compact) == bundle.parse_manifest(manifest)
    with pytest.raises(bundle.BundleError):
        receipt.parse_receipt(raw, compact)


def test_receipt_digest_is_independent_of_structure(artifacts):
    manifest, raw = artifacts
    compact = json.dumps(json.loads(raw), separators=(",", ":")).encode()
    assert receipt.check_receipt(compact, manifest)["receipt_structure_consistent"]
    with pytest.raises(bundle.BundleError):
        receipt.check_receipt(compact, manifest, expected_receipt_sha256=bundle.digest(raw))
    result = receipt.check_receipt(raw, manifest, expected_receipt_sha256=bundle.digest(raw))
    assert result["expected_receipt_digest_matched"] is True
    assert result["receipt_authenticated"] is False


@pytest.mark.parametrize("expected", ["", "f" * 64, "A" * 64, 1])
def test_expected_receipt_digest_rejects_wrong_values(artifacts, expected):
    manifest, raw = artifacts
    with pytest.raises(bundle.BundleError):
        receipt.check_receipt(raw, manifest, expected_receipt_sha256=expected)


@pytest.mark.parametrize("outcome", [
    inspection(),
    inspection(pdf_set_matches=False),
    inspection(pdf_set_matches=None),
    inspection(question_turns=0),
    inspection(native_coverage_limited=True),
    inspection(checks=tuple(bundle.Check(r, r != "quality", r == "packet") for r in ROLES)),
])
def test_replay_preserves_all_statuses(tmp_path, outcome):
    manifest, raw = create(tmp_path, outcome=outcome, expected=True)
    pdfs = PDFS if outcome.pdf_set_matches is not None else None
    called = []

    def inspect(artifacts, supplied):
        called.append(True)
        assert supplied == pdfs
        assert set(artifacts) == ROLES
        assert artifacts["snapshot"] == SECRET + b"snapshot"
        return outcome

    result = receipt.replay_receipt(tmp_path, raw, manifest, inspect, pdfs=pdfs)
    assert called == [True]
    assert result["observations_match"] is True
    assert result["changed_summary_fields"] == []
    assert result["saved_status"] == result["replayed_status"]
    assert result["artifact_bytes_verified"] is True
    assert result["saved_observations_recomputed"] is True
    assert result["saved_manifest_digest_match_claim"] is True
    assert result["expected_manifest_digest_matched"] is False
    assert result["historical_pdf_selection_identity_verified"] is False
    encoded = bundle.canonical_json(result)
    assert SECRET not in encoded
    assert b"private-original.pdf" not in encoded
    assert str(tmp_path).encode() not in encoded


def test_independent_expected_manifest_digest_checked(tmp_path, artifacts):
    manifest, raw = artifacts
    result = receipt.replay_receipt(
        tmp_path, raw, manifest, lambda *_: inspection(), pdfs=PDFS,
        expected_manifest_sha256=bundle.digest(manifest),
        expected_receipt_sha256=bundle.digest(raw),
    )
    assert result["expected_manifest_digest_matched"] is True
    assert result["expected_receipt_digest_matched"] is True
    assert result["saved_manifest_digest_match_claim"] is False
    with pytest.raises(bundle.BundleError):
        receipt.replay_receipt(tmp_path, raw, manifest, lambda *_: inspection(),
                               expected_manifest_sha256="0" * 64, pdfs=PDFS)


def test_self_consistent_forgery_detected_only_by_replay(tmp_path, artifacts):
    manifest, raw = artifacts
    forged = json.loads(raw)
    forged["question_turns"] = 24
    changed = bundle.canonical_json(forged)
    assert receipt.check_receipt(changed, manifest)["receipt_structure_consistent"]
    replay = receipt.replay_receipt(tmp_path, changed, manifest, lambda *_: inspection(), pdfs=PDFS)
    assert replay["observations_match"] is False
    assert replay["changed_summary_fields"] == ["question_turns"]
    assert replay["replayed_summary"]["question_turns"] == 1
    assert replay["replayed_status"] == replay["saved_status"]


def test_scope_flags_and_status_changes_are_reported(tmp_path, artifacts):
    manifest, raw = artifacts
    changed = inspection(checks=tuple(bundle.Check(r, r != "quality", r == "packet")
                                       for r in ROLES), pdf_set_matches=False)
    result = receipt.replay_receipt(tmp_path, raw, manifest, lambda *_: changed, pdfs=PDFS)
    assert result["observations_match"] is False
    assert result["replayed_status"] == "pdf_set_mismatch"
    assert result["changed_summary_fields"] == [
        "status", "incomplete_reasons", "limited_scope_roles", "review_required_roles",
        "pdf_byte_set_matches", "checks",
    ]


def test_pdf_check_mode_must_match_saved_observation(tmp_path, artifacts):
    manifest, raw = artifacts
    with pytest.raises(bundle.BundleError):
        receipt.replay_receipt(tmp_path, raw, manifest, lambda *_: pytest.fail("called"))
    manifest, raw = create(tmp_path, outcome=inspection(pdf_set_matches=None))
    with pytest.raises(bundle.BundleError):
        receipt.replay_receipt(tmp_path, raw, manifest, lambda *_: pytest.fail("called"), pdfs=PDFS)


def test_tampered_artifact_rejected_before_replay(tmp_path, artifacts):
    manifest, raw = artifacts
    (tmp_path / "snapshot.json").write_bytes(b"modified")
    with pytest.raises(bundle.BundleError):
        receipt.replay_receipt(tmp_path, raw, manifest, lambda *_: pytest.fail("called"), pdfs=PDFS)


def test_snapshot_only_receipt_replays_without_pdf_claim(tmp_path):
    roles = {"snapshot"}
    outcome = inspection(roles)
    manifest, raw = create(tmp_path, roles, outcome)
    result = receipt.replay_receipt(tmp_path, raw, manifest, lambda *_: outcome)
    assert result["observations_match"]
    assert result["replayed_status"] == "incomplete"
    assert result["pdf_bytes_checked"] is False
    assert result["replayed_summary"]["question_turns"] is None
