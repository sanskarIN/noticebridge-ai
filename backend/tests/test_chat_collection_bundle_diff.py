"""Manifest dependency invalidation tests with actual pinned file inventories."""

import json

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_bundle_diff as diff

ALL = set(bundle.ARTIFACTS)


def fixture(root, roles=ALL):
    root.mkdir()
    for role in roles:
        (root / bundle.ARTIFACTS[role].filename).write_bytes(f"Private content {role}".encode())
    return bundle.create_manifest(root)


def changed(root, role):
    (root / bundle.ARTIFACTS[role].filename).write_bytes(b"Revised confidential content")
    return bundle.create_manifest(root)


def by_role(result):
    return {row["role"]: row for row in result["artifacts"]}


def test_identical_manifest_does_not_claim_audit_reuse(tmp_path):
    raw = fixture(tmp_path / "bundle")
    result = diff.compare_manifests(raw, raw)
    assert result["inventory_matches"] is True
    assert result["exact_manifest_bytes_match"] is True
    assert result["counts"] == {"added": 0, "removed": 0, "changed": 0, "unchanged": len(ALL)}
    assert result["recheck_roles"] == []
    for key in ("artifact_bytes_verified", "authority_verified", "semantic_changes_verified",
                "previous_audit_reused", "manifest_authenticated"):
        assert result[key] is False


def test_equivalent_inventory_different_serialization(tmp_path):
    raw = fixture(tmp_path / "bundle")
    compact = json.dumps(json.loads(raw), separators=(",", ":")).encode()
    result = diff.compare_manifests(raw, compact)
    assert result["inventory_matches"] is True
    assert result["exact_manifest_bytes_match"] is False
    assert result["recheck_roles"] == []


@pytest.mark.parametrize("role,downstream", [
    ("snapshot", ALL - {"snapshot"}),
    ("packet", {"usage", "question_brief", "question_difference"}),
    ("labels", {"evaluation", "variants"}),
    ("quality", set()), ("references", set()), ("overlap", set()),
    ("usage", set()), ("question_brief", set()), ("question_difference", set()),
    ("evaluation", set()), ("variants", set()),
])
def test_exact_dependency_invalidation(tmp_path, role, downstream):
    root = tmp_path / "bundle"
    before = fixture(root)
    result = diff.compare_manifests(before, changed(root, role))
    assert result["inventory_matches"] is False
    assert result["counts"]["changed"] == 1
    assert result["recheck_roles"] == sorted({role} | downstream)
    assert result["unchanged_roles_with_changed_dependencies"] == sorted(downstream)
    rows = by_role(result)
    assert rows[role]["state"] == "changed"
    for key in ALL - {role}:
        assert rows[key]["state"] == "unchanged"
        assert rows[key]["changed_upstream_roles"] == ([role] if key in downstream else [])
        assert rows[key]["requires_recheck"] == (key in downstream)
        assert rows[key]["unchanged_with_changed_dependencies"] == (key in downstream)
    raw = bundle.canonical_json(result)
    assert b"Private content" not in raw
    assert b"confidential content" not in raw
    assert str(root).encode() not in raw


def test_two_changed_upstream_roles(tmp_path):
    root = tmp_path / "bundle"
    baseline = fixture(root)
    changed(root, "snapshot")
    candidate = changed(root, "packet")
    rows = by_role(diff.compare_manifests(baseline, candidate))
    assert rows["usage"]["changed_upstream_roles"] == ["packet", "snapshot"]
    assert rows["evaluation"]["changed_upstream_roles"] == ["snapshot"]
    assert rows["packet"]["changed_upstream_roles"] == ["snapshot"]
    assert rows["packet"]["unchanged_with_changed_dependencies"] is False


def test_added_and_removed_roles(tmp_path):
    root = tmp_path / "bundle"
    baseline = fixture(root, {"snapshot", "packet", "quality"})
    (root / "quality.json").unlink()
    (root / "labels.json").write_bytes(b"labels")
    (root / "evaluation.json").write_bytes(b"evaluation")
    candidate = bundle.create_manifest(root)
    result = diff.compare_manifests(baseline, candidate)
    assert result["counts"] == {"added": 2, "removed": 1, "changed": 0, "unchanged": 2}
    assert result["recheck_roles"] == ["evaluation", "labels"]
    rows = by_role(result)
    assert rows["quality"]["candidate"] is None
    assert rows["quality"]["requires_recheck"] is False
    assert rows["evaluation"]["baseline"] is None
    assert rows["evaluation"]["changed_upstream_roles"] == ["labels"]


def test_dependency_removal_requires_removal_of_dependents(tmp_path):
    root = tmp_path / "bundle"
    baseline = fixture(root)
    (root / "packet.json").unlink()
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(root)
    for role in ("usage", "question_brief", "question_difference"):
        (root / bundle.ARTIFACTS[role].filename).unlink()
    result = diff.compare_manifests(baseline, bundle.create_manifest(root))
    assert result["counts"]["removed"] == 4
    assert result["recheck_roles"] == []
    assert by_role(result)["usage"]["changed_upstream_roles"] == ["packet"]


def test_reversal_is_directional(tmp_path):
    root = tmp_path / "bundle"
    baseline = fixture(root, {"snapshot"})
    (root / "packet.json").write_bytes(b"packet")
    candidate = bundle.create_manifest(root)
    forward = by_role(diff.compare_manifests(baseline, candidate))["packet"]
    reverse = by_role(diff.compare_manifests(candidate, baseline))["packet"]
    assert forward["state"] == "added"
    assert reverse["state"] == "removed"
    assert forward["candidate"] == reverse["baseline"]
    assert forward["baseline"] == reverse["candidate"]


@pytest.mark.parametrize("bad", [b"{}", b"[]", b"{", b"\xff"])
def test_both_manifests_must_validate(tmp_path, bad):
    good = fixture(tmp_path / "bundle")
    with pytest.raises(bundle.BundleError):
        diff.compare_manifests(good, bad)
    with pytest.raises(bundle.BundleError):
        diff.compare_manifests(bad, good)
