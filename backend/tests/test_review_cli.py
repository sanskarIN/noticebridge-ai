"""Private, independent-review command workflows without source text in stdout."""

import json

import pytest
from test_review_packets import report

from noticebridge import review_cli
from noticebridge.review_packets import blank_submission
from noticebridge.review_wire import ReviewWireError, private_write


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    def verified(*_args, **_kwargs):
        return report()

    monkeypatch.setattr(review_cli, "_load_verified_report", verified)
    packet = tmp_path / "blinded.json"
    key = tmp_path / "coordinator.json"
    response = review_cli.prepare(
        tmp_path / "engine.json",
        tmp_path / "original.pdf",
        tmp_path / "revised.pdf",
        packet,
        key,
    )
    assert response["saved_report_replayed"] is True
    return packet, key, tmp_path


def fill(
    packet_path,
    output,
    reviewer,
    *,
    relation="insufficient_context",
    kind="unknown",
    inspection="partially_checked",
):
    packet = json.loads(packet_path.read_text())
    form = blank_submission(packet, reviewer)
    form["independence_attested"] = True
    for item in form["decisions"]:
        item.update(
            relation=relation,
            change_kind=kind,
            inspection=inspection,
            note="Manually viewed source pages where available",
        )
    private_write(output, form)
    return form


def test_prepare_creates_blinded_and_private_coordinator_outputs(prepared):
    packet, key, _ = prepared
    assert packet.is_file()
    assert key.is_file()
    assert review_cli.check_packet(packet, key)["coordinator_verified"] is True
    assert json.loads(packet.read_text())["cases"]
    assert "machine_status" not in packet.read_text()
    assert "machine_status" in key.read_text()


def test_prepare_refuses_to_overwrite_existing_packet_or_key(tmp_path, monkeypatch):
    monkeypatch.setattr(review_cli, "_load_verified_report", lambda *_: report())
    packet, key = tmp_path / "packet.json", tmp_path / "key.json"
    key.write_text("DO NOT OVERWRITE")
    with pytest.raises(ReviewWireError):
        review_cli.prepare(
            tmp_path / "engine.json", tmp_path / "a.pdf", tmp_path / "b.pdf", packet, key
        )
    assert not packet.exists()
    assert key.read_text() == "DO NOT OVERWRITE"


def test_new_form_is_intentionally_unanswered_and_unattested(prepared):
    packet, _, root = prepared
    result = review_cli.create_form(packet, "Reviewer_X", root / "form.json")
    assert result["independence_attested"] is False
    form = json.loads((root / "form.json").read_text())
    assert form["independence_attested"] is False
    assert all(item["relation"] == "unanswered" for item in form["decisions"])


def test_form_is_never_written_twice(prepared):
    packet, _, root = prepared
    target = root / "form.json"
    review_cli.create_form(packet, "Reviewer_X", target)
    before = target.read_bytes()
    with pytest.raises(ReviewWireError):
        review_cli.create_form(packet, "Reviewer_X", target)
    assert target.read_bytes() == before


def test_check_complete_review_does_not_show_quotes(prepared):
    packet, _, root = prepared
    file = root / "review.json"
    fill(packet, file, "Reviewer_X")
    result = review_cli.check_submission(packet, file)
    assert result == {
        "operation": "check",
        "cases": 5,
        "answered": 5,
        "unanswered": 0,
        "independence_attested": True,
        "authority_verified": False,
    }
    assert "Manually viewed" not in json.dumps(result)
    assert "Reviewer_X" not in json.dumps(result)


def test_check_requires_explicit_allow_incomplete_flag(prepared):
    packet, _, root = prepared
    file = root / "review.json"
    review_cli.create_form(packet, "Reviewer_X", file)
    with pytest.raises(ReviewWireError):
        review_cli.check_submission(packet, file)
    result = review_cli.check_submission(packet, file, allow_incomplete=True)
    assert result["answered"] == 0
    assert result["unanswered"] == 5


def test_reconcile_writes_source_bound_counts_not_quotes_to_stdout(prepared):
    packet, key, root = prepared
    first = root / "first.json"
    second = root / "second.json"
    fill(packet, first, "Reviewer_X")
    fill(packet, second, "Reviewer_Y")
    target = root / "reconciled.json"
    summary = review_cli.reconcile_files(packet, first, second, target, key_path=key)
    assert target.is_file()
    assert summary["case_count"] == 5
    assert summary["unresolved_cases"] == 5
    assert summary["release_approved"] is False
    assert summary["authority_verified"] is False
    assert "original.pdf" not in json.dumps(summary)
    saved = json.loads(target.read_text())
    assert saved["cases"]
    assert "machine_status" in saved["cases"][0]


