"""Local inventory, pinning, tamper detection and status boundary tests."""

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from noticebridge import chat_collection_bundle as bundle


FULL = {"snapshot", "packet", "quality", "references", "overlap", "usage"}
SECRET = b"private applicant name and confidential PDF text"


def put(root, role, data=SECRET):
    path = root / bundle.ARTIFACTS[role].filename
    path.write_bytes(data)
    return path


def populate(root, roles):
    for role in roles:
        put(root, role, SECRET + role.encode())
    return bundle.create_manifest(root)


def inspection(roles, **changes):
    value = bundle.Inspection(
        documents=2,
        native_coverage_limited=False,
        pdf_set_matches=True if "packet" in roles else None,
        checks=tuple(bundle.Check(role) for role in roles),
        question_turns=1 if "packet" in roles else None,
    )
    return replace(value, **changes)


def audit(root, manifest, *, outcome=None, **kwargs):
    roles = {pin.role for pin in bundle.parse_manifest(manifest)}
    selected = outcome or inspection(roles)
    if "pdfs" not in kwargs and selected.pdf_set_matches is not None:
        kwargs["pdfs"] = [Path("fixture.pdf")]
    return bundle.verify_bundle(
        root, manifest, lambda artifacts, pdfs: selected, **kwargs,
    )


def test_manifest_deterministic_and_quote_free(tmp_path):
    raw = populate(tmp_path, FULL)
    assert raw == bundle.create_manifest(tmp_path)
    parsed = bundle.parse_manifest(raw)
    assert [pin.role for pin in parsed] == sorted(FULL)
    for pin in parsed:
        expected = SECRET + pin.role.encode()
        assert pin.sha256 == bundle.digest(expected)
        assert pin.size == len(expected)
    assert SECRET not in raw
    assert str(tmp_path).encode() not in raw
    assert json.loads(raw)["authority_verified"] is False


def test_unknown_files_not_read_or_published(tmp_path):
    raw = populate(tmp_path, {"snapshot"})
    (tmp_path / "private_notes.txt").write_bytes(SECRET)
    (tmp_path / "subdirectory").mkdir()
    assert bundle.create_manifest(tmp_path) == raw
    result = audit(tmp_path, raw)
    assert result["status"] == "incomplete"
    assert "private_notes" not in str(result)


@pytest.mark.parametrize("roles", [set(), {"packet"}, {"snapshot", "usage"},
                                    {"snapshot", "question_brief"}, {"snapshot", "evaluation"},
                                    {"snapshot", "variants"}, {"snapshot", "question_difference"}])
def test_required_dependencies_rejected(tmp_path, roles):
    for role in roles:
        put(tmp_path, role)
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(tmp_path)


@pytest.mark.parametrize("bad", [b"", b"[]", b"null", b"\xff", b"{", b"{}", b" " * 20000,
                                  b'{"a":NaN}', b'{"a":Infinity}', b'{"a":1,"a":2}',
                                  b"[" * 2000 + b"]" * 2000])
def test_invalid_manifest_decoding(bad):
    with pytest.raises(bundle.BundleError):
        bundle.parse_manifest(bad)


