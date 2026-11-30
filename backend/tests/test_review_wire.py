"""Fail-closed JSON parsing and private atomic no-overwrite export."""

import json
import os

import pytest

from noticebridge.review_wire import (
    MAX_JSON_BYTES,
    ReviewWireError,
    _check_depth,
    canonical_bytes,
    canonical_digest,
    clean_note,
    digest,
    manifest_header,
    private_read,
    private_write,
    private_write_bundle,
    reviewer_id_field,
    shape,
    source_filename,
    strict_json,
    text_field,
)


def test_canonical_encoding_is_stable_across_dictionary_order():
    assert canonical_bytes({"b": 2, "a": {"y": [1, 2], "x": False}}) == canonical_bytes(
        {"a": {"x": False, "y": [1, 2]}, "b": 2}
    )
    assert canonical_digest({"b": 2, "a": 1}) == canonical_digest({"a": 1, "b": 2})
    assert digest(b"hello") == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"


def test_strict_json_accepts_unicode_source_material_and_nested_values():
    raw = b'{"a": [1, 2], "b": {"text": "\xe0\xa4\xa8\xe0\xa5\x8b\xe0\xa4\x9f\xe0\xa4\xbf\xe0\xa4\xb8"}}'
    assert strict_json(raw)["b"]["text"] == "नोटिस"


def test_strict_json_preserves_int_float_and_boolean_types():
    result = strict_json(b'{"int":1,"float":1.5,"bool":true,"null":null}')
    assert type(result["int"]) is int
    assert type(result["float"]) is float
    assert type(result["bool"]) is bool
    assert result["null"] is None


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"null null",
        b"[1,",
        b"{bad}",
        b"not json",
        b'{"a":1,"a":2}',
        b'{"outer":{"nested":1,"nested":2}}',
        b'{"value":NaN}',
        b'{"value":Infinity}',
        b'{"value":-Infinity}',
        b'{"value":1e400}',
        b"\xff\xfe",
        b'{"bad": [1, 2}',
        b'"not closed',
        b"[[[",
        b"[{]]}",
    ],
)
def test_strict_json_rejects_invalid_or_ambiguous_payloads(raw):
    with pytest.raises(ReviewWireError):
        strict_json(raw)


@pytest.mark.parametrize(
    "raw",
    [
        b'"a[]{}\\"b"',
        b'"\\\\[]"',
        b'{"key":"{value}"}',
    ],
)
def test_depth_scanner_does_not_confuse_json_string_delimiters(raw):
    _check_depth(raw)
    assert strict_json(raw) is not None


def test_depth_limit_precedes_json_allocation():
    with pytest.raises(ReviewWireError, match="nesting"):
        strict_json(b"[" * 33 + b"0" + b"]" * 33)
    assert strict_json(b"[" * 30 + b"0" + b"]" * 30)


def test_json_rejects_large_source_strings_before_downstream_processing():
    raw = json.dumps({"text": "X" * 8193}).encode()
    with pytest.raises(ReviewWireError, match="string"):
        strict_json(raw)


def test_json_rejects_more_than_maximum_input_bytes():
    with pytest.raises(ReviewWireError, match="size"):
        strict_json(b" " * (MAX_JSON_BYTES + 1))


def test_json_rejects_tiny_element_denial_of_service():
    with pytest.raises(ReviewWireError):
        strict_json(b"[" + b"0," * 16000 + b"0]")


def test_strict_shape_uses_exact_keys_not_defaults_or_extensions():
    assert shape({"a": 1, "b": 2}, ("a", "b"), label="test")
    for candidate in ({"a": 1}, {"a": 1, "b": 2, "debug": True}, []):
        with pytest.raises(ReviewWireError):
            shape(candidate, ("a", "b"), label="test")


@pytest.mark.parametrize("value", ["", " ", None, 0, True, "x" * 501])
def test_text_field_rejects_invalid_values(value):
    with pytest.raises(ReviewWireError):
        text_field(value, label="test")


@pytest.mark.parametrize("value", ["hello\x00", "hidden\u202e", "control\x07", "z" * 1001])
def test_note_rejects_spoofing_controls_and_oversized_strings(value):
    with pytest.raises(ReviewWireError):
        clean_note(value)


def test_multiline_human_review_note_is_accepted_without_rewriting_words():
    assert clean_note("  PDF checked.\nHeader differs.  ") == "PDF checked.\nHeader differs."


