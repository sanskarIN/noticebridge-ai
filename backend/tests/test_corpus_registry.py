"""Strict metadata, held-out split, provenance, and freeze tests."""

from __future__ import annotations

import copy
import dataclasses
import json

import pytest

from noticebridge.corpus_registry import (
    CORPUS_SCHEMA,
    append_source,
    audit_registry,
    corpus_digest,
    freeze_registry,
    load_registry,
    make_source,
    new_registry,
    safe_source_url,
)
from noticebridge.corpus_similarity import signature_from_pages
from noticebridge.review_wire import ReviewWireError

A = "a" * 64
B = "b" * 64
BASE = dict(
    issuer_id="university",
    event_family="examination-2026",
    notice_role="original",
    cohort="development",
    sha256=A,
    pdf_bytes=840,
    page_count=1,
    source_filename="notice.pdf",
    source_url="https://university.edu.in/notice.pdf",
    retrieved_on="2026-11-30",
    published_on="2026-11-24",
    rights="link_only",
    permission_note="Source URL only",
)


def make(**edits):
    return make_source(**{**BASE, **edits})


def corpus(*records):
    result = new_registry()
    for record in records:
        result = append_source(result, record)
    return result


@pytest.mark.parametrize(
    "field,value",
    [
        ("issuer_id", "A"),
        ("issuer_id", "a"),
        ("issuer_id", "a?b"),
        ("issuer_id", "a" * 65),
        ("issuer_id", "a/b"),
        ("event_family", ""),
        ("event_family", "EXAM"),
        ("event_family", "exam/family"),
        ("event_family", "x" * 97),
        ("event_family", "exam:2026"),
        ("event_family", "exam?subject"),
        ("notice_role", "draft"),
        ("notice_role", "all"),
        ("cohort", "training"),
        ("cohort", "private"),
        ("rights", "public_domain"),
        ("rights", "disallowed"),
        ("sha256", "Z" * 64),
        ("sha256", "A" * 64),
        ("sha256", "ff"),
        ("sha256", ""),
        ("pdf_bytes", 0),
        ("pdf_bytes", -1),
        ("pdf_bytes", 10 * 1024 * 1024 + 1),
        ("pdf_bytes", True),
        ("pdf_bytes", 7.5),
        ("page_count", 0),
        ("page_count", 81),
        ("page_count", True),
        ("page_count", "2"),
        ("source_filename", "../notice.pdf"),
        ("source_filename", "folder/notice.pdf"),
        ("source_filename", "folder\\notice.pdf"),
        ("source_filename", ".hidden.pdf"),
        ("source_filename", "notice.txt"),
        ("source_filename", "notice\u202egnp.pdf"),
        ("source_filename", "a" * 201 + ".pdf"),
        ("source_filename", ""),
        ("retrieved_on", "Nov 30 2026"),
        ("retrieved_on", "2026-13-01"),
        ("retrieved_on", "2026-02-29"),
        ("retrieved_on", "2026-1-01"),
        ("retrieved_on", "1899-12-31"),
        ("retrieved_on", "2201-01-01"),
        ("published_on", "2026-12-01"),
        ("published_on", "2026-02-29"),
        ("published_on", "2026-11-31"),
        ("published_on", 0),
        ("permission_note", "a" * 701),
        ("permission_note", "abc\u202epdf"),
        ("source_url", "http://university.edu.in/notice.pdf"),
        ("source_url", "file:///notice.pdf"),
        ("source_url", "https://localhost/a.pdf"),
        ("source_url", "https://127.0.0.1/a.pdf"),
        ("source_url", "https://192.168.1.1/a.pdf"),
        ("source_url", "https://10.0.0.4/a.pdf"),
        ("source_url", "https://169.254.169.254/latest/meta-data"),
        ("source_url", "https://university.edu.in:8443/a.pdf"),
        ("source_url", "https://person:secret@university.edu.in/a.pdf"),
        ("source_url", "https://university.edu.in/a.pdf#fragment"),
        ("source_url", "https://university.edu.in/file path.pdf"),
        ("source_url", "https://university.example/a.pdf"),
        ("source_url", "https://university.internal/a.pdf"),
        ("source_url", "https://university.local/a.pdf"),
        ("source_url", "https://university.test/a.pdf"),
        ("source_url", "https://university.edu.in\u202e/a.pdf"),
        ("source_url", "https://university.edu.in:invalid/a.pdf"),
        ("source_url", "https://[::1]/a.pdf"),
        ("source_url", "https://university.edu.in./a.pdf"),
    ],
)
def test_invalid_source_fields_fail_closed(field, value):
    with pytest.raises((ReviewWireError, ValueError)):
        make(**{field: value})


def test_deterministic_identity_binds_event_revision_and_fingerprint():
    a = make()
    assert a == make()
    assert (
        len(
            {
                a.source_id,
                make(sha256=B).source_id,
                make(notice_role="revised").source_id,
                make(event_family="next-exam").source_id,
            }
        )
        == 4
    )
    assert a.source_id.startswith("src-") and len(a.source_id) == 28


