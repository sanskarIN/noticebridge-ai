"""Immutable local corpus snapshots and safe batch registration."""

from __future__ import annotations

import hashlib
import json

import pymupdf
import pytest

from noticebridge.corpus_registry import load_registry, new_registry
from noticebridge.corpus_store import (
    CorpusStoreError,
    add_local_source,
    append_batch,
    fingerprint_source,
    freeze_and_write,
    initialize_registry,
    read_registry,
    read_source_bytes,
    verify_source,
    write_registry,
)
from noticebridge.review_wire import ReviewWireError


def source(
    tmp_path, name="notice.pdf", content="Examination application deadline revised to 15 May 2026"
):
    path = tmp_path / name
    doc = pymupdf.open()
    page = doc.new_page()
    if content:
        page.insert_text((30, 55), content, fontsize=9)
    path.write_bytes(doc.tobytes())
    doc.close()
    return path


def attrs(**overrides):
    return {
        "page_count": 1,
        "issuer_id": "university",
        "event_family": "exam-2026",
        "notice_role": "original",
        "cohort": "development",
        "source_url": "https://university.edu.in/notice.pdf",
        "retrieved_on": "2026-11-30",
        "published_on": None,
        "rights": "link_only",
        "permission_note": "",
        "index_text": True,
        **overrides,
    }


def batch_spec(**edits):
    return {"path": "notice.pdf", **attrs(), **edits}


def local_record(path, **overrides):
    result, record = add_local_source(new_registry(), path=path, **attrs(**overrides))
    return result, record


def test_read_local_pdf_is_exact_not_text_reencoded(tmp_path):
    path = source(tmp_path)
    assert read_source_bytes(path) == path.read_bytes()
    assert read_source_bytes(path).startswith(b"%PDF-")