@pytest.mark.parametrize("mutate", [
    lambda m: m.update(format="other"),
    lambda m: m.update(version=True),
    lambda m: m.update(version=2),
    lambda m: m.update(version=1.0),
    lambda m: m.update(policy="verified source"),
    lambda m: m.update(authority_verified=0),
    lambda m: m.update(authority_verified=True),
    lambda m: m.update(extra=1),
    lambda m: m.pop("policy"),
    lambda m: m.update(artifacts={}),
    lambda m: m.update(artifacts=[]),
    lambda m: m["artifacts"].append(m["artifacts"][0]),
    lambda m: m["artifacts"].reverse(),
    lambda m: m["artifacts"][0].update(role="../secret"),
    lambda m: m["artifacts"][0].update(role=[]),
    lambda m: m["artifacts"][0].update(role="pdf"),
    lambda m: m["artifacts"][0].update(bytes=True),
    lambda m: m["artifacts"][0].update(bytes=0),
    lambda m: m["artifacts"][0].update(bytes=-1),
    lambda m: m["artifacts"][0].update(bytes=100 * bundle.MIB),
    lambda m: m["artifacts"][0].update(bytes=4.0),
    lambda m: m["artifacts"][0].update(sha256="f" * 63),
    lambda m: m["artifacts"][0].update(sha256="F" * 64),
    lambda m: m["artifacts"][0].update(sha256="f" * 64 + "\n"),
    lambda m: m["artifacts"][0].update(sha256=1),
    lambda m: m["artifacts"][0].update(path="a.json"),
    lambda m: m["artifacts"][0].pop("bytes"),
    lambda m: m["artifacts"].pop(-2),  # snapshot removed from sorted FULL
])
def test_manifest_schema_fail_closed(tmp_path, mutate):
    raw = populate(tmp_path, FULL)
    value = json.loads(raw)
    mutate(value)
    with pytest.raises(bundle.BundleError):
        bundle.parse_manifest(bundle.canonical_json(value))


def test_duplicate_nested_key_rejected(tmp_path):
    raw = populate(tmp_path, FULL)
    raw = raw.replace(b'"role": "overlap",', b'"role": "overlap", "role": "overlap",', 1)
    with pytest.raises(bundle.BundleError):
        bundle.parse_manifest(raw)


@pytest.mark.parametrize("change", ["remove", "append", "same_size", "empty", "extra", "directory"])
def test_artifact_changes_detected_before_auditor(tmp_path, change):
    raw = populate(tmp_path, FULL)
    path = tmp_path / "quality.json"
    if change == "remove":
        path.unlink()
    elif change == "append":
        path.write_bytes(path.read_bytes() + b"!")
    elif change == "same_size":
        path.write_bytes(b"!" + path.read_bytes()[1:])
    elif change == "empty":
        path.write_bytes(b"")
    elif change == "extra":
        put(tmp_path, "labels")
    elif change == "directory":
        path.unlink()
        path.mkdir()

    def never(*_args):
        pytest.fail("Auditor must not see unpinned data")

    with pytest.raises(bundle.BundleError):
        bundle.verify_bundle(tmp_path, raw, never)


def test_expected_manifest_hash_pins_exact_bytes(tmp_path):
    raw = populate(tmp_path, FULL)
    expected = bundle.digest(raw)
    result = audit(tmp_path, raw, expected_manifest_sha256=expected)
    assert result["expected_manifest_digest_matched"] is True
    assert result["manifest_authenticated"] is False
    assert audit(tmp_path, raw)["expected_manifest_digest_matched"] is False
    reformatted = json.dumps(json.loads(raw)).encode()
    assert bundle.parse_manifest(reformatted) == bundle.parse_manifest(raw)
    with pytest.raises(bundle.BundleError):
        audit(tmp_path, reformatted, expected_manifest_sha256=expected)


@pytest.mark.parametrize("value", ["", "f" * 64, "G" * 64, "0" * 63, "a" * 65, 1])
def test_reject_wrong_or_invalid_expected_digest(tmp_path, value):
    raw = populate(tmp_path, FULL)
    with pytest.raises(bundle.BundleError):
        audit(tmp_path, raw, expected_manifest_sha256=value)


def test_artifact_bytes_loaded_once(tmp_path):
    raw = populate(tmp_path, FULL)

    def inspector(artifacts, pdfs):
        before = artifacts["snapshot"]
        put(tmp_path, "snapshot", b"changed after load")
        assert artifacts["snapshot"] == before
        assert before == SECRET + b"snapshot"
        assert pdfs == [Path("fixture.pdf")]
        return inspection(set(artifacts))

    assert bundle.verify_bundle(
        tmp_path, raw, inspector, pdfs=[Path("fixture.pdf")]
    )["status"] == "structurally_consistent"
    with pytest.raises(bundle.BundleError):
        audit(tmp_path, raw)