def test_real_sources_require_url_fictional_do_not():
    with pytest.raises(ReviewWireError):
        make(source_url=None)
    assert make(cohort="fictional_demo", source_url=None).source_url is None


def test_publication_date_is_optional_but_cannot_follow_retrieval():
    assert make(published_on=None).published_on is None
    assert make(published_on="2026-11-30").published_on == "2026-11-30"
    with pytest.raises(ReviewWireError):
        make(published_on="2026-12-01")


def test_permission_safe_requires_a_explicit_rationale():
    with pytest.raises(ReviewWireError):
        make(rights="permission_safe", permission_note="yes")
    assert (
        make(rights="permission_safe", permission_note="Permission granted in email").rights
        == "permission_safe"
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://nta.ac.in/docs/a.pdf",
        "https://notices.university.edu.in:443/revision.pdf",
        "https://data.gov.in/notice?version=3",
        "https://8.8.8.8/a.pdf",
    ],
)
def test_public_https_metadata_is_allowed_without_network(url):
    assert safe_source_url(url) == url


def test_initial_corpus_is_not_yet_a_frozen_or_scored_dataset():
    registry = new_registry()
    assert registry.kind == CORPUS_SCHEMA
    assert registry.state == "collecting"
    assert registry.sources == ()
    assert registry.authority_verified is False
    assert registry.accuracy_established is False
    assert load_registry(registry.to_dict()) == registry


def test_cannot_freeze_an_empty_corpus():
    with pytest.raises(ReviewWireError, match="empty"):
        freeze_registry(new_registry())


def test_frozen_corpus_preserves_sources_and_refuses_appends():
    registry = corpus(make(), make(sha256=B, notice_role="revised"))
    frozen = freeze_registry(registry)
    assert frozen.sources == registry.sources
    assert frozen.state == "frozen"
    assert corpus_digest(frozen) != corpus_digest(registry)
    assert freeze_registry(frozen) == frozen
    with pytest.raises(ReviewWireError):
        append_source(frozen, make(sha256="c" * 64))


def test_duplicate_source_id_fails_closed():
    a = make()
    with pytest.raises(ReviewWireError, match="Duplicate"):
        corpus(a, a)


def test_exact_bytes_cannot_cross_development_holdout_even_under_new_family():
    with pytest.raises(ReviewWireError, match="Identical"):
        corpus(make(), make(issuer_id="college", event_family="other", cohort="holdout"))


def test_same_family_cannot_cross_cohorts_even_if_source_bytes_differ():
    with pytest.raises(ReviewWireError, match="family"):
        corpus(make(), make(sha256=B, notice_role="revised", cohort="holdout"))


def test_same_event_can_have_original_and_revised_in_same_cohort():
    source = corpus(make(), make(sha256=B, notice_role="revised"))
    assert len(source.sources) == 2


def test_same_role_revisions_get_review_warning_not_silent_deduplication():
    result = audit_registry(corpus(make(), make(sha256=B)))
    assert result.repeated_notice_roles == 1
    assert any("same-role" in text for text in result.warnings)


def test_heldout_issuer_diversity_is_not_inferred_from_one_source():
    one = audit_registry(corpus(make(cohort="holdout")))
    assert one.heldout_event_count == 1
    assert any("two recorded issuers" in text for text in one.warnings)
    two = audit_registry(
        corpus(
            make(cohort="holdout"),
            make(cohort="holdout", sha256=B, issuer_id="college", event_family="new"),
        )
    )
    assert two.heldout_event_count == 2
    assert not any("two recorded issuers" in text for text in two.warnings)


def test_unknown_rights_and_link_only_sources_remain_private():
    audit = audit_registry(
        corpus(
            make(rights="unknown"),
            make(sha256=B, issuer_id="college", event_family="other", rights="link_only"),
        )
    )
    assert audit.unknown_rights == 1
    assert audit.private_only_sources == 2
    assert audit.no_source_url == 0
    assert audit.valid


def test_fictional_demo_without_source_url_is_counted():
    audit = audit_registry(corpus(make(cohort="fictional_demo", source_url=None)))
    assert audit.no_source_url == 1
    assert audit.cohort_counts["fictional_demo"] == 1