def test_reconcile_without_private_coordinator_key_keeps_engine_labels_out(prepared):
    packet, _, root = prepared
    a, b, c = (root / name for name in ("a.json", "b.json", "c.json"))
    fill(packet, a, "Reviewer_A")
    fill(packet, b, "Reviewer_B")
    review_cli.reconcile_files(packet, a, b, c)
    saved = json.loads(c.read_text())
    assert not saved["coordinator_key_included"]
    assert all(item["machine_status"] is None for item in saved["cases"])


def test_adjudication_form_creates_blank_only_for_unresolved_cases(prepared):
    packet, _, root = prepared
    a, b, c = (root / name for name in ("a.json", "b.json", "adjudication.json"))
    fill(packet, a, "Reviewer_A")
    fill(packet, b, "Reviewer_B")
    summary = review_cli.create_adjudication_form(packet, a, b, "Reviewer_C", c)
    assert summary["disputed_or_uncertain_cases"] == 5
    saved = json.loads(c.read_text())
    assert all(row["relation"] == "unanswered" for row in saved["decisions"])


def test_cli_check_packet_emits_machine_readable_quote_free_summary(prepared, capsys):
    packet, key, _ = prepared
    assert review_cli.main(["check-packet", "--packet", str(packet), "--key", str(key)]) == 0
    output = capsys.readouterr()
    assert not output.err
    assert json.loads(output.out)["cases"] == 5
    assert "Application deadline" not in output.out


def test_cli_check_unknown_or_unsupported_action_is_rejected(prepared, capsys):
    packet, _, root = prepared
    missing = root / "absent.json"
    assert review_cli.main(["check", "--packet", str(packet), "--submission", str(missing)]) == 1
    captured = capsys.readouterr()
    assert "Review failed:" in captured.err
    assert "deadline" not in captured.err.lower()
    assert not captured.out


def test_cli_form_validates_reviewer_pseudonym_before_writing(prepared, capsys):
    packet, _, root = prepared
    target = root / "bad.json"
    assert (
        review_cli.main(
            ["form", "--packet", str(packet), "--reviewer", "<unsafe>", "--output", str(target)]
        )
        == 1
    )
    assert not target.exists()
    assert "source" not in capsys.readouterr().out


def test_cli_prepare_uses_verified_backend_report_and_does_not_skip_replay(tmp_path, monkeypatch):
    def fail_replay(*_args):
        raise review_cli.ReviewCliError("Source pair was not replay verified")

    monkeypatch.setattr(review_cli, "_load_verified_report", fail_replay)
    packet, key = tmp_path / "packet.json", tmp_path / "key.json"
    with pytest.raises(review_cli.ReviewCliError, match="not replay"):
        review_cli.prepare(
            tmp_path / "saved.json", tmp_path / "a.pdf", tmp_path / "b.pdf", packet, key
        )
    assert not packet.exists() and not key.exists()


def test_tampered_packet_cannot_validate_or_generate_review_form(prepared):
    packet, _, root = prepared
    data = json.loads(packet.read_text())
    data["cases"][0]["source_references"][0]["quote"] = "FALSE DEADLINE"
    modified = root / "tampered.json"
    modified.write_text(json.dumps(data))
    with pytest.raises(ReviewWireError):
        review_cli.create_form(modified, "Reviewer_X", root / "new.json")
    assert not (root / "new.json").exists()


def test_reconciliation_rejects_duplicate_reviewer_identifiers(prepared):
    packet, _, root = prepared
    first, second = root / "a.json", root / "b.json"
    fill(packet, first, "Reviewer_X")
    fill(packet, second, "reviewer_x")
    with pytest.raises(ReviewWireError):
        review_cli.reconcile_files(packet, first, second, root / "result.json")


def test_malformed_review_json_fails_without_echoing_user_content(prepared, capsys):
    packet, _, root = prepared
    path = root / "bad.json"
    path.write_text('{"private": "SECRET PDF QUOTE", "private": "duplicate"}')
    assert review_cli.main(["check", "--packet", str(packet), "--submission", str(path)]) == 1
    err = capsys.readouterr().err
    assert "SECRET PDF QUOTE" not in err
    assert "duplicate" in err.lower()


def test_packet_checks_fail_when_coordinator_key_modified(prepared):
    packet, key, root = prepared
    modified = json.loads(key.read_text())
    modified["packet_sha256"] = "f" * 64
    output = root / "modified.json"
    output.write_text(json.dumps(modified))
    with pytest.raises(ReviewWireError):
        review_cli.check_packet(packet, output)
