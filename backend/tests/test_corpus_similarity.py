"""Regression matrix for limited, native-text-only source contamination hints."""

from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass

import pymupdf
import pytest

from noticebridge.corpus_similarity import (
    MAX_SHINGLES,
    MINHASH_PRIME,
    SIGNATURE_BANDS,
    SIGNATURE_COORDINATES,
    SIGNATURE_KIND,
    SignatureError,
    _bands,
    _minhash,
    estimated_similarity,
    native_pdf_signature,
    near_duplicate_pairs,
    normalize_words,
    shingles,
    signature_from_pages,
    validate_signature,
)

HASH_A = "a" * 64
HASH_B = "b" * 64
WORDS = (
    "The first university application deadline changed from Tuesday to Thursday in November 2026. "
)
ADDITIONAL = "Read the latest registration notice to learn whether you must submit the form again. "


def fingerprint(*paragraphs: str, sha: str = HASH_A):
    return signature_from_pages(paragraphs, sha256=sha, expected_pages=len(paragraphs))


@dataclass
class Item:
    source_id: str
    issuer_id: str
    event_family: str
    cohort: str
    text_signature: dict | None


def item(label: str, sig: dict, cohort: str = "development", issuer="nta", family="exam"):
    return Item(label, issuer, family, cohort, sig)