def test_symlink_artifacts_and_root_rejected(tmp_path):
    actual = tmp_path / "real"
    actual.mkdir()
    raw = populate(actual, FULL)
    source = actual / "snapshot.json"
    target = tmp_path / "target.json"
    source.rename(target)
    try:
        source.symlink_to(target)
        alias = tmp_path / "alias"
        alias.symlink_to(actual, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(actual)
    with pytest.raises(bundle.BundleError):
        audit(actual, raw)
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(alias)
    source.unlink()
    source.symlink_to(tmp_path / "missing")
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(actual)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFO test")
def test_fifo_not_opened(tmp_path):
    os.mkfifo(tmp_path / "snapshot.json")
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(tmp_path)


def test_size_budget_is_enforced_on_real_files(tmp_path, monkeypatch):
    path = put(tmp_path, "snapshot", b"012345")
    monkeypatch.setitem(bundle.ARTIFACTS, "snapshot", bundle.Artifact("snapshot.json", 5))
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(tmp_path)
    path.write_bytes(b"12345")
    assert bundle.parse_manifest(bundle.create_manifest(tmp_path))[0].size == 5
    path.write_bytes(b"")
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(tmp_path)


def test_total_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "MAX_TOTAL", 8)
    put(tmp_path, "snapshot", b"12345")
    put(tmp_path, "packet", b"12345")
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(tmp_path)
    put(tmp_path, "packet", b"123")
    assert sum(pin.size for pin in bundle.parse_manifest(bundle.create_manifest(tmp_path))) == 8


@pytest.mark.parametrize("status,changes,reasons", [
    ("structurally_consistent", {}, []),
    ("incomplete", {"pdf_set_matches": None}, ["pdf_bytes_unchecked"]),
    ("incomplete", {"question_turns": 0}, ["no_recorded_question_turns"]),
    ("pdf_set_mismatch", {"pdf_set_matches": False}, []),
    ("pdf_set_mismatch", {"pdf_set_matches": False, "question_turns": 0},
     ["no_recorded_question_turns"]),
    ("consistent_with_review_flags", {"native_coverage_limited": True}, []),
])
def test_status_is_not_a_release_decision(tmp_path, status, changes, reasons):
    raw = populate(tmp_path, FULL)
    result = audit(tmp_path, raw, outcome=inspection(FULL, **changes))
    assert result["status"] == status
    assert result["incomplete_reasons"] == reasons
    for key in ("authority_verified", "answer_accuracy_verified", "native_extraction_replayed",
                "retrieval_replayed", "human_label_independence_verified",
                "manifest_authenticated", "evaluation_adequacy_verified",
                "collection_answer_coverage_verified", "release_readiness_verified"):
        assert result[key] is False
    assert SECRET not in bundle.canonical_json(result)
    assert str(tmp_path).encode() not in bundle.canonical_json(result)


def test_missing_required_artifacts_identified(tmp_path):
    roles = {"snapshot", "packet"}
    raw = populate(tmp_path, roles)
    result = audit(tmp_path, raw)
    assert result["missing_required_roles"] == ["overlap", "quality", "references", "usage"]
    assert result["status"] == "incomplete"


def test_single_document_does_not_require_overlap(tmp_path):
    roles = FULL - {"overlap"}
    raw = populate(tmp_path, roles)
    result = audit(tmp_path, raw, outcome=inspection(roles, documents=1))
    assert result["status"] == "structurally_consistent"
    assert not result["missing_required_roles"]


def test_scope_and_review_flags_distinct(tmp_path):
    raw = populate(tmp_path, FULL)
    checks = tuple(bundle.Check(role, role != "overlap", role == "quality") for role in FULL)
    result = audit(tmp_path, raw, outcome=inspection(FULL, checks=checks))
    assert result["status"] == "incomplete"
    assert result["limited_scope_roles"] == ["overlap"]
    assert result["review_required_roles"] == ["quality"]
    checks = tuple(bundle.Check(role, review_required=role == "quality") for role in FULL)
    result = audit(tmp_path, raw, outcome=inspection(FULL, checks=checks))
    assert result["status"] == "consistent_with_review_flags"


