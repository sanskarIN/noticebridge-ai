"""Offline multi-revision CLI: strict ordering, no-clobber, privacy and human scope maps."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import types

import pytest
from test_revision_chain import mapping, series, stage

from noticebridge import revision_chain_cli as cli
from noticebridge.revision_chain import prepare_chain


@pytest.fixture
def sample(tmp_path, monkeypatch):
    reports = series()
    first = tmp_path / "stage-0.json"
    second = tmp_path / "stage-1.json"
    first.write_text('{"private":"Source statement A"}', encoding="utf-8")
    second.write_text('{"private":"Source statement B"}', encoding="utf-8")
    verifier = types.ModuleType("noticebridge.verify_report")
    records = {str(first): reports[0], str(second): reports[1]}
    verifier._load_report = lambda path: records[str(path)]
    monkeypatch.setitem(sys.modules, "noticebridge.verify_report", verifier)
    return [first, second], reports, records


def test_index_contains_only_fingerprints_and_metadata(sample, tmp_path):
    paths, reports, _ = sample
    result = cli.index_files(paths, tmp_path / "index.json")
    assert result["operation"] == "index"
    assert result["stage_count"] == 2
    assert not result["authority_verified"]
    assert not result["release_approved"]
    saved = json.loads((tmp_path / "index.json").read_text())
    assert saved["chain_sha256"] == prepare_chain(reports)["chain_sha256"]
    assert saved["stage_count"] == 2
    assert "Source statement" not in json.dumps(saved)


def test_workflow_exports_template_and_human_mapped_audit(sample, tmp_path):
    paths, reports, _ = sample
    index_file = tmp_path / "index.json"
    map_file = tmp_path / "mapping.json"
    audit_file = tmp_path / "audit.json"
    cli.index_files(paths, index_file)
    result = cli.blank_map_file(index_file, map_file)
    assert result["manual_mapping_required"]
    blank = json.loads(map_file.read_text())
    assert blank["scopes"] == []
    human = mapping(reports)
    manually_edited = tmp_path / "manual.json"
    manually_edited.write_text(json.dumps(human), encoding="utf-8")
    summary = cli.audit_files(paths, manually_edited, audit_file)
    assert summary["mapped_scopes"] == 1
    assert summary["mapped_source_fields"] == 2
    assert summary["patterns"]["printed_value_reversion_candidate"] == 1
    assert summary["requires_human_review"]
    audit = json.loads(audit_file.read_text())
    assert audit["scopes"][0]["human_source_review_required"]
    assert not audit["latest_pdf_is_current"]


def test_check_recomputes_the_exact_chain_index(sample, tmp_path):
    paths, _, _ = sample
    index = tmp_path / "index.json"
    cli.index_files(paths, index)
    assert cli.check_files(paths, index)["operation"] == "check"


def test_check_rejects_a_changed_boolean_even_when_digest_is_unchanged(sample, tmp_path):
    paths, _, _ = sample
    first = tmp_path / "index.json"
    cli.index_files(paths, first)
    tampered = json.loads(first.read_text())
    tampered["authority_verified"] = True
    fake = tmp_path / "fake.json"
    fake.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(cli.ChainCliError, match="does not match"):
        cli.check_files(paths, fake)


def test_check_rejects_changed_finding_count_without_pdf_hash_change(sample, tmp_path):
    paths, reports, _ = sample
    saved = tmp_path / "index.json"
    cli.index_files(paths, saved)
    second = copy.deepcopy(reports[0].findings[0])
    second.id = "f2"
    reports[0].findings.append(second)
    with pytest.raises(cli.ChainCliError, match="does not match"):
        cli.check_files(paths, saved)


def test_digest_cannot_be_confused_with_a_plain_report_file_hash(sample, tmp_path):
    paths, reports, _ = sample
    summary = cli.index_files(paths, tmp_path / "index.json")
    assert summary["chain_sha256"] != hashlib.sha256(paths[0].read_bytes()).hexdigest()
    assert summary["chain_sha256"] == prepare_chain(reports)["chain_sha256"]


def test_one_comparison_can_produce_an_index_but_zero_mapped_scopes(sample, tmp_path):
    paths, _, _ = sample
    result = cli.index_files(paths[:1], tmp_path / "one.json")
    assert result["stage_count"] == 1
    summary = cli.blank_map_file(tmp_path / "one.json", tmp_path / "map.json")
    assert summary["mapped_scopes"] == 0


def test_reversed_stage_order_cannot_be_indexed(sample, tmp_path):
    paths, _, _ = sample
    with pytest.raises(cli.ChainCliError, match="valid byte-linked chain"):
        cli.index_files(paths[::-1], tmp_path / "never.json")
    assert not (tmp_path / "never.json").exists()


def test_stage_with_wrong_intermediate_source_is_not_indexed(sample, tmp_path):
    paths, reports, _ = sample
    reports[1].documents[0].sha256 = hashlib.sha256(b"other source").hexdigest()
    with pytest.raises(cli.ChainCliError, match="valid byte-linked chain"):
        cli.index_files(paths, tmp_path / "never.json")


def test_conflicting_page_count_cannot_be_indexed(sample, tmp_path):
    paths, reports, _ = sample
    reports[1].documents[0].page_count += 1
    with pytest.raises(cli.ChainCliError, match="valid byte-linked chain"):
        cli.index_files(paths, tmp_path / "never.json")


def test_default_audit_requires_no_authority_in_private_map(sample, tmp_path):
    paths, reports, _ = sample
    mapping_value = mapping(reports)
    mapping_value["issuer_authority_verified"] = True
    map_path = tmp_path / "mapping.json"
    map_path.write_text(json.dumps(mapping_value))
    with pytest.raises(cli.ChainCliError, match="does not match source reports"):
        cli.audit_files(paths, map_path, tmp_path / "never.json")


def test_empty_mapping_is_valid_but_emits_no_inferred_scopes(sample, tmp_path):
    paths, _, _ = sample
    index = tmp_path / "index.json"
    blank = tmp_path / "blank.json"
    cli.index_files(paths, index)
    cli.blank_map_file(index, blank)
    summary = cli.audit_files(paths, blank, tmp_path / "audit.json")
    assert summary["mapped_scopes"] == 0
    assert summary["unmapped_source_fields"] == 2


def test_mismatched_scope_map_from_another_chain_is_rejected(sample, tmp_path):
    paths, reports, _ = sample
    different = [stage(10, "2026-12-20", "2026-12-25"), stage(11, "2026-12-25", "2026-12-30")]
    fake = mapping(different)
    destination = tmp_path / "map.json"
    destination.write_text(json.dumps(fake))
    with pytest.raises(cli.ChainCliError, match="does not match source reports"):
        cli.audit_files(paths, destination, tmp_path / "never.json")


def test_audit_source_quote_and_mapping_note_never_leave_private_report(sample, tmp_path, capsys):
    paths, reports, _ = sample
    private = "Sensitive employment and eligibility statement"
    reports[0].findings[0].original.text = private
    value = mapping(reports)
    value["scopes"][0]["note"] = private
    path = tmp_path / "map.json"
    path.write_text(json.dumps(value))
    exit_code = cli.main(
        ["audit", *map(str, paths), "--map", str(path), "--output", str(tmp_path / "audit.json")]
    )
    assert exit_code == 0
    output = capsys.readouterr()
    assert private not in output.out + output.err
    assert private not in (tmp_path / "audit.json").read_text()


def test_cli_json_summary_is_quote_free_and_machine_parseable(sample, tmp_path, capsys):
    paths, _, _ = sample
    assert (
        cli.main(
            ["--summary-json", "index", *map(str, paths), "--output", str(tmp_path / "index.json")]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["operation"] == "index"
    assert result["stage_count"] == 2
    assert set(result.keys()) == {
        "operation",
        "chain_sha256",
        "stage_count",
        "authority_verified",
        "release_approved",
    }


def test_cli_human_output_does_not_claim_official_current_rules(sample, tmp_path, capsys):
    paths, _, _ = sample
    assert cli.main(["index", *map(str, paths), "--output", str(tmp_path / "index.json")]) == 0
    output = capsys.readouterr().out
    assert "no issuer" in output and "no" in output.lower()
    assert "official deadline" not in output


def test_second_write_never_overwrites_existing_data(sample, tmp_path):
    paths, _, _ = sample
    destination = tmp_path / "index.json"
    cli.index_files(paths, destination)
    original = destination.read_bytes()
    with pytest.raises(cli.ChainCliError):
        cli.index_files(paths, destination)
    assert destination.read_bytes() == original


def test_symlink_output_cannot_be_overwritten(sample, tmp_path):
    paths, _, _ = sample
    target = tmp_path / "precious.json"
    target.write_bytes(b"Do not modify")
    link = tmp_path / "link.json"
    try:
        link.symlink_to(target)
    except (NotImplementedError, OSError):
        pytest.skip("This filesystem does not support symlinks")
    with pytest.raises(cli.ChainCliError):
        cli.index_files(paths, link)
    assert target.read_bytes() == b"Do not modify"


def test_duplicate_source_report_path_rejected_before_parsing(sample, tmp_path):
    paths, _, _ = sample
    with pytest.raises(cli.ChainCliError, match="repeat"):
        cli.index_files([paths[0], paths[0]], tmp_path / "index.json")


@pytest.mark.parametrize("bad", [[], ["x"] * 81])
def test_invalid_stage_count_fails_before_loading_reports(sample, tmp_path, bad):
    with pytest.raises(cli.ChainCliError, match="1–80"):
        cli.index_files([tmp_path / name for name in bad], tmp_path / "never.json")


@pytest.mark.parametrize(
    "malformed",
    [
        b"",
        b"[]",
        b"null",
        b'{"kind":true}',
        b'{"kind":1e999}',
        b'{"kind":"x","kind":"y"}',
        b"{",
        b"[" * 40 + b"]" * 40,
    ],
)
def test_imported_scope_map_must_be_strict_json(sample, tmp_path, malformed):
    paths, _, _ = sample
    mapping_path = tmp_path / "invalid.json"
    mapping_path.write_bytes(malformed)
    with pytest.raises(cli.ChainCliError):
        cli.audit_files(paths, mapping_path, tmp_path / "never.json")
    assert not (tmp_path / "never.json").exists()


def test_wrong_report_order_fails_check_even_if_saved_index_exists(sample, tmp_path):
    paths, _, _ = sample
    index = tmp_path / "index.json"
    cli.index_files(paths, index)
    with pytest.raises(cli.ChainCliError):
        cli.check_files(paths[::-1], index)


def test_untrusted_review_note_does_not_appear_in_terminal_errors(sample, tmp_path, capsys):
    paths, reports, _ = sample
    note = "Private applicant ID ABC-000"
    invalid = mapping(reports)
    invalid["scopes"][0]["note"] = note
    invalid["scopes"][0]["manually_mapped"] = False
    path = tmp_path / "map.json"
    path.write_text(json.dumps(invalid))
    assert (
        cli.main(
            [
                "audit",
                *map(str, paths),
                "--map",
                str(path),
                "--output",
                str(tmp_path / "never.json"),
            ]
        )
        == 1
    )
    assert note not in capsys.readouterr().err