@pytest.mark.parametrize(
    "name", ["../old.pdf", "C:\\secret.pdf", ".private.pdf", "notice.txt", "a\u202e.pdf", ""]
)
def test_source_filenames_are_display_only_and_safe(name):
    with pytest.raises(ReviewWireError):
        source_filename(name)


@pytest.mark.parametrize("value", ["a", "x y", "../user", "<script>", "a\u202e", 123])
def test_reviewer_ids_reject_unsafe_or_invalid_values(value):
    with pytest.raises(ReviewWireError):
        reviewer_id_field(value)


def test_private_file_round_trip_and_non_overwrite(tmp_path):
    path = tmp_path / "review.json"
    original = {"pages": [1, 2], "text": "Notice: the fee is INR 200", "safe": False}
    content_hash = private_write(path, original)
    assert private_read(path) == original
    assert content_hash == digest(path.read_bytes())
    with pytest.raises(ReviewWireError, match="already exists"):
        private_write(path, {"malicious": True})
    assert private_read(path) == original
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0


def test_private_writer_does_not_follow_existing_symlink(tmp_path):
    protected = tmp_path / "protected.json"
    protected.write_text("DO NOT CHANGE")
    link = tmp_path / "alias.json"
    try:
        link.symlink_to(protected)
    except OSError:
        pytest.skip("Symlink creation is unavailable")
    with pytest.raises(ReviewWireError):
        private_write(link, {"bad": True})
    assert protected.read_text() == "DO NOT CHANGE"


def test_private_writer_rejects_non_json_output_and_missing_directory(tmp_path):
    for path in (tmp_path / "report.txt", tmp_path / "missing" / "report.json"):
        with pytest.raises(ReviewWireError):
            private_write(path, {"safe": True})
        assert not path.exists()


def test_private_bundle_writes_packet_and_coordinator_together(tmp_path):
    first, second = tmp_path / "packet.json", tmp_path / "key.json"
    values = [{"data": ["a", "b"]}, {"reference": "abc"}]
    hashes = private_write_bundle(zip((first, second), values))
    assert [digest(path.read_bytes()) for path in (first, second)] == hashes
    assert private_read(first) == values[0]
    assert private_read(second) == values[1]


def test_private_bundle_detects_duplicate_destinations_before_writing(tmp_path):
    target = tmp_path / "packet.json"
    with pytest.raises(ReviewWireError, match="differ"):
        private_write_bundle([(target, {"a": 1}), (target, {"b": 2})])
    assert not target.exists()


def test_private_bundle_fails_if_any_destination_preexists(tmp_path):
    first, second = tmp_path / "packet.json", tmp_path / "key.json"
    second.write_text("EXISTING")
    with pytest.raises(ReviewWireError, match="already exists"):
        private_write_bundle([(first, {"a": 1}), (second, {"b": 2})])
    assert not first.exists()
    assert second.read_text() == "EXISTING"


def test_private_bundle_cleans_up_staging_when_second_serialization_fails(tmp_path):
    first, second = tmp_path / "packet.json", tmp_path / "key.json"
    with pytest.raises(TypeError):
        private_write_bundle([(first, {"a": 1}), (second, {"bad": object()})])
    assert not first.exists()
    assert not second.exists()
    assert not list(tmp_path.glob(".noticebridge-review-*.tmp"))


def test_private_bundle_does_not_clobber_second_item_in_publication_race(tmp_path, monkeypatch):
    import noticebridge.review_wire as wire

    first, second = tmp_path / "packet.json", tmp_path / "key.json"
    actual_link = wire.os.link

    def racing_link(source, destination):
        if destination == second:
            second.write_text("COMPETITOR")
        return actual_link(source, destination)

    monkeypatch.setattr(wire.os, "link", racing_link)
    with pytest.raises(ReviewWireError):
        wire.private_write_bundle([(first, {"a": 1}), (second, {"b": 2})])
    assert not first.exists()
    assert second.read_text() == "COMPETITOR"


def test_manifest_header_sets_unverified_authority_by_default():
    header = manifest_header("noticebridge-review", ("a" * 64, "b" * 64))
    assert header["source_fingerprints"] == {"original": "a" * 64, "revised": "b" * 64}
    assert header["authority_verified"] is False
    assert header["schema_version"] == 1