def test_labels_only_do_not_establish_evaluation(tmp_path):
    roles = FULL | {"labels"}
    raw = populate(tmp_path, roles)
    result = audit(tmp_path, raw)
    assert result["incomplete_reasons"] == ["labels_without_recorded_evaluation"]
    roles.add("evaluation")
    raw = populate(tmp_path, roles)
    result = audit(tmp_path, raw)
    assert result["status"] == "structurally_consistent"
    assert result["human_label_independence_verified"] is False


@pytest.mark.parametrize("changes", [
    {"documents": True}, {"documents": 0}, {"documents": 7},
    {"native_coverage_limited": 0}, {"pdf_set_matches": 1},
    {"question_turns": True}, {"question_turns": 25}, {"question_turns": None},
    {"checks": ()}, {"checks": (bundle.Check("secret text"),)},
    {"checks": (bundle.Check("snapshot"), bundle.Check("snapshot"))},
    {"checks": (bundle.Check("snapshot", full_scope=1),)},
])
def test_malformed_inspection_rejected(tmp_path, changes):
    raw = populate(tmp_path, FULL)
    with pytest.raises(bundle.BundleError):
        audit(tmp_path, raw, outcome=inspection(FULL, **changes))


def test_explicit_pdf_paths_forwarded(tmp_path):
    raw = populate(tmp_path, FULL)
    pdfs = [Path("private-one.pdf"), Path("private-two.pdf")]

    def inspector(artifacts, received):
        assert received == pdfs
        return inspection(set(artifacts))

    result = bundle.verify_bundle(tmp_path, raw, inspector, pdfs=pdfs)
    assert "private-one" not in str(result)


@pytest.mark.parametrize("pdfs", [[], [Path("x.pdf")] * 7])
def test_invalid_pdf_count(tmp_path, pdfs):
    raw = populate(tmp_path, FULL)
    with pytest.raises(bundle.BundleError):
        audit(tmp_path, raw, pdfs=pdfs)


def test_pdf_option_without_packet_rejected(tmp_path):
    raw = populate(tmp_path, {"snapshot"})
    with pytest.raises(bundle.BundleError):
        audit(tmp_path, raw, pdfs=[Path("x.pdf")])


def test_inspector_rejection_propagates(tmp_path):
    raw = populate(tmp_path, FULL)

    def reject(*_args):
        raise bundle.BundleError("Invalid artifact")

    with pytest.raises(bundle.BundleError):
        bundle.verify_bundle(tmp_path, raw, reject)


@pytest.mark.parametrize("pdfs,match", [(None, True), (None, False), ([Path("a.pdf")], None)])
def test_pdf_status_cannot_claim_an_unperformed_check(tmp_path, pdfs, match):
    raw = populate(tmp_path, FULL)
    with pytest.raises(bundle.BundleError):
        audit(tmp_path, raw, outcome=inspection(FULL, pdf_set_matches=match), pdfs=pdfs)


def test_pin_detects_file_replacement_during_open(tmp_path, monkeypatch):
    path = put(tmp_path, "snapshot", b"original")
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"modified")
    real_open = os.open

    def swap(target, flags, *args, **kwargs):
        if Path(target) == path:
            replacement.replace(path)
        return real_open(target, flags, *args, **kwargs)

    monkeypatch.setattr(bundle.os, "open", swap)
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(tmp_path)


def test_pin_detects_inventory_added_during_read(tmp_path, monkeypatch):
    put(tmp_path, "snapshot")
    read = bundle.read_regular

    def add_artifact(path, maximum):
        raw = read(path, maximum)
        put(tmp_path, "quality")
        return raw

    monkeypatch.setattr(bundle, "read_regular", add_artifact)
    with pytest.raises(bundle.BundleError):
        bundle.create_manifest(tmp_path)


def test_verify_detects_inventory_added_during_read(tmp_path, monkeypatch):
    raw = populate(tmp_path, FULL)
    read = bundle.read_regular

    def add_artifact(path, maximum):
        data = read(path, maximum)
        put(tmp_path, "labels")
        return data

    monkeypatch.setattr(bundle, "read_regular", add_artifact)
    with pytest.raises(bundle.BundleError):
        audit(tmp_path, raw)
