"""Exact multi-version inventory tests, including dependency invalidation and privacy."""

import json

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_bundle_archive as archive
from noticebridge import chat_collection_bundle_history as history
from noticebridge import chat_collection_bundle_history_cli as cli

SECRET = b"private synthetic source; do not include in report"


def save(root, versions, number, *, roles, change=None, receipt=False):
    for spec in bundle.ARTIFACTS.values():
        (root / spec.filename).unlink(missing_ok=True)
    for role in roles:
        data = SECRET + role.encode()
        if change and role in change:
            data += change[role]
        (root / bundle.ARTIFACTS[role].filename).write_bytes(data)
    manifest = bundle.create_manifest(root)
    saved = None
    if receipt:
        saved = bundle.canonical_json(bundle.verify_bundle(
            root, manifest, lambda files, pdfs: bundle.Inspection(
                2, False, None, tuple(bundle.Check(role) for role in files),
                1 if "packet" in files else None,
            ),
        ))
    raw = archive.pack_archive(root, manifest, receipt=saved)
    (versions / history.filename(number)).write_bytes(raw)
    return raw


@pytest.fixture
def versions(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    directory = tmp_path / "versions"
    directory.mkdir()
    roles = {"snapshot", "packet", "quality", "references", "overlap", "usage"}
    save(root, directory, 1, roles=roles, receipt=True)
    save(root, directory, 2, roles=roles, change={"snapshot": b"new"}, receipt=True)
    save(root, directory, 3, roles=roles - {"usage"}, change={"snapshot": b"new"})
    return root, directory, roles


def test_history_hash_chain_and_exact_transitions(versions):
    _, directory, roles = versions
    raw = history.create_history(directory)
    assert history.create_history(directory) == raw
    pins = history.parse_history(raw)
    assert len(pins) == 3
    assert pins[0].previous_archive_sha256 is None
    assert pins[1].previous_archive_sha256 == pins[0].archive_sha256
    assert pins[2].previous_archive_sha256 == pins[1].archive_sha256
    for pin in pins:
        actual = (directory / history.filename(pin.version)).read_bytes()
        assert pin.size == len(actual)
        assert pin.archive_sha256 == bundle.digest(actual)
    report = history.verify_history(directory, raw, expected_history_sha256=bundle.digest(raw))
    assert report["artifact_bytes_verified"] is True
    assert report["expected_history_digest_matched"] is True
    assert report["version_count"] == 3
    assert report["versions_with_receipt"] == 2
    assert report["archive_bytes"] == sum(pin.size for pin in pins)
    assert report["versions"][0]["saved_receipt"]["status_claim"] == "incomplete"
    assert report["versions"][0]["saved_receipt"]["saved_observations_recomputed"] is False
    assert report["versions"][2]["saved_receipt"] is None
    first, second = report["transitions"]
    assert first["changed_roles"] == [{"role": "snapshot", "state": "changed"}]
    assert first["recheck_roles"] == sorted(roles)
    assert first["unchanged_roles_with_changed_dependencies"] == sorted(roles - {"snapshot"})
    assert second["changed_roles"] == [{"role": "usage", "state": "removed"}]
    assert second["recheck_roles"] == []
    for key in ("authority_verified", "answer_accuracy_verified", "history_authenticated",
                "chronology_verified", "pdf_bytes_verified", "native_extraction_replayed",
                "retrieval_replayed", "saved_observations_recomputed", "previous_audits_reused"):
        assert report[key] is False
    assert SECRET not in raw
    assert SECRET not in bundle.canonical_json(report)
    assert str(directory).encode() not in bundle.canonical_json(report)


def test_same_manifest_new_receipt_is_not_an_identical_archive(versions):
    root, directory, roles = versions
    for p in directory.iterdir():
        p.unlink()
    save(root, directory, 1, roles=roles)
    save(root, directory, 2, roles=roles, receipt=True)
    report = history.verify_history(directory, history.create_history(directory))
    assert report["transitions"][0]["inventory_matches"] is True
    assert report["transitions"][0]["manifest_bytes_match"] is True
    assert report["transitions"][0]["previous_audit_reused"] is False
    assert report["versions"][0]["receipt_sha256"] is None
    assert report["versions"][1]["receipt_sha256"] is not None


@pytest.mark.parametrize("mutation", [
    lambda v: v.update(authority_verified=True),
    lambda v: v.update(version=True),
    lambda v: v.update(version=1.0),
    lambda v: v.update(format="unexpected"),
    lambda v: v.update(policy="authenticated"),
    lambda v: v.update(extra=1),
    lambda v: v.update(versions=[]),
    lambda v: v.update(versions={}),
    lambda v: v["versions"].reverse(),
    lambda v: v["versions"][0].update(version=0),
    lambda v: v["versions"][0].update(version=True),
    lambda v: v["versions"][0].update(bytes=0),
    lambda v: v["versions"][0].update(bytes=True),
    lambda v: v["versions"][0].update(bytes=history.MAX_ARCHIVE + 1),
    lambda v: v["versions"][0].update(archive_sha256="x" * 64),
    lambda v: v["versions"][0].update(manifest_sha256=None),
    lambda v: v["versions"][0].update(receipt_sha256=True),
    lambda v: v["versions"][0].update(previous_archive_sha256="f" * 64),
    lambda v: v["versions"][1].update(previous_archive_sha256=None),
    lambda v: v["versions"][1].update(archive_sha256=v["versions"][0]["archive_sha256"]),
    lambda v: v["versions"][0].update(filename="../private.zip"),
    lambda v: v["versions"][0].pop("receipt_sha256"),
])
def test_history_schema_fail_closed(versions, mutation):
    raw = history.create_history(versions[1])
    value = json.loads(raw)
    mutation(value)
    with pytest.raises(bundle.BundleError):
        history.parse_history(bundle.canonical_json(value))


@pytest.mark.parametrize("mutation", ["missing", "added", "replaced", "swapped", "trailing"])
def test_pinned_history_rejects_inventory_and_byte_changes(versions, mutation):
    root, directory, roles = versions
    index = history.create_history(directory)
    first = directory / history.filename(1)
    second = directory / history.filename(2)
    if mutation == "missing":
        second.unlink()
    elif mutation == "added":
        save(root, directory, 4, roles=roles, change={"snapshot": b"newer"})
    elif mutation == "replaced":
        save(root, directory, 2, roles=roles, change={"snapshot": b"replaced"})
    elif mutation == "swapped":
        raw = first.read_bytes()
        first.write_bytes(second.read_bytes())
        second.write_bytes(raw)
    else:
        first.write_bytes(first.read_bytes() + b"x")
    with pytest.raises(bundle.BundleError):
        history.verify_history(directory, index)


@pytest.mark.parametrize("field,value", [("manifest_sha256", "0" * 64),
                                           ("receipt_sha256", None),
                                           ("receipt_sha256", "0" * 64)])
def test_forged_secondary_hashes_rejected(versions, field, value):
    _, directory, _ = versions
    index = json.loads(history.create_history(directory))
    index["versions"][0][field] = value
    with pytest.raises(bundle.BundleError):
        history.verify_history(directory, bundle.canonical_json(index))


def test_false_missing_receipt_claim_rejected(versions):
    _, directory, _ = versions
    index = json.loads(history.create_history(directory))
    index["versions"][2]["receipt_sha256"] = "0" * 64
    with pytest.raises(bundle.BundleError):
        history.verify_history(directory, bundle.canonical_json(index))


def test_unknown_files_not_read(versions):
    _, directory, _ = versions
    first = history.create_history(directory)
    (directory / "private.pdf").write_bytes(SECRET)
    (directory / "unrelated.zip").write_bytes(SECRET)
    assert history.create_history(directory) == first
    assert history.verify_history(directory, first)["version_count"] == 3


def test_duplicate_archive_and_noncontiguous_versions_reject(versions):
    _, directory, _ = versions
    last = directory / history.filename(3)
    last.write_bytes((directory / history.filename(1)).read_bytes())
    with pytest.raises(bundle.BundleError):
        history.create_history(directory)
    (directory / history.filename(2)).unlink()
    with pytest.raises(bundle.BundleError):
        history.create_history(directory)


def test_empty_history_rejects(tmp_path):
    with pytest.raises(bundle.BundleError):
        history.create_history(tmp_path)


@pytest.mark.parametrize("number", [0, -1, 17, True, 1.0, None, "1"])
def test_version_filename_not_user_controlled(number):
    with pytest.raises(bundle.BundleError):
        history.filename(number)


def test_history_total_budget_rejects_before_extra_archive_read(versions, monkeypatch):
    _, directory, _ = versions
    first_size = (directory / history.filename(1)).stat().st_size
    monkeypatch.setattr(history, "MAX_HISTORY_BYTES", first_size + 1)
    with pytest.raises(bundle.BundleError):
        history.create_history(directory)


def test_total_index_budget_rejects_even_valid_individual_sizes(versions, monkeypatch):
    index = history.create_history(versions[1])
    pins = history.parse_history(index)
    monkeypatch.setattr(history, "MAX_HISTORY_BYTES", sum(p.size for p in pins) - 1)
    with pytest.raises(bundle.BundleError):
        history.parse_history(index)


def test_prefix_comparison_append_truncate_and_rewrite(versions):
    root, directory, roles = versions
    first = history.create_history(directory)
    pins = history.parse_history(first)
    short = history.history_for(pins[:2])
    same = history.compare_history_prefix(first, first)
    assert same["state"] == "unchanged"
    assert same["append_only_inventory"] is True
    appended = history.compare_history_prefix(short, first)
    assert appended["state"] == "appended"
    assert appended["shared_prefix_versions"] == 2
    assert appended["appended_versions"] == [3]
    assert appended["artifact_bytes_verified"] is False
    assert appended["history_authenticated"] is False
    truncated = history.compare_history_prefix(first, short)
    assert truncated["state"] == "truncated"
    assert truncated["first_changed_version"] == 3
    assert truncated["append_only_inventory"] is False
    save(root, directory, 2, roles=roles, change={"snapshot": b"alternate"})
    rewritten = history.compare_history_prefix(first, history.create_history(directory))
    assert rewritten["state"] == "rewritten"
    assert rewritten["shared_prefix_versions"] == 1
    assert rewritten["first_changed_version"] == 2


def test_external_history_pin_distinguishes_rewritten_inventory(versions):
    root, directory, roles = versions
    previous = history.create_history(directory)
    save(root, directory, 2, roles=roles, change={"snapshot": b"alternate"})
    current = history.create_history(directory)
    assert history.verify_history(directory, current)["artifact_bytes_verified"] is True
    with pytest.raises(bundle.BundleError):
        history.verify_history(directory, current, expected_history_sha256=bundle.digest(previous))


def test_history_cli_pin_verify_prefix_and_reserved_paths(versions, tmp_path, capsys):
    _, directory, _ = versions
    index = tmp_path / "index.json"
    audit = tmp_path / "report.json"
    args = ["pin", str(directory), "--output", str(index)]
    assert cli.main(args) == 0
    original = index.read_bytes()
    assert cli.main(args) == 2
    assert index.read_bytes() == original
    assert cli.main(["pin", str(directory), "--output", str(directory / "version-004.zip")]) == 2
    assert not (directory / "version-004.zip").exists()
    assert cli.main(["verify", str(directory), str(index), "--output", str(audit),
                     "--expect-history-sha256", bundle.digest(original)]) == 0
    assert json.loads(audit.read_bytes())["version_count"] == 3
    short = tmp_path / "short.json"
    short.write_bytes(history.history_for(history.parse_history(original)[:2]))
    prefix = tmp_path / "prefix.json"
    assert cli.main(["prefix", str(short), str(index), "--output", str(prefix)]) == 0
    assert json.loads(prefix.read_bytes())["state"] == "appended"
    prefix.unlink()
    assert cli.main(["prefix", str(index), str(short), "--output", str(prefix)]) == 7
    assert json.loads(prefix.read_bytes())["state"] == "truncated"
    captured = capsys.readouterr()
    assert SECRET.decode() not in captured.out + captured.err
    assert str(directory) not in captured.out + captured.err
