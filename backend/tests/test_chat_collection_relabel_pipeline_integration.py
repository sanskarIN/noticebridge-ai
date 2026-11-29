"""Full relabel and lexical retrieval pipeline through existing source/metric auditors."""

import copy
import json

import pytest
from test_chat_collection_audit import artifacts as artifacts
from test_chat_collection_relocation_integration import relocation as relocation

from noticebridge import chat_collection_audit as audit
from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_evaluation_audit as evaluation
from noticebridge import chat_collection_relabel as relabel
from noticebridge import chat_collection_relabel_adapter as adapter
from noticebridge import chat_collection_relabel_cli as relabel_cli
from noticebridge import chat_collection_relabel_comparison_adapter as comparison
from noticebridge import chat_collection_relabel_comparison_cli as comparison_cli
from noticebridge import chat_collection_relocation as move
from noticebridge import chat_collection_retrieval_baseline as baseline
from noticebridge import chat_collection_retrieval_baseline_adapter as lexical
from noticebridge import chat_collection_retrieval_baseline_cli as lexical_cli
from noticebridge import chat_collection_retrieval_experiment_adapter as experiment
from noticebridge import chat_collection_retrieval_experiment_cli as experiment_cli


def encode(value):
    return audit.encode_audit(value)


def evaluation_for(snapshot_raw, labels_raw, coordinates):
    snapshot = audit.parse_snapshot(snapshot_raw)
    labels = evaluation.parse_labels(labels_raw, snapshot)
    observations = [evaluation.score(label, snapshot.sources[label.document_id], rows)
                    for label, rows in zip(labels, coordinates, strict=True)]
    return encode({
        "format": "noticebridge-collection-retrieval-evaluation",
        "version": 1,
        "policy": evaluation.LABEL_POLICY,
        "authority_verified": False,
        "labels_sha256": bundle.digest(labels_raw),
        "metrics": evaluation.summarize(observations),
        "observations": [row.evaluation_wire() for row in observations],
    })


@pytest.fixture
def relabeled(relocation):
    left, right, _, labels, pairs, old_id, new_id = relocation
    right_value = json.loads(right)
    changed = next(outer["sources"][0] for outer in right_value["sources"]
                   if outer["sources"][0]["sha256"] == new_id)
    changed["passages"][0]["text"] = "Application fee: INR 750"
    right = encode(right_value)
    plan = adapter.plan_from_artifacts(left, right, labels, pairs)
    plan_raw = bundle.canonical_json(plan)
    decisions = relabel.encode_decisions(bundle.digest(plan_raw), (relabel.NewLabel(
        plan["cases"][0]["case_id"], "Application fee on page 1?", False, "evidence",
        (move.Coordinate(new_id, 1, 2),), "Fresh target note",
    ),))
    output, result = adapter.apply_decisions(plan_raw, decisions, left, right, labels, pairs)
    return {
        "left": left, "right": right, "old_labels": labels, "new_labels": output,
        "pairs": pairs, "old_id": old_id, "new_id": new_id,
        "plan": plan_raw, "decisions": decisions, "audit": bundle.canonical_json(result),
        "old_report": evaluation_for(left, labels, [[]]),
        "new_report": evaluation_for(right, output, [[{"page": 1, "ordinal": 2}]]),
    }


def test_relabel_fresh_changed_value_is_valid_against_real_parser(relabeled):
    result = json.loads(relabeled["audit"])
    assert result["new_label_coordinates_checked"] is True
    assert result["complete_decision_set"] is True
    assert result["relabeled"] == 1
    assert result["new_positive_labels"] == 1
    target = audit.parse_snapshot(relabeled["right"])
    new = evaluation.parse_labels(relabeled["new_labels"], target)[0]
    assert new.expected[0].text == "Application fee: INR 750"
    assert new.expected[0].ordinal == 2
    assert b"Fresh target note" not in relabeled["audit"]
    assert b"Private original evaluation note" not in relabeled["new_labels"]
    assert not result["previous_evaluation_reused"]


def test_relabel_output_exact_replay(relabeled):
    result = adapter.verify_relabel_output(
        relabeled["plan"], relabeled["decisions"], relabeled["left"], relabeled["right"],
        relabeled["old_labels"], relabeled["pairs"], output_raw=relabeled["new_labels"],
        audit_raw=relabeled["audit"],
    )
    assert result["relabel_output_recomputed"] is True
    assert result["target_label_independence_verified"] is False
    assert result["relabeled"] == 1


@pytest.mark.parametrize("field", ["plan", "audit", "new_labels", "decisions"])
def test_relabel_output_rejects_even_whitespace_rewrites(relabeled, field):
    modified = dict(relabeled)
    # Decision files need not be canonical, but the audit pins their exact bytes.
    modified[field] += b"\n"
    with pytest.raises(bundle.BundleError):
        adapter.verify_relabel_output(
            modified["plan"], modified["decisions"], modified["left"], modified["right"],
            modified["old_labels"], modified["pairs"], output_raw=modified["new_labels"],
            audit_raw=modified["audit"],
        )