def test_corpus_audit_cannot_claim_authority_or_zero_accuracy_error():
    audit = audit_registry(corpus(make())).summary()
    assert audit["cross_cohort_byte_collisions"] == 0
    assert audit["cross_cohort_family_collisions"] == 0
    assert audit["unknown_rights"] == 0
    assert "accuracy_established" not in audit
    assert audit["warnings"]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda raw: raw.update(schema_version="1"),
        lambda raw: raw.update(schema_version=2),
        lambda raw: raw.update(schema_version=True),
        lambda raw: raw.update(kind="other"),
        lambda raw: raw.update(state="published"),
        lambda raw: raw.update(authority_verified=True),
        lambda raw: raw.update(authority_verified=0),
        lambda raw: raw.update(accuracy_established=True),
        lambda raw: raw.update(accuracy_established=None),
        lambda raw: raw.update(sources={}),
        lambda raw: raw.update(extra="field"),
        lambda raw: raw.pop("state"),
        lambda raw: raw.pop("sources"),
    ],
)
def test_invalid_corpus_wire_schema_fails_closed(mutation):
    raw = new_registry().to_dict()
    mutation(raw)
    with pytest.raises((ReviewWireError, ValueError)):
        load_registry(raw)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda item: item.update(source_id="src-" + "f" * 24),
        lambda item: item.update(source_id="src-xyz"),
        lambda item: item.pop("source_id"),
        lambda item: item.pop("page_count"),
        lambda item: item.update(text_signature={}),
        lambda item: item.update(extra="unexpected"),
        lambda item: item.update(source_url="http://evil.com"),
        lambda item: item.update(page_count=True),
        lambda item: item.update(rights="fake"),
        lambda item: item.update(sha256="not-digest"),
        lambda item: item.update(source_filename="../a.pdf"),
        lambda item: item.update(cohort="other"),
        lambda item: item.update(notice_role="draft"),
        lambda item: item.update(issuer_id="INJECT"),
        lambda item: item.update(retrieved_on="not-a-date"),
        lambda item: item.update(permission_note="\x00"),
    ],
)
def test_nested_source_schema_mutations_fail_closed(mutation):
    raw = corpus(make()).to_dict()
    mutation(raw["sources"][0])
    with pytest.raises((ReviewWireError, ValueError)):
        load_registry(raw)


def test_corpus_import_cannot_ignore_duplicate_records():
    raw = corpus(make()).to_dict()
    raw["sources"].append(copy.deepcopy(raw["sources"][0]))
    with pytest.raises(ReviewWireError, match="Duplicate"):
        load_registry(raw)


def test_import_rejects_same_bytes_in_holdout():
    raw = corpus(make()).to_dict()
    raw["sources"].append(
        dataclasses.asdict(make(cohort="holdout", issuer_id="college", event_family="other"))
    )
    with pytest.raises(ReviewWireError, match="Identical"):
        load_registry(raw)


def test_import_rejects_same_family_in_holdout():
    raw = corpus(make()).to_dict()
    raw["sources"].append(
        dataclasses.asdict(make(cohort="holdout", sha256=B, notice_role="revised"))
    )
    with pytest.raises(ReviewWireError, match="family"):
        load_registry(raw)


def test_text_signatures_must_bind_to_exact_pdf_fingerprint():
    signature = signature_from_pages(
        [" ".join(f"word{x}" for x in range(40))], sha256=A, expected_pages=1
    )
    registry = corpus(make(text_signature=signature))
    assert load_registry(registry.to_dict()) == registry
    with pytest.raises(ReviewWireError):
        make(sha256=B, text_signature=signature)


def test_page_count_of_text_signatures_must_match():
    signature = signature_from_pages(
        ["Some test source text", "Second PDF page"], sha256=A, expected_pages=2
    )
    with pytest.raises(ReviewWireError):
        make(text_signature=signature)


def test_near_duplicate_warnings_do_not_invalidate_event_label_checks():
    text = " ".join(f"index{i}" for i in range(70))
    a = make(text_signature=signature_from_pages([text], sha256=A, expected_pages=1))
    b = make(
        sha256=B,
        issuer_id="college",
        event_family="other",
        cohort="holdout",
        text_signature=signature_from_pages([text], sha256=B, expected_pages=1),
    )
    audit = audit_registry(corpus(a, b))
    assert audit.near_duplicate_warnings == 1
    assert any("near-duplicate" in text for text in audit.warnings)


def test_digest_changes_with_order_or_metadata():
    a = make()
    b = make(sha256=B, issuer_id="college", event_family="other")
    assert corpus_digest(corpus(a, b)) != corpus_digest(corpus(b, a))
    assert corpus_digest(corpus(a, b)) != corpus_digest(
        corpus(a, make(sha256=B, issuer_id="college", event_family="other", rights="unknown"))
    )


def test_source_url_metadata_does_not_prove_issuer_identity():
    source = make(issuer_id="nta", source_url="https://university.edu.in/a.pdf")
    assert source.issuer_id == "nta"
    assert source.source_url.startswith("https://university.edu.in/")


def test_corpus_round_trip_with_frozen_snapshot():
    frozen = freeze_registry(corpus(make(), make(sha256=B, notice_role="revised")))
    revived = load_registry(json.loads(json.dumps(frozen.to_dict())))
    assert revived == frozen
    assert corpus_digest(revived) == corpus_digest(frozen)
