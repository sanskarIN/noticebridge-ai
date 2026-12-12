"""Private offline third-review CLI tests; all PDF text remains outside stdout."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from noticebridge import stability_inspection_adjudication_cli as cli
from noticebridge.review_wire import private_write
from noticebridge.stability_inspection import make_inspection_packets

ROOT = Path(__file__).resolve().parents[2] / "devtools" / "run-stability"


def copy_json(value):
    return json.loads(json.dumps(value))


def completed(packet, *, quote="present", meaning="same_requirement"):
    result = copy_json(packet)
    result["completed"] = True
    for answer in result["answers"]:
        answer["quotation_check"] = quote
        answer["meaning_check"] = meaning
        answer["source_visually_inspected"] = True
    return result


@pytest.fixture
def input_files(tmp_path):
    reports = [
        json.loads((ROOT / f"{name}.json").read_text()) for name in ("first", "second", "third")
    ]
    packets = make_inspection_packets(reports, private_key=b"c" * 32, max_cases=20)
    contents = (
        packets["coordinator"],
        packets["reviewer_a"],
        completed(packets["reviewer_a"]),
        packets["reviewer_b"],
        completed(packets["reviewer_b"], quote="absent"),
    )
    paths = tuple(tmp_path / f"source-{i}.json" for i in range(len(contents)))
    for path, value in zip(paths, contents, strict=True):
        private_write(path, value)
    return tmp_path, paths, contents


def prepare(input_files, prefix="third"):
    directory, paths, _values = input_files
    result = cli.prepare_files(*paths, directory, prefix=prefix, permission_to_export=True)
    assert result["blinded_reviewer_packet_created"] is True
    out = [directory / f"{prefix}-{suffix}.json" for suffix in ("index", "reviewer", "first-round")]
    return result, out


def resolve(input_files, quote="present", meaning="same_requirement"):
    directory, _paths, _values = input_files
    _result, (index, packet, first) = prepare(input_files)
    completed_path = directory / "completed-third.json"
    private_write(
        completed_path, completed(json.loads(packet.read_text()), quote=quote, meaning=meaning)
    )
    target = directory / "result-third.json"
    result = cli.resolve_files(index, first, packet, completed_path, target)
    return result, target


def test_no_private_export_without_permission(input_files):
    directory, paths, _contents = input_files
    with pytest.raises(cli.AdjudicationCliError, match="Explicit permission"):
        cli.prepare_files(*paths, directory)
    assert not list(directory.glob("adjudication-*.json"))


def test_prepare_creates_three_private_linked_files(input_files):
    result, paths = prepare(input_files)
    assert all(path.exists() for path in paths)
    assert result["unresolved_case_count"] >= 1
    assert result["human_adjudication_completed"] is False
    assert not result["official_authority_verified"]
    assert not result["release_approved"]
    index = json.loads(paths[0].read_text())
    blinded = json.loads(paths[1].read_text())
    first = json.loads(paths[2].read_text())
    assert index["case_count"] == blinded["case_count"]
    assert index["first_round_sha256"].startswith(
        ("0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "a", "b", "c", "d", "e", "f")
    )
    assert first["counts"]["reviewer_disagreement"] > 0
    assert blinded["reviewer_slot"] == "adjudicator"
    assert blinded["completed"] is False


def test_prepared_reviewer_packet_contains_no_prior_outcome_labels(input_files):
    _result, paths = prepare(input_files)
    raw = paths[1].read_text()
    for forbidden in (
        "reviewer_disagreement",
        "agreed_uncertainty",
        "confirmed_change",
        "risk_flags",
        "source_cases",
        "first_round_outcome",
        "release_approved",
    ):
        assert forbidden not in raw
    assert "source_references" in raw


def test_prepare_does_not_overwrite_existing_target(input_files):
    directory, paths, _ = input_files
    first = directory / "third-index.json"
    first.write_text("existing private work")
    with pytest.raises(cli.AdjudicationCliError, match="already exists"):
        cli.prepare_files(*paths, directory, prefix="third", permission_to_export=True)
    assert first.read_text() == "existing private work"
    assert not (directory / "third-reviewer.json").exists()


def test_repeated_preparation_cannot_overwrite_review(input_files):
    directory, paths, _ = input_files
    prepare(input_files)
    before = (directory / "third-reviewer.json").read_bytes()
    with pytest.raises(cli.AdjudicationCliError, match="already exists"):
        cli.prepare_files(*paths, directory, prefix="third", permission_to_export=True)
    assert (directory / "third-reviewer.json").read_bytes() == before


@pytest.mark.parametrize(
    "prefix",
    ["", "A", "../outside", "t" * 45, "foo bar", "-leading", "ab/xy", "ab\\xy", "ü", "t\nname"],
)
def test_invalid_prefix_rejected_before_private_read(input_files, prefix, monkeypatch):
    directory, paths, _ = input_files
    monkeypatch.setattr(cli, "_load", lambda *_: pytest.fail("Must validate prefix first"))
    with pytest.raises(cli.AdjudicationCliError):
        cli.prepare_files(*paths, directory, prefix=prefix, permission_to_export=True)


def test_symlinked_output_directory_is_refused(input_files):
    directory, paths, _ = input_files
    alias = directory / "alias"
    alias.symlink_to(directory, target_is_directory=True)
    with pytest.raises(cli.AdjudicationCliError, match="real existing"):
        cli.prepare_files(*paths, alias, permission_to_export=True)


def test_symlinked_output_target_is_refused(input_files):
    directory, paths, _ = input_files
    protected = directory / "protected.json"
    protected.write_text("original")
    (directory / "third-index.json").symlink_to(protected)
    with pytest.raises(cli.AdjudicationCliError):
        cli.prepare_files(*paths, directory, prefix="third", permission_to_export=True)
    assert protected.read_text() == "original"


def test_invalid_first_round_reviewer_input_rejected(input_files):
    directory, paths, values = input_files
    broken = copy_json(values[3])
    broken["source_fingerprints"]["original"] = "e" * 64
    private_write(directory / "broken.json", broken)
    with pytest.raises(cli.AdjudicationCliError):
        cli.prepare_files(
            *paths[:3], directory / "broken.json", paths[4], directory, permission_to_export=True
        )


def test_incomplete_review_does_not_create_third_round(input_files):
    directory, paths, values = input_files
    private_write(directory / "unfinished.json", values[3])
    with pytest.raises(cli.AdjudicationCliError):
        cli.prepare_files(
            *paths[:4], directory / "unfinished.json", directory, permission_to_export=True
        )
    assert not list(directory.glob("adjudication-*.json"))


def test_first_round_without_disagreement_does_not_create_third_round(input_files):
    directory, paths, values = input_files
    completed_b = completed(values[3])
    private_write(directory / "agreed.json", completed_b)
    with pytest.raises(cli.AdjudicationCliError):
        cli.prepare_files(
            *paths[:4], directory / "agreed.json", directory, permission_to_export=True
        )
    assert not list(directory.glob("adjudication-*.json"))


def test_resolve_present_sources_never_approves_release(input_files):
    result, target = resolve(input_files)
    assert result["source_match_count"] == result["case_count"]
    assert result["source_issue_count"] == 0
    assert result["unresolved_count"] == 0
    assert result["human_review_required"] is False
    assert result["official_authority_verified"] is False
    assert result["release_approved"] is False
    output = json.loads(target.read_text())
    assert output["official_authority_verified"] is False


def test_resolve_source_defects_require_correction(input_files):
    result, target = resolve(input_files, quote="absent")
    assert result["source_issue_count"] == result["case_count"]
    assert result["human_review_required"] is True
    assert all(row["needs_source_correction"] for row in json.loads(target.read_text())["outcomes"])


def test_resolve_uncertainty_retains_human_review(input_files):
    result, target = resolve(input_files, quote="uncertain")
    assert result["unresolved_count"] == result["case_count"]
    assert result["human_review_required"]
    assert all(
        row["needs_further_human_review"] for row in json.loads(target.read_text())["outcomes"]
    )


def test_resolve_cannot_overwrite_existing_file(input_files):
    _prepared, _ = prepare(input_files)
    # Use a separate complete source fixture to check the output preflight.
    base, _paths, _contents = input_files
    target = base / "already.json"
    target.write_text("do-not-overwrite")
    with pytest.raises(cli.AdjudicationCliError, match="already exists"):
        cli.resolve_files(
            base / "third-index.json",
            base / "third-first-round.json",
            base / "third-reviewer.json",
            base / "third-reviewer.json",
            target,
        )
    assert target.read_text() == "do-not-overwrite"


def test_incomplete_third_review_fails_without_writing_result(input_files):
    _prepared, paths = prepare(input_files)
    directory = paths[0].parent
    output = directory / "no-result.json"
    with pytest.raises(cli.AdjudicationCliError):
        cli.resolve_files(paths[0], paths[2], paths[1], paths[1], output)
    assert not output.exists()


def test_modified_first_round_fingerprint_fails(input_files):
    _prepared, paths = prepare(input_files)
    directory = paths[0].parent
    first = json.loads(paths[2].read_text())
    first["counts"]["reviewer_disagreement"] = 0
    private_write(directory / "changed-round.json", first)
    completed_path = directory / "complete.json"
    private_write(completed_path, completed(json.loads(paths[1].read_text())))
    with pytest.raises(cli.AdjudicationCliError):
        cli.resolve_files(
            paths[0],
            directory / "changed-round.json",
            paths[1],
            completed_path,
            directory / "result.json",
        )


def test_changed_packet_quote_rejected(input_files):
    _prepared, paths = prepare(input_files)
    directory = paths[0].parent
    packet = json.loads(paths[1].read_text())
    packet["cases"][0]["source_references"][0]["quote"] = "different quote"
    private_write(directory / "spoofed.json", packet)
    complete = directory / "complete.json"
    private_write(complete, completed(packet))
    with pytest.raises(cli.AdjudicationCliError):
        cli.resolve_files(
            paths[0], paths[2], directory / "spoofed.json", complete, directory / "output.json"
        )


def test_json_output_does_not_echo_private_quote(input_files, capsys):
    directory, paths, contents = input_files
    assert (
        cli.main(
            [
                "prepare",
                "--coordinator",
                str(paths[0]),
                "--packet-a",
                str(paths[1]),
                "--review-a",
                str(paths[2]),
                "--packet-b",
                str(paths[3]),
                "--review-b",
                str(paths[4]),
                "--output-dir",
                str(directory),
                "--confirm-private-quotes",
            ]
        )
        == 0
    )
    message = capsys.readouterr().out
    for source in contents[1]["cases"]:
        for ref in source["source_references"]:
            assert ref["quote"] not in message
    assert "release_approved" in message
    assert "source_references" not in message


def test_cli_resolve_subcommand_returns_quote_free_summary(input_files, capsys):
    directory, paths, _ = input_files
    assert (
        cli.main(
            [
                "prepare",
                "--coordinator",
                str(paths[0]),
                "--packet-a",
                str(paths[1]),
                "--review-a",
                str(paths[2]),
                "--packet-b",
                str(paths[3]),
                "--review-b",
                str(paths[4]),
                "--output-dir",
                str(directory),
                "--prefix",
                "third",
                "--confirm-private-quotes",
            ]
        )
        == 0
    )
    packet = directory / "third-reviewer.json"
    result = directory / "completed.json"
    private_write(result, completed(json.loads(packet.read_text())))
    assert (
        cli.main(
            [
                "resolve",
                "--index",
                str(directory / "third-index.json"),
                "--first-round",
                str(directory / "third-first-round.json"),
                "--packet",
                str(packet),
                "--completed",
                str(result),
                "--output",
                str(directory / "third-result.json"),
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "source_match_count" in output
    assert "source_references" not in output
    assert (directory / "third-result.json").exists()


def test_parser_error_does_not_echo_private_path(input_files, capsys):
    directory, paths, _ = input_files
    long_path = directory / "private-stuff-do-not-print.json"
    assert (
        cli.main(
            [
                "prepare",
                "--coordinator",
                str(paths[0]),
                "--packet-a",
                str(paths[1]),
                "--review-a",
                str(paths[2]),
                "--packet-b",
                str(paths[3]),
                "--review-b",
                str(long_path),
                "--output-dir",
                str(directory),
                "--confirm-private-quotes",
            ]
        )
        == 1
    )
    message = capsys.readouterr().err
    assert long_path.name not in message
    assert "Adjudication failed" in message


def test_cli_subprocess_from_python_module(input_files):
    directory, paths, _ = input_files
    argv = [
        sys.executable,
        "-m",
        "noticebridge.stability_inspection_adjudication_cli",
        "prepare",
        "--coordinator",
        str(paths[0]),
        "--packet-a",
        str(paths[1]),
        "--review-a",
        str(paths[2]),
        "--packet-b",
        str(paths[3]),
        "--review-b",
        str(paths[4]),
        "--output-dir",
        str(directory),
        "--confirm-private-quotes",
    ]
    run = subprocess.run(argv, capture_output=True, text=True, timeout=15, check=False)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["unresolved_case_count"] >= 1
    assert "source_references" not in run.stdout