def compare(data):
    return comparison.comparison_from_artifacts(
        data["left"], data["right"], data["old_labels"], data["new_labels"],
        data["old_report"], data["new_report"], data["plan"], data["decisions"],
        data["audit"], data["pairs"],
    )


def test_paired_evaluation_uses_both_real_metric_audits(relabeled):
    report = compare(relabeled)
    assert report["both_recorded_metric_audits_performed"] is True
    assert report["relabel_output_recomputed"] is True
    assert report["paired_case_count"] == 1
    assert report["cohorts"]["same_query_definition"]["pairs"] == 1
    assert report["cohorts"]["same_pinned_label_definition"]["pairs"] == 0
    assert report["cohorts"]["same_snapshot_and_label_definition"]["pairs"] == 0
    row = report["cases"][0]
    assert row["input_drift"]["expected_text_hashes"] is True
    assert row["old"]["recall"] == 0
    assert row["new"]["recall"] == 1
    assert row["recorded_metric_changes"]["recall"] == {"direction": "higher", "delta": 1}
    assert not report["controlled_improvement_verified"]


@pytest.mark.parametrize("field", ["old_report", "new_report"])
def test_comparison_rejects_forged_recorded_metrics(relabeled, field):
    modified = dict(relabeled)
    value = json.loads(modified[field])
    value["metrics"]["cases"] = 999
    modified[field] = encode(value)
    with pytest.raises(audit.AuditError):
        compare(modified)


def test_exact_comparison_recomputation(relabeled):
    result = compare(relabeled)
    args = [relabeled[key] for key in ("left", "right", "old_labels", "new_labels", "old_report",
                                       "new_report", "plan", "decisions", "audit", "pairs")]
    checked = comparison.verify_comparison(bundle.canonical_json(result), *args)
    assert checked["comparison_recomputed"] is True
    result["paired_case_count"] = 9
    with pytest.raises(bundle.BundleError):
        comparison.verify_comparison(bundle.canonical_json(result), *args)


def test_independent_baseline_exports_existing_evaluation_protocol(relabeled):
    snapshot, labels = relabeled["right"], relabeled["new_labels"]
    raw, report = lexical.evaluate_baseline(snapshot, labels)
    checked = evaluation.audit_evaluation(raw, labels, snapshot)
    assert checked["metrics_recomputed"] is True
    assert report["source_coordinates_checked"] is True
    assert report["metrics"] == checked["metrics"]
    assert report["independent_lexical_retrieval_executed"] is True
    assert report["browser_ranker_replayed"] is False
    result = lexical.verify_baseline(snapshot, labels, raw, bundle.canonical_json(report))
    assert result["independent_lexical_retrieval_replayed"] is True
    assert b"Application fee" not in bundle.canonical_json(report)


def test_baseline_comparison_requires_exact_same_labels_and_native_snapshot(relabeled):
    snapshot, labels = relabeled["right"], relabeled["new_labels"]
    raw, report = lexical.evaluate_baseline(snapshot, labels)
    result = lexical.compare_baseline(snapshot, labels, raw, bundle.canonical_json(report),
                                      relabeled["new_report"])
    assert result["same_pinned_inputs"] is True
    assert result["paired_case_count"] == 1
    assert result["independent_lexical_retrieval_replayed"] is True
    assert result["alternative_retrieval_replayed"] is False
    assert not result["controlled_improvement_verified"]
    with pytest.raises(audit.AuditError):
        lexical.compare_baseline(snapshot, labels, raw, bundle.canonical_json(report),
                                 relabeled["old_report"])


def test_baseline_replay_rejects_changed_config_or_diagnostics(relabeled):
    snapshot, labels = relabeled["right"], relabeled["new_labels"]
    raw, report = lexical.evaluate_baseline(snapshot, labels)
    with pytest.raises(bundle.BundleError):
        lexical.verify_baseline(snapshot, labels, raw, bundle.canonical_json(report),
                                baseline.Config(match_mode="all"))
    report["case_count"] += 1
    with pytest.raises(bundle.BundleError):
        lexical.verify_baseline(snapshot, labels, raw, bundle.canonical_json(report))


def cohort_from(snapshot_raw, key):
    wire = json.loads(snapshot_raw)
    source = copy.deepcopy(wire["sources"][0])
    source["sources"][0]["sha256"] = key
    wire["sources"] = [source]
    snapshot_raw = encode(wire)
    snapshot = audit.parse_snapshot(snapshot_raw)
    fragment = next(iter(snapshot.sources[key].fragments.values()))
    labels = encode({
        "format": "noticebridge-collection-retrieval-labels",
        "version": 1,
        "policy": evaluation.LABEL_POLICY,
        "authority_verified": False,
        "source_ids": [key],
        "cases": [{"document_id": key, "question": "Application fee?", "include_context": False,
                   "label": "evidence", "note": "",
                   "expected": [{"page": fragment.page, "ordinal": fragment.ordinal,
                                 "text_sha256": fragment.text_sha256}]},
                  {"document_id": key, "question": "unobtainium?", "include_context": False,
                   "label": "no_expected_match", "note": "", "expected": []}],
    })
    return snapshot_raw, labels


