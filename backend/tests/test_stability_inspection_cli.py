"""CLI tests for secure local private PDF quotation handoff and reconciliation."""

import json
from pathlib import Path

import pytest

from noticebridge import stability_inspection_cli as cli
from noticebridge.review_wire import private_write

ROOT = Path(__file__).resolve().parents[2] / "devtools" / "run-stability"


@pytest.fixture
def source_reports(tmp_path, monkeypatch):
    mapping = {}
    paths = []
    for i, name in enumerate(("first", "second", "third"), 1):
        input_path = tmp_path / f"run-{i}.json"
        input_path.write_bytes((ROOT / f"{name}.json").read_bytes())
        mapping[input_path] = json.loads(input_path.read_text())
        paths.append(input_path)

    def load(path, _label):
        if path not in mapping:
            raise cli.DriftCliError("Source unknown")
        return mapping[path]

    monkeypatch.setattr(cli, "_report_input", load)
    return tmp_path, paths


def complete(packet):
    result = json.loads(json.dumps(packet))
    result["completed"] = True
    for row in result["answers"]:
        row["quotation_check"] = "present"
        row["meaning_check"] = "same_requirement"
        row["source_visually_inspected"] = True
    return result


def test_refuses_source_quote_export_without_explicit_consent(source_reports):
    directory, paths = source_reports
    with pytest.raises(cli.InspectionCliError, match="Explicit permission"):
        cli.create_packets(paths, directory)
    assert not list(directory.glob("inspection-*.json"))


def test_prepare_exports_complete_three_file_bundle(source_reports):
    directory, paths = source_reports
    result = cli.create_packets(paths, directory, prefix="review", permit_private_quotes=True)
    assert result["packet_count"] == 2
    assert result["case_count"] >= 1
    assert not result["official_authority_verified"]
    assert not result["release_approved"]
    paths = [
        directory / f"review-{name}.json" for name in ("coordinator", "reviewer-a", "reviewer-b")
    ]
    assert all(path.exists() for path in paths)
    assert json.loads(paths[0].read_text())["release_approved"] is False
    assert json.loads(paths[1].read_text())["completed"] is False
    assert json.loads(paths[2].read_text())["completed"] is False


def test_cli_repeated_export_never_overwrites_files(source_reports):
    directory, paths = source_reports
    cli.create_packets(paths, directory, permit_private_quotes=True)
    original = (directory / "inspection-coordinator.json").read_bytes()
    with pytest.raises(cli.InspectionCliError, match="already exists"):
        cli.create_packets(paths, directory, permit_private_quotes=True)
    assert (directory / "inspection-coordinator.json").read_bytes() == original


def test_symlink_destination_is_rejected(source_reports):
    directory, paths = source_reports
    private = directory / "do-not-overwrite.json"
    private.write_text("confidential")
    target = directory / "inspection-coordinator.json"
    target.symlink_to(private)
    with pytest.raises(cli.InspectionCliError):
        cli.create_packets(paths, directory, permit_private_quotes=True)
    assert private.read_text() == "confidential"


def test_non_directory_source_rejected_before_report_loading(source_reports, monkeypatch):
    directory, paths = source_reports

    def blocked(*_args):
        pytest.fail("Output location must be validated before reading PDFs")

    monkeypatch.setattr(cli, "_report_input", blocked)
    with pytest.raises(cli.InspectionCliError):
        cli.create_packets(paths, directory / "not-created", permit_private_quotes=True)


def test_symlink_directory_rejected(source_reports):
    directory, paths = source_reports
    link = directory / "external"
    link.symlink_to(directory, target_is_directory=True)
    with pytest.raises(cli.InspectionCliError):
        cli.create_packets(paths, link, permit_private_quotes=True)


@pytest.mark.parametrize(
    "prefix", ["", "../escape", "UPPER", "_bad", ".hidden", "a" * 41, "hello world", "a/b", "a\\b"]
)
def test_reject_unsafe_output_prefix(source_reports, prefix):
    directory, paths = source_reports
    with pytest.raises(cli.InspectionCliError):
        cli.create_packets(paths, directory, prefix=prefix, permit_private_quotes=True)


@pytest.mark.parametrize("count", [0, 1, 17, 30])
def test_requires_bounded_run_series(source_reports, count):
    directory, paths = source_reports
    with pytest.raises(cli.InspectionCliError):
        cli.create_packets((paths * 12)[:count], directory, permit_private_quotes=True)


def test_rejected_source_run_does_not_publish_partial_packet(source_reports, monkeypatch):
    directory, paths = source_reports
    loaded = cli._report_input

    def missing(path, label):
        if path == paths[-1]:
            raise cli.DriftCliError("private source passage")
        return loaded(path, label)

    monkeypatch.setattr(cli, "_report_input", missing)
    with pytest.raises(cli.InspectionCliError, match="report 3"):
        cli.create_packets(paths, directory, permit_private_quotes=True)
    assert not list(directory.glob("inspection-*.json"))


def test_output_console_omits_private_quotes(source_reports, capsys):
    directory, paths = source_reports
    args = [part for path in paths for part in ("--report", str(path))]
    assert (
        cli.main(["prepare", *args, "--output-dir", str(directory), "--confirm-private-quotes"])
        == 0
    )
    text = capsys.readouterr().out
    assert "source_quotations_in_reviewer_files" in text
    assert "original.pdf" not in text
    assert "Deadline 13 January" not in text
    assert "confirmed_change" not in text
    assert "review_priority" not in text