def pdf_file(*texts: str) -> bytes:
    doc = pymupdf.open()
    for text in texts:
        page = doc.new_page()
        if text:
            page.insert_text((30, 35), text, fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.mark.parametrize(
    "source,words",
    [
        ("A b C", ("a", "b", "c")),
        ("    ", ()),
        ("A\tB\nC", ("a", "b", "c")),
        ("ABC_123 DEF", ("abc", "123", "def")),
        ("exam—date", ("exam", "date")),
        ("नवंबर में परीक्षा", ("नव", "बर", "म", "पर", "क", "ष")),
        ("Amount ₹750", ("amount", "750")),
        ("one\u202e two", ("one", "two")),
        ("ＡＢＣＤＥ", ("abcde",)),
        ("'Hello' world", ("hello", "world")),
        ("state-of-the-art", ("state-of-the-art",)),
        ("it's a test", ("it's", "a", "test")),
        ("7,500.00 rupees", ("7", "500", "00", "rupees")),
        ("x" * 80 + " sample", ("sample",)),
    ],
)
def test_unicode_normalization_and_bidi_sanitization(source, words):
    assert normalize_words(source) == words


def test_shingles_are_order_sensitive_and_deduplicated():
    base = ("a", "b", "c", "d", "e", "f", "g")
    assert len(shingles(base)) == 3
    assert shingles(base) != shingles(reversed(base))
    assert len(shingles(("a", "b", "c", "d", "e") * 100)) == 5
    assert shingles(()) == set()
    assert len(shingles(("word",) * 1)) == 0


def test_shingles_are_capped_without_materializing_unbounded_input():
    class Stream:
        count = 0

        def __iter__(self):
            for index in range(50000):
                self.count += 1
                yield f"w{index}"

    stream = Stream()
    found = shingles(stream)
    assert len(found) <= MAX_SHINGLES
    assert stream.count <= MAX_SHINGLES + 5


def test_minhash_coordinates_are_reproducible_and_finite():
    numbers = shingles([f"word{i}" for i in range(120)])
    result = _minhash(numbers)
    assert result == _minhash(numbers)
    assert len(result) == SIGNATURE_COORDINATES
    assert all(0 <= int(value, 16) < MINHASH_PRIME for value in result)
    assert _minhash(set()) == ["0" * 16] * SIGNATURE_COORDINATES


def test_empty_source_is_explicitly_unusable():
    sig = fingerprint("")
    assert sig["pages_with_text"] == []
    assert sig["distinct_shingles"] == 0
    assert sig["usable"] is False
    assert sig["limited"] is False
    assert sig["text_characters"] == 0


def test_text_coverage_reports_page_numbers_without_excerpts():
    sig = fingerprint("", WORDS + ADDITIONAL, "", WORDS)
    assert sig["pages_with_text"] == [2, 4]
    assert sig["page_count"] == 4
    assert sig["usable"] is True
    assert WORDS not in repr(sig)
    validate_signature(sig, sha256=HASH_A, page_count=4)


def test_duplicate_sources_have_exactly_matching_coordinates():
    a = fingerprint(WORDS + ADDITIONAL)
    b = fingerprint(WORDS + ADDITIONAL, sha=HASH_B)
    assert a["coordinates"] == b["coordinates"]
    assert estimated_similarity(a, b) == 1


def test_completely_disjoint_texts_have_low_similarity():
    first = fingerprint(" ".join("first" + str(i) for i in range(100)))
    second = fingerprint(" ".join("second" + str(i) for i in range(100)), sha=HASH_B)
    assert estimated_similarity(first, second) < 0.2


def test_near_duplicates_need_review_not_issuer_claim():
    base = " ".join("notice" + str(i) for i in range(90))
    related = " ".join("notice" + str(i) for i in range(90)) + " additional revision"
    first = fingerprint(base)
    second = fingerprint(related, sha=HASH_B)
    warnings = near_duplicate_pairs(
        [
            item("source-a", first, "development", family="exam-1"),
            item("source-b", second, "holdout", family="exam-2"),
        ],
        threshold=0.5,
    )
    assert len(warnings) == 1
    assert warnings[0].crossed_cohorts is True
    assert warnings[0].interpretation == "manual_review_only"
    assert 0.5 <= warnings[0].estimated_jaccard <= 1


def test_unusable_text_never_triggers_false_duplicate_warning():
    sig = fingerprint("unreadable")
    assert sig["usable"] is False
    assert not near_duplicate_pairs([item("a", sig, family="a"), item("b", sig, family="b")])
    assert estimated_similarity(sig, sig) is None


def test_same_declared_event_family_is_not_a_cross_family_warning():
    sig = fingerprint(WORDS + ADDITIONAL)
    a = item("a", sig, family="exam")
    b = item("b", sig, family="exam")
    assert near_duplicate_pairs([a, b]) == ()


def test_different_cohorts_same_text_generates_review_only_warning():
    sig = fingerprint(WORDS + ADDITIONAL)
    alerts = near_duplicate_pairs(
        [
            item("first", sig, cohort="development", family="first"),
            item("second", sig, cohort="holdout", family="second"),
        ]
    )
    assert len(alerts) == 1
    assert alerts[0].crossed_cohorts


def test_signatures_with_different_text_coverage_cannot_claim_complete_scans():
    sig = fingerprint("", "Deadline for university admission is 4 May 2026 and the fee is ₹50")
    assert sig["pages_with_text"] == [2]
    assert "issuer_authenticated" in sig
    assert sig["issuer_authenticated"] is False
    assert sig["semantic_equivalence_verified"] is False


@pytest.mark.parametrize(
    "corruption",
    [
        lambda a: a.update(kind="anything"),
        lambda a: a.update(sha256="b" * 64),
        lambda a: a.update(page_count=3),
        lambda a: a.update(page_count=True),
        lambda a: a.update(pages_with_text=[2]),
        lambda a: a.update(pages_with_text=[1, 1]),
        lambda a: a.update(pages_with_text=[False]),
        lambda a: a.update(pages_with_text="1"),
        lambda a: a.update(distinct_shingles=-1),
        lambda a: a.update(distinct_shingles=MAX_SHINGLES + 1),
        lambda a: a.update(distinct_shingles=True),
        lambda a: a.update(indexed_words=-1),
        lambda a: a.update(indexed_words=True),
        lambda a: a.update(indexed_words=MAX_SHINGLES * 5 + 1),
        lambda a: a.update(text_characters=-5),
        lambda a: a.update(text_characters=1_000_001),
        lambda a: a.update(limited=0),
        lambda a: a.update(usable=1),
        lambda a: a.update(issuer_authenticated=True),
        lambda a: a.update(semantic_equivalence_verified=True),
        lambda a: a.update(coordinates=[]),
        lambda a: a.update(coordinates=["invalid"] * 64),
        lambda a: a.update(coordinates=["0" * 16] * 65),
        lambda a: a.update(coordinates=[0] * 64),
        lambda a: a.update(coordinates=["F" * 16] * 64),
        lambda a: a.update(unknown_field="unexpected"),
        lambda a: a.pop("usable"),
    ],
)
def test_rejects_noncanonical_or_self_certifying_signatures(corruption):
    signature = fingerprint(WORDS + ADDITIONAL)
    altered = copy.deepcopy(signature)
    corruption(altered)
    with pytest.raises((SignatureError, ValueError)):
        validate_signature(altered, sha256=HASH_A, page_count=1)


@pytest.mark.parametrize(
    "threshold",
    [
        0,
        1.1,
        -0.1,
        float("nan"),
        float("inf"),
        -float("inf"),
    ],
)
def test_duplicate_thresholds_are_finite_bounded_numbers(threshold):
    with pytest.raises(SignatureError):
        near_duplicate_pairs([], threshold=threshold)


@pytest.mark.parametrize("limit", [0, -1, True, 1001, "3", 1.5])
def test_duplicate_warning_count_is_strict(limit):
    with pytest.raises(SignatureError):
        near_duplicate_pairs([], limit=limit)


def test_duplicate_banding_has_eight_groups_or_more():
    sig = fingerprint(WORDS + ADDITIONAL)
    bands = _bands(sig)
    assert len(bands) == SIGNATURE_BANDS
    assert sum(len(x) for x in bands) == SIGNATURE_COORDINATES


def test_empty_signature_is_valid_but_does_not_pair():
    sig = fingerprint("")
    validate_signature(sig, sha256=HASH_A, page_count=1)
    assert (
        near_duplicate_pairs(
            [
                item("first", sig, family="one"),
                item("second", sig, family="two"),
            ]
        )
        == ()
    )


def test_source_signature_rejects_wrong_registered_sha():
    content = pdf_file(WORDS)
    with pytest.raises(SignatureError, match="fingerprint"):
        native_pdf_signature(content, sha256=HASH_A, expected_pages=1)


def test_source_signature_rejects_page_count_mismatch():
    content = pdf_file(WORDS, ADDITIONAL)
    sha = hashlib.sha256(content).hexdigest()
    with pytest.raises(SignatureError, match="page count"):
        native_pdf_signature(content, sha256=sha, expected_pages=1)


def test_source_signature_rejects_non_pdf_bytes_even_when_hash_matches():
    content = b"not a pdf"
    sha = hashlib.sha256(content).hexdigest()
    with pytest.raises(SignatureError, match="PDF"):
        native_pdf_signature(content, sha256=sha, expected_pages=1)


@pytest.mark.parametrize(
    "payload", [None, "hello", b"", b"not a pdf", b"X" * (10 * 1024 * 1024 + 1)]
)
def test_source_signature_rejects_invalid_bytes(payload):
    with pytest.raises(SignatureError):
        native_pdf_signature(payload, sha256=HASH_A, expected_pages=1)


def test_source_signature_skips_blank_page_and_keeps_sha():
    source = pdf_file("", WORDS)
    sha = hashlib.sha256(source).hexdigest()
    sig = native_pdf_signature(source, sha256=sha, expected_pages=2)
    assert sig["sha256"] == sha
    assert sig["pages_with_text"] == [2]


def test_actual_pages_are_required_when_not_limited():
    with pytest.raises(SignatureError, match="page count"):
        signature_from_pages([WORDS], sha256=HASH_A, expected_pages=2)


@pytest.mark.parametrize(
    "raw_pages",
    [
        [WORDS, 5],
        [WORDS, None],
        [WORDS, {}],
    ],
)
def test_page_text_requires_strings(raw_pages):
    with pytest.raises(SignatureError):
        signature_from_pages(raw_pages, sha256=HASH_A, expected_pages=len(raw_pages))


def test_long_page_is_marked_limited_and_nonusable():
    sig = fingerprint("A " * 50000)
    assert sig["limited"] is True
    assert sig["usable"] is False
    assert sig["indexed_words"] <= 60000
    validate_signature(sig, sha256=HASH_A, page_count=1)


def test_word_budget_limits_without_overflow():
    sig = fingerprint(("a " * 50000), ("b " * 50000))
    assert sig["limited"] is True
    assert sig["indexed_words"] <= 60000
    validate_signature(sig, sha256=HASH_A, page_count=2)


def test_signature_contains_no_source_quotations():
    private = "CONFIDENTIAL SAMPLE UNIVERSITY NOTICE"
    sig = fingerprint(private + " " + WORDS)
    assert private not in repr(sig)
    assert sig["kind"] == SIGNATURE_KIND


def test_find_near_duplicate_pairs_deterministic_order():
    sig = fingerprint(WORDS + ADDITIONAL)
    sources = [item(f"s-{n}", sig, family=str(n)) for n in range(5)]
    first = near_duplicate_pairs(sources)
    second = near_duplicate_pairs(sources)
    assert first == second
    assert len(first) == 10
    assert [(pair.first_source_id, pair.second_source_id) for pair in first] == [
        ("s-0", "s-1"),
        ("s-0", "s-2"),
        ("s-0", "s-3"),
        ("s-0", "s-4"),
        ("s-1", "s-2"),
        ("s-1", "s-3"),
        ("s-1", "s-4"),
        ("s-2", "s-3"),
        ("s-2", "s-4"),
        ("s-3", "s-4"),
    ]


def test_duplicate_warning_output_is_bounded():
    sig = fingerprint(WORDS + ADDITIONAL)
    sources = [item(str(index), sig, family=f"f{index}") for index in range(20)]
    assert len(near_duplicate_pairs(sources, limit=3)) == 3


def test_candidate_budget_fails_closed(monkeypatch):
    import noticebridge.corpus_similarity as similarity

    monkeypatch.setattr(similarity, "MAX_DUPLICATE_CANDIDATES", 4)
    sig = fingerprint(WORDS + ADDITIONAL)
    with pytest.raises(SignatureError, match="budget"):
        near_duplicate_pairs([item(str(i), sig, family=str(i)) for i in range(5)])


def test_missing_optional_signatures_are_ignored():
    sig = fingerprint(WORDS + ADDITIONAL)
    assert (
        near_duplicate_pairs([item("one", None, family="one"), item("two", sig, family="two")])
        == ()
    )


def test_signature_generation_is_repeatable():
    first = fingerprint(WORDS + ADDITIONAL)
    second = fingerprint(WORDS + ADDITIONAL)
    assert first == second