@pytest.mark.parametrize(
    "name,data",
    [
        ("bad.txt", b"%PDF-valid-name-wrong"),
        ("empty.pdf", b""),
        ("junk.pdf", b"not PDF"),
        ("over.pdf", b"%PDF-" + b"x" * (10 * 1024 * 1024)),
    ],
)
def test_rejects_missing_or_oversized_or_nonpdf_content(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    with pytest.raises(CorpusStoreError):
        read_source_bytes(path)


def test_missing_local_source_produces_quote_free_error(tmp_path):
    with pytest.raises(CorpusStoreError, match="Cannot read"):
        read_source_bytes(tmp_path / "missing.pdf")


def test_local_fingerprint_matches_bytes_and_pages(tmp_path):
    path = source(tmp_path)
    signature = fingerprint_source(path, page_count=1)
    assert signature.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert signature.size == path.stat().st_size
    assert signature.page_count == 1
    assert signature.text_signature["sha256"] == signature.sha256
    assert signature.text_signature["issuer_authenticated"] is False


def test_no_text_index_still_validates_page_count(tmp_path):
    path = source(tmp_path)
    fingerprint = fingerprint_source(path, page_count=1, index_text=False)
    assert fingerprint.text_signature is None
    with pytest.raises(CorpusStoreError, match="page count"):
        fingerprint_source(path, page_count=2, index_text=False)


@pytest.mark.parametrize("pages", [0, 2, 81, -1, True, "1"])
def test_wrong_local_page_count_is_rejected(tmp_path, pages):
    path = source(tmp_path)
    with pytest.raises(CorpusStoreError):
        fingerprint_source(path, page_count=pages)


def test_add_file_sets_permission_and_source_context(tmp_path):
    path = source(tmp_path)
    registry, record = local_record(path)
    assert len(registry.sources) == 1
    assert record.issuer_id == "university"
    assert record.notice_role == "original"
    assert record.cohort == "development"
    assert record.pdf_bytes == path.stat().st_size
    assert record.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert record.source_filename == path.name
    assert registry.authority_verified is False


def test_add_can_opt_out_of_text_index(tmp_path):
    path = source(tmp_path)
    registry, record = local_record(path, index_text=False)
    assert record.text_signature is None
    assert len(registry.sources) == 1


def test_add_to_frozen_registry_does_not_open_file_worker(tmp_path, monkeypatch):
    path = source(tmp_path)
    registry, record = local_record(path)
    frozen = load_registry({**registry.to_dict(), "state": "frozen"})

    def not_called(*args, **kwargs):
        pytest.fail("Cannot parse PDF while editing a frozen registry")

    monkeypatch.setattr("noticebridge.corpus_store.fingerprint_source", not_called)
    with pytest.raises(ReviewWireError, match="Frozen"):
        add_local_source(frozen, path=path, **attrs())


def test_invalid_metadata_fails_before_starting_pdf_parser(tmp_path, monkeypatch):
    path = source(tmp_path)

    def not_called(*args, **kwargs):
        pytest.fail("Invalid metadata should fail before PDF parser startup")

    monkeypatch.setattr("noticebridge.corpus_store.fingerprint_source", not_called)
    with pytest.raises(ReviewWireError):
        add_local_source(new_registry(), path=path, **attrs(issuer_id=".."))


def test_register_existing_record_raises_instead_of_deduplicating(tmp_path):
    path = source(tmp_path)
    registry, record = local_record(path)
    with pytest.raises(ReviewWireError, match="Duplicate"):
        add_local_source(registry, path=path, **attrs())


def test_register_same_family_different_role_is_permitted(tmp_path):
    old = source(tmp_path, name="old.pdf")
    new = source(tmp_path, name="new.pdf", content="Deadline moved to 19 June 2026")
    registry, first = add_local_source(new_registry(), path=old, **attrs())
    updated, second = add_local_source(registry, path=new, **attrs(notice_role="revised"))
    assert len(updated.sources) == 2
    assert first.sha256 != second.sha256


def test_register_same_family_other_cohort_is_blocked(tmp_path):
    old = source(tmp_path, name="old.pdf")
    new = source(tmp_path, name="new.pdf", content="Deadline moved to 19 June 2026")
    registry, first = add_local_source(new_registry(), path=old, **attrs())
    with pytest.raises(ReviewWireError, match="family"):
        add_local_source(registry, path=new, **attrs(notice_role="revised", cohort="holdout"))


def test_register_same_bytes_cross_cohort_is_blocked(tmp_path):
    path = source(tmp_path)
    registry, first = local_record(path)
    with pytest.raises(ReviewWireError, match="Identical"):
        add_local_source(
            registry,
            path=path,
            **attrs(cohort="holdout", issuer_id="college", event_family="other-exam"),
        )


def test_verify_source_checks_exact_hash_and_byte_count(tmp_path):
    path = source(tmp_path)
    registry, record = local_record(path)
    verified = verify_source(path, record)
    assert verified["byte_fingerprint_matches"] is True
    assert verified["native_text_reindexed"] is False
    assert verified["source_authenticity_verified"] is False
    assert verified["publisher_authority_verified"] is False
    path.write_bytes(path.read_bytes() + b" ")
    tampered = verify_source(path, record)
    assert tampered["byte_fingerprint_matches"] is False


def test_reindex_verifies_native_text_canonical_signature(tmp_path):
    path = source(tmp_path)
    _, record = local_record(path)
    verified = verify_source(path, record, reindex=True)
    assert verified["byte_fingerprint_matches"] is True
    assert verified["native_text_reindexed"] is True


def test_unindexed_source_can_still_be_reindexed(tmp_path):
    path = source(tmp_path)
    _, record = local_record(path, index_text=False)
    checked = verify_source(path, record, reindex=True)
    assert checked["native_text_reindexed"]


def test_registry_snapshot_is_private_and_round_trips(tmp_path):
    path = tmp_path / "source-v1.json"
    signature = initialize_registry(path)
    assert path.is_file()
    assert read_registry(path).sources == ()
    assert (
        signature
        == hashlib.sha256(
            json.dumps(
                read_registry(path).to_dict(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
    )


def test_snapshot_writer_refuses_overwrite_even_if_content_same(tmp_path):
    path = tmp_path / "source-v1.json"
    initialize_registry(path)
    first = path.read_bytes()
    with pytest.raises(ReviewWireError):
        initialize_registry(path)
    assert path.read_bytes() == first


def test_source_snapshot_is_immutable_after_frozen_copy(tmp_path):
    path = source(tmp_path)
    reg, record = local_record(path)
    output = tmp_path / "collecting.json"
    frozen = tmp_path / "frozen.json"
    collecting_hash = write_registry(output, reg)
    frozen_hash = freeze_and_write(reg, frozen)
    assert read_registry(output).state == "collecting"
    assert read_registry(frozen).state == "frozen"
    assert collecting_hash != frozen_hash
    with pytest.raises(ReviewWireError):
        freeze_and_write(reg, frozen)


@pytest.mark.parametrize(
    "relative",
    [
        "../notice.pdf",
        "../../secret.pdf",
        "sub/../../../private.pdf",
        "/etc/passwd.pdf",
        "C:\\folder\\notice.pdf",
        "sub\\notice.pdf",
        "",
        ".",
        ".hidden",
        "notice.txt",
        "x/" * 9 + "notice.pdf",
        "a" * 301 + ".pdf",
    ],
)
def test_batch_rejects_path_escape_and_invalid_pdf_names(tmp_path, relative):
    source(tmp_path)
    with pytest.raises((CorpusStoreError, ReviewWireError)):
        append_batch(new_registry(), [batch_spec(path=relative)], base_directory=tmp_path)


def test_batch_resolves_relative_pdf_files(tmp_path):
    source(tmp_path)
    reg, records = append_batch(new_registry(), [batch_spec()], base_directory=tmp_path)
    assert len(records) == 1
    assert reg.sources == records
    assert records[0].source_filename == "notice.pdf"


def test_batch_is_transactional_when_second_source_invalid(tmp_path):
    source(tmp_path)
    original = new_registry()
    with pytest.raises((CorpusStoreError, ReviewWireError)):
        append_batch(
            original, [batch_spec(), batch_spec(path="missing.pdf")], base_directory=tmp_path
        )
    assert original.sources == ()


def test_batch_rejects_duplicate_source_entries(tmp_path):
    source(tmp_path)
    with pytest.raises(ReviewWireError, match="Duplicate"):
        append_batch(new_registry(), [batch_spec(), batch_spec()], base_directory=tmp_path)


def test_batch_rejects_invalid_schema_without_opening_files(tmp_path):
    source(tmp_path)
    value = batch_spec()
    value["untrusted"] = "extra"
    with pytest.raises(ReviewWireError):
        append_batch(new_registry(), [value], base_directory=tmp_path)
    value = batch_spec()
    del value["rights"]
    with pytest.raises(ReviewWireError):
        append_batch(new_registry(), [value], base_directory=tmp_path)


def test_batch_rejects_empty_and_more_than_budget(tmp_path):
    with pytest.raises(ReviewWireError):
        append_batch(new_registry(), [], base_directory=tmp_path)
    with pytest.raises(ReviewWireError):
        append_batch(new_registry(), [batch_spec()] * 201, base_directory=tmp_path)


def test_batch_rejects_wrong_boolean_type(tmp_path):
    source(tmp_path)
    with pytest.raises(ReviewWireError):
        append_batch(new_registry(), [batch_spec(index_text=1)], base_directory=tmp_path)


def test_batch_prevents_symlink_outside_manifest_root(tmp_path):
    outside = tmp_path.parent / "outside-corpus.pdf"
    doc = pymupdf.open()
    doc.new_page()
    outside.write_bytes(doc.tobytes())
    doc.close()
    link = tmp_path / "notice.pdf"
    try:
        link.symlink_to(outside)
    except (NotImplementedError, OSError):
        pytest.skip("Symlink support is unavailable")
    try:
        with pytest.raises(CorpusStoreError, match="outside"):
            append_batch(new_registry(), [batch_spec()], base_directory=tmp_path)
    finally:
        outside.unlink(missing_ok=True)


def test_frozen_corpus_rejects_batch_early(tmp_path):
    source(tmp_path)
    reg, _ = local_record(tmp_path / "notice.pdf")
    frozen = load_registry({**reg.to_dict(), "state": "frozen"})
    with pytest.raises(ReviewWireError, match="Frozen"):
        append_batch(frozen, [batch_spec()], base_directory=tmp_path)