def test_experiment_export_uses_actual_heldout_evaluation_protocol(relabeled):
    dev, dev_labels = cohort_from(relabeled["left"], "a" * 64)
    hold, hold_labels = cohort_from(relabeled["right"], "b" * 64)
    profiles = ("default", "all-terms")
    raw, report = experiment.evaluate_experiment(dev, dev_labels, hold, hold_labels, profiles)
    checked = evaluation.audit_evaluation(raw, hold_labels, hold)
    assert report["heldout_standard_metrics"] == checked["metrics"]
    assert report["heldout_source_coordinates_checked"] is True
    assert report["heldout_profiles_executed"] == [report["selected_profile"]]
    assert experiment.verify_experiment(dev, dev_labels, hold, hold_labels, profiles, raw,
                                        bundle.canonical_json(report))["experiment_recomputed"]
    with pytest.raises(bundle.BundleError):
        experiment.evaluate_experiment(dev, dev_labels, dev, dev_labels, profiles)


def write_inputs(folder, data, fields):
    paths = []
    for key in fields:
        path = folder / (key + ".json")
        path.write_bytes(data[key])
        paths.append(str(path))
    return paths


def pair_flags(data):
    return [item for pair in data["pairs"] for item in ("--pair", pair.left, pair.right)]


def test_relabel_cli_end_to_end_and_no_clobber(relabeled, tmp_path):
    keys = ("left", "right", "old_labels", "plan", "decisions")
    paths = write_inputs(tmp_path, relabeled, keys)
    flags = pair_flags(relabeled)
    target = tmp_path / "new-labels"
    args = ["apply", *paths, str(target), *flags]
    assert relabel_cli.main(args) == 0
    assert (target / "labels.json").read_bytes() == relabeled["new_labels"]
    assert (target / "audit.json").read_bytes() == relabeled["audit"]
    assert relabel_cli.main(args) == 2
    report = tmp_path / "check.json"
    assert relabel_cli.main(["verify", *paths, str(target / "audit.json"), "--new-labels",
                             str(target / "labels.json"), *flags, "--output", str(report)]) == 0
    assert json.loads(report.read_bytes())["relabel_output_recomputed"]


def test_comparison_cli_end_to_end(relabeled, tmp_path):
    keys = ("left", "right", "old_labels", "new_labels", "old_report", "new_report",
            "plan", "decisions", "audit")
    paths = write_inputs(tmp_path, relabeled, keys)
    flags = pair_flags(relabeled)
    output = tmp_path / "comparison.json"
    assert comparison_cli.main(["compare", *paths, *flags, "--output", str(output)]) == 0
    assert json.loads(output.read_bytes())["paired_case_count"] == 1
    check = tmp_path / "check.json"
    assert comparison_cli.main(["verify", *paths, str(output), *flags, "--output", str(check)]) == 0
    assert json.loads(check.read_bytes())["comparison_recomputed"]


def test_lexical_cli_end_to_end(relabeled, tmp_path):
    paths = write_inputs(tmp_path, relabeled, ("right", "new_labels", "new_report"))
    target = tmp_path / "baseline"
    assert lexical_cli.main(["run", *paths[:2], str(target)]) == 0
    args = [*paths[:2], str(target / "evaluation.json"), str(target / "audit.json")]
    output = tmp_path / "check.json"
    assert lexical_cli.main(["verify", *args, "--output", str(output)]) == 0
    assert json.loads(output.read_bytes())["independent_lexical_retrieval_replayed"]
    compare = tmp_path / "comparison.json"
    assert lexical_cli.main(["compare", *args, paths[2], "--output", str(compare)]) == 0
    assert json.loads(compare.read_bytes())["same_pinned_inputs"]


def test_experiment_cli_end_to_end(relabeled, tmp_path):
    dev, dev_labels = cohort_from(relabeled["left"], "a" * 64)
    hold, hold_labels = cohort_from(relabeled["right"], "b" * 64)
    paths = write_inputs(tmp_path, {"dev": dev, "dev_labels": dev_labels, "hold": hold,
                                   "hold_labels": hold_labels},
                         ("dev", "dev_labels", "hold", "hold_labels"))
    flags = ["--profile", "default", "--profile", "all-terms"]
    target = tmp_path / "experiment"
    assert experiment_cli.main(["run", *paths, str(target), *flags]) == 0
    output = tmp_path / "check.json"
    assert experiment_cli.main(["verify", *paths, str(target / "evaluation.json"),
                                str(target / "audit.json"), *flags, "--output", str(output)]) == 0
    assert json.loads(output.read_bytes())["experiment_recomputed"]
