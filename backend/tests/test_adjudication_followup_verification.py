"""Independent round-trip replay of previously saved human correction queues."""

import copy
import json
from pathlib import Path

import pytest

from noticebridge import adjudication_followup_cli as cli
from noticebridge.adjudication_followup import (
    FollowupError,
    build_followup,
    verify_saved_followup,
)
from noticebridge.review_wire import private_write

ROOT = Path(__file__).resolve().parents[2] / "devtools" / "stability-inspection"
NAMES = ("index", "first-round", "blank", "done", "result")


def sources():
    return [json.loads((ROOT / f"adjudicator-{name}.json").read_text()) for name in NAMES]


def fixture():
    inputs = sources()
    return inputs, build_followup(*inputs)


def test_replay_exact_private_followup_without_issuer_claim():
    inputs, queue = fixture()
    summary = verify_saved_followup(*inputs, queue)
    assert summary["case_count"] == 2
    assert summary["counts"]["publisher_verification_only"] == 2
    assert summary["official_authority_verified"] is False
    assert summary["release_approved"] is False


def test_verified_followup_is_identical_across_separate_replays():
    inputs, queue = fixture()
    assert verify_saved_followup(*inputs, queue) == verify_saved_followup(*sources(), queue)


def test_verifier_does_not_modify_input_or_saved_queue():
    inputs, queue = fixture()
    expected = copy.deepcopy(inputs)
    saved = copy.deepcopy(queue)
    verify_saved_followup(*inputs, queue)
    assert inputs == expected
    assert queue == saved


@pytest.mark.parametrize(
    "mutate",
    [
        lambda q: q.update(kind="not-a-source-followup"),
        lambda q: q.update(schema_version=2),
        lambda q: q.update(case_count=0),
        lambda q: q.update(case_count=2.0),
        lambda q: q.update(source_locator_count=100),
        lambda q: q.update(human_followup_required=False),
        lambda q: q.update(human_followup_required=1),
        lambda q: q.update(official_authority_verified=True),
        lambda q: q.update(official_authority_verified=0),
        lambda q: q.update(release_approved=True),
        lambda q: q.update(release_approved=0),
        lambda q: q.update(source_fingerprints={"original": "a" * 64, "revised": "b" * 64}),
        lambda q: q.update(first_round_sha256="0" * 64),
        lambda q: q.update(third_round_sha256="f" * 64),
        lambda q: q.update(analysis_series_sha256="f" * 64),
        lambda q: q["counts"].update(source_correction=1),
        lambda q: q["counts"].update(publisher_verification_only=1),
        lambda q: q["cases"].reverse(),
        lambda q: q["cases"].pop(),
        lambda q: q["cases"][0].update(case_id="inspection-" + "b" * 24),
        lambda q: q["cases"][0].update(evidence_sha256="0" * 64),
        lambda q: q["cases"][0].update(ready_for_release=True),
        lambda q: q["cases"][0].update(ready_for_release=0),
        lambda q: q["cases"][0].update(group="source_correction"),
        lambda q: q["cases"][0].update(requires_manual_action=False),
        lambda q: q["cases"][0].update(requires_manual_action=1),
        lambda q: q["cases"][0]["source_locators"][0].update(source_page=80),
        lambda q: q["cases"][0]["source_locators"][0].update(source_role="revised"),
        lambda q: q["cases"][0]["source_locators"][0].update(quote_sha256="0" * 64),
        lambda q: q["cases"][0]["source_locators"][0].update(extraction="remote-ai"),
        lambda q: q["cases"][0]["reason_flags"].append("release_approved"),
        lambda q: q["cases"][0].update(private_note="not for export"),
        lambda q: q["cases"][0].update(issuer_authenticity_verified=True),
        lambda q: q["cases"][0].update(recorded_human_outcome="adjudicated_source_issue"),
        lambda q: q["limitations"].append("Source authentication complete"),
    ],
)
def test_rejects_tampered_saved_source_followup_without_silent_repair(mutate):
    inputs, original = fixture()
    altered = copy.deepcopy(original)
    mutate(altered)
    with pytest.raises(FollowupError):
        verify_saved_followup(*inputs, altered)


def test_rejects_a_raw_list_instead_of_a_source_followup():
    inputs, _queue = fixture()
    with pytest.raises(FollowupError):
        verify_saved_followup(*inputs, [])


def test_refuses_a_followup_containing_nonfinite_numbers():
    inputs, queue = fixture()
    queue["confidence"] = float("inf")
    with pytest.raises(FollowupError):
        verify_saved_followup(*inputs, queue)


def test_cli_can_read_and_verify_existing_no_clobber_file(tmp_path):
    inputs, queue = fixture()
    paths = []
    for number, payload in enumerate([*inputs, queue]):
        path = tmp_path / f"case-{number}.json"
        private_write(path, payload)
        paths.append(path)
    result = cli.verify_files(*paths)
    assert result["case_count"] == queue["case_count"]
    assert result["release_approved"] is False
    assert len(list(tmp_path.iterdir())) == 6


def test_cli_does_not_accept_a_modified_existing_file(tmp_path):
    inputs, queue = fixture()
    queue["counts"]["source_correction"] = 3
    paths = []
    for number, payload in enumerate([*inputs, queue]):
        path = tmp_path / f"case-{number}.json"
        private_write(path, payload)
        paths.append(path)
    with pytest.raises(cli.FollowupCliError):
        cli.verify_files(*paths)


def test_cli_verify_existing_switch_uses_no_output_target(tmp_path, capsys):
    inputs, queue = fixture()
    paths = []
    for number, payload in enumerate([*inputs, queue]):
        path = tmp_path / f"case-{number}.json"
        private_write(path, payload)
        paths.append(path)
    arguments = []
    for name, path in zip(
        ("index", "first-round", "blank", "completed", "result"), paths[:5], strict=True
    ):
        arguments.extend([f"--{name}", str(path)])
    arguments.extend(["--verify-existing", str(paths[-1])])
    assert cli.main(arguments) == 0
    stdout = capsys.readouterr().out
    assert json.loads(stdout)["case_count"] == 2
    assert "Deadline" not in stdout
    assert len(list(tmp_path.iterdir())) == 6