def test_prepare_cli_exits_before_side_effect_without_quote_permission(source_reports):
    directory, paths = source_reports
    args = [part for path in paths for part in ("--report", str(path))]
    assert cli.main(["prepare", *args, "--output-dir", str(directory)]) == 1
    assert not list(directory.glob("inspection-*.json"))


def test_reconcile_only_completed_independent_forms(source_reports):
    directory, paths = source_reports
    cli.create_packets(paths, directory, permit_private_quotes=True)
    packet_a = directory / "inspection-reviewer-a.json"
    packet_b = directory / "inspection-reviewer-b.json"
    done_a = directory / "reviewed-a.json"
    done_b = directory / "reviewed-b.json"
    private_write(done_a, complete(json.loads(packet_a.read_text())))
    private_write(done_b, complete(json.loads(packet_b.read_text())))
    result = cli.reconcile_files(
        directory / "inspection-coordinator.json",
        packet_a,
        done_a,
        packet_b,
        done_b,
        directory / "resolved.json",
    )
    assert result["agreement"] == result["case_count"]
    assert result["uncertain"] == 0
    assert result["disagreement"] == 0
    assert not result["official_authority_verified"]
    assert not result["release_approved"]


def test_reconcile_rejects_uncompleted_form(source_reports):
    directory, paths = source_reports
    cli.create_packets(paths, directory, permit_private_quotes=True)
    a = directory / "inspection-reviewer-a.json"
    b = directory / "inspection-reviewer-b.json"
    done_a = directory / "reviewed-a.json"
    private_write(done_a, complete(json.loads(a.read_text())))
    with pytest.raises(cli.InspectionCliError):
        cli.reconcile_files(
            directory / "inspection-coordinator.json",
            a,
            done_a,
            b,
            b,
            directory / "reconciled.json",
        )
    assert not (directory / "reconciled.json").exists()


def test_reconcile_rejects_changed_source_packet(source_reports):
    directory, paths = source_reports
    cli.create_packets(paths, directory, permit_private_quotes=True)
    coordinator = directory / "inspection-coordinator.json"
    a = directory / "inspection-reviewer-a.json"
    b = directory / "inspection-reviewer-b.json"
    tampered = json.loads(a.read_text())
    tampered["cases"][0]["source_references"][0]["quote"] = "spoofed PDF text"
    forged = directory / "forged-a.json"
    private_write(forged, tampered)
    done_a = directory / "reviewed-a.json"
    done_b = directory / "reviewed-b.json"
    private_write(done_a, complete(tampered))
    private_write(done_b, complete(json.loads(b.read_text())))
    with pytest.raises(cli.InspectionCliError):
        cli.reconcile_files(coordinator, forged, done_a, b, done_b, directory / "results.json")
    assert not (directory / "results.json").exists()


def test_reconcile_no_clobber(source_reports):
    directory, paths = source_reports
    cli.create_packets(paths, directory, permit_private_quotes=True)
    target = directory / "results.json"
    target.write_text("DO NOT OVERWRITE")
    with pytest.raises(cli.InspectionCliError):
        cli.reconcile_files(
            directory / "inspection-coordinator.json",
            directory / "inspection-reviewer-a.json",
            directory / "inspection-reviewer-a.json",
            directory / "inspection-reviewer-b.json",
            directory / "inspection-reviewer-b.json",
            target,
        )
    assert target.read_text() == "DO NOT OVERWRITE"


def test_cli_reconcile_summary_does_not_reveal_private_quotes(source_reports, capsys):
    directory, paths = source_reports
    cli.create_packets(paths, directory, permit_private_quotes=True)
    a = directory / "inspection-reviewer-a.json"
    b = directory / "inspection-reviewer-b.json"
    ra = directory / "answered-a.json"
    rb = directory / "answered-b.json"
    private_write(ra, complete(json.loads(a.read_text())))
    private_write(rb, complete(json.loads(b.read_text())))
    result = cli.main(
        [
            "reconcile",
            "--coordinator",
            str(directory / "inspection-coordinator.json"),
            "--packet-a",
            str(a),
            "--review-a",
            str(ra),
            "--packet-b",
            str(b),
            "--review-b",
            str(rb),
            "--output",
            str(directory / "result.json"),
        ]
    )
    assert result == 0
    data = json.loads(capsys.readouterr().out)
    assert data["agreement"] == data["case_count"]
    assert data["official_authority_verified"] is False
    assert data["release_approved"] is False
    assert "source_references" not in data


def test_reconcile_wrong_authority_claim_must_fail(source_reports):
    directory, paths = source_reports
    cli.create_packets(paths, directory, permit_private_quotes=True)
    coordinator = directory / "inspection-coordinator.json"
    altered = json.loads(coordinator.read_text())
    altered["release_approved"] = True
    path = directory / "forged-coordinator.json"
    private_write(path, altered)
    a = directory / "inspection-reviewer-a.json"
    b = directory / "inspection-reviewer-b.json"
    ra = directory / "answer-a.json"
    rb = directory / "answer-b.json"
    private_write(ra, complete(json.loads(a.read_text())))
    private_write(rb, complete(json.loads(b.read_text())))
    with pytest.raises(cli.InspectionCliError):
        cli.reconcile_files(path, a, ra, b, rb, directory / "results.json")
