"""End-to-end private source registry CLI and quote-free terminal output."""

from __future__ import annotations

import json
import subprocess
import sys

import pymupdf
import pytest

from noticebridge import corpus_cli
from noticebridge.corpus_store import read_registry


def pdf(tmp_path, name="notice.pdf", sentence="Registration deadline is 30 March 2026"):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((30, 50), sentence, fontsize=10)
    path = tmp_path / name
    path.write_bytes(doc.tobytes())
    doc.close()
    return path


def add_arguments(
    root,
    source,
    out,
    *,
    cohort="development",
    issuer="college",
    family="admissions-2026",
    role="original",
    text=True,
):
    return [
        "add",
        "--registry",
        str(root),
        "--output",
        str(out),
        "--source",
        str(source),
        "--pages",
        "1",
        "--issuer",
        issuer,
        "--event-family",
        family,
        "--role",
        role,
        "--cohort",
        cohort,
        "--source-url",
        "https://college.edu.in/notices/2026.pdf",
        "--retrieved",
        "2026-11-30",
        "--published",
        "2026-11-15",
        *([] if text else ["--no-text-index"]),
    ]


def init(tmp_path):
    root = tmp_path / "corpus-v1.json"
    assert corpus_cli.main(["init", "--output", str(root)]) == 0
    return root


def read_output(capsys):
    message = capsys.readouterr()
    assert message.err == ""
    return json.loads(message.out.strip().splitlines()[-1])


def test_init_reports_quote_free_identity(tmp_path, capsys):
    root = init(tmp_path)
    summary = read_output(capsys)
    assert summary["action"] == "init"
    assert summary["sources"] == 0
    assert len(summary["registry_sha256"]) == 64
    assert root.is_file()


def test_add_and_audit_work_on_local_pdf(tmp_path, capsys):
    root = init(tmp_path)
    capsys.readouterr()
    src = pdf(tmp_path)
    output = tmp_path / "corpus-v2.json"
    assert corpus_cli.main(add_arguments(root, src, output)) == 0
    added = read_output(capsys)
    assert added["action"] == "add"
    assert added["sources"] == 1
    assert added["source_id"].startswith("src-")
    assert added["source_authenticity_verified"] is False
    assert corpus_cli.main(["audit", "--registry", str(output)]) == 0
    audit = read_output(capsys)
    assert audit["source_count"] == 1
    assert audit["frozen"] is False
    assert audit["release_approved"] is False
    assert read_registry(output).sources[0].text_signature is not None


def test_add_without_text_index_keeps_content_private(tmp_path, capsys):
    root = init(tmp_path)
    capsys.readouterr()
    src = pdf(tmp_path, sentence="CONFIDENTIAL APPLICATION DEADLINE 20 June 2026")
    output = tmp_path / "corpus-v2.json"
    assert corpus_cli.main(add_arguments(root, src, output, text=False)) == 0
    summary = read_output(capsys)
    assert "CONFIDENTIAL" not in json.dumps(summary)
    assert read_registry(output).sources[0].text_signature is None


def test_freeze_prevents_further_additions(tmp_path, capsys):
    root = init(tmp_path)
    src = pdf(tmp_path)
    second = tmp_path / "second.json"
    corpus_cli.main(add_arguments(root, src, second))
    frozen = tmp_path / "frozen.json"
    assert corpus_cli.main(["freeze", "--registry", str(second), "--output", str(frozen)]) == 0
    result = read_output(capsys)
    assert result["action"] == "freeze"
    assert result["release_approved"] is False
    assert read_registry(frozen).state == "frozen"
    assert corpus_cli.main(add_arguments(frozen, src, tmp_path / "cannot.json")) == 1
    assert not (tmp_path / "cannot.json").exists()


def test_verify_checks_source_bytes_by_identifier(tmp_path, capsys):
    root = init(tmp_path)
    src = pdf(tmp_path)
    second = tmp_path / "v2.json"
    corpus_cli.main(add_arguments(root, src, second))
    record = read_registry(second).sources[0]
    assert (
        corpus_cli.main(
            [
                "verify",
                "--registry",
                str(second),
                "--source",
                str(src),
                "--source-id",
                record.source_id,
            ]
        )
        == 0
    )
    result = read_output(capsys)
    assert result["action"] == "verify"
    assert result["byte_fingerprint_matches"] is True
    assert result["source_authenticity_verified"] is False
    src.write_bytes(src.read_bytes() + b"tampered")
    assert (
        corpus_cli.main(
            [
                "verify",
                "--registry",
                str(second),
                "--source",
                str(src),
                "--source-id",
                record.source_id,
            ]
        )
        == 0
    )
    assert read_output(capsys)["byte_fingerprint_matches"] is False


def test_verify_reindex_checks_native_text_signature(tmp_path, capsys):
    root = init(tmp_path)
    src = pdf(tmp_path)
    second = tmp_path / "v2.json"
    corpus_cli.main(add_arguments(root, src, second))
    record = read_registry(second).sources[0]
    assert (
        corpus_cli.main(
            [
                "verify",
                "--registry",
                str(second),
                "--source",
                str(src),
                "--source-id",
                record.source_id,
                "--reindex",
            ]
        )
        == 0
    )
    result = read_output(capsys)
    assert result["native_text_reindexed"] is True


def test_unknown_source_id_fails_without_quoting_local_pdf(tmp_path, capsys):
    root = init(tmp_path)
    src = pdf(tmp_path)
    assert (
        corpus_cli.main(
            [
                "verify",
                "--registry",
                str(root),
                "--source",
                str(src),
                "--source-id",
                "src-" + "f" * 24,
            ]
        )
        == 1
    )
    message = capsys.readouterr()
    assert "not present" in message.err
    assert "Registration deadline" not in message.err


def test_invalid_input_does_not_publish_destination(tmp_path, capsys):
    root = init(tmp_path)
    src = pdf(tmp_path)
    output = tmp_path / "v2.json"
    args = add_arguments(root, src, output)
    args[args.index("--issuer") + 1] = "INVALID"
    assert corpus_cli.main(args) == 1
    assert not output.exists()
    assert "source PDF" not in capsys.readouterr().err


def test_source_reuse_permissions_not_assumed(tmp_path, capsys):
    root = init(tmp_path)
    src = pdf(tmp_path)
    output = tmp_path / "v2.json"
    assert corpus_cli.main(add_arguments(root, src, output)) == 0
    record = read_registry(output).sources[0]
    assert record.rights == "unknown"
    assert record.permission_note == ""
    assert record.source_url


def test_cli_prevents_overwriting_existing_snapshots(tmp_path, capsys):
    root = init(tmp_path)
    snapshot = root.read_bytes()
    assert corpus_cli.main(["init", "--output", str(root)]) == 1
    assert root.read_bytes() == snapshot
    source = pdf(tmp_path)
    assert corpus_cli.main(add_arguments(root, source, root)) == 1
    assert root.read_bytes() == snapshot


def test_near_duplicate_command_never_claims_semantic_equivalence(tmp_path, capsys):
    root = init(tmp_path)
    assert corpus_cli.main(["near-duplicates", "--registry", str(root)]) == 0
    result = read_output(capsys)
    assert result == {
        "action": "near-duplicates",
        "pairs": [],
        "candidate_pairs": 0,
        "source_authenticity_verified": False,
        "semantics_verified": False,
    }


def test_batch_manifest_creates_atomic_successful_registry_snapshot(tmp_path, capsys):
    root = init(tmp_path)
    src = pdf(tmp_path)
    manifest = tmp_path / "batch.json"
    manifest.write_text(
        json.dumps(
            {
                "kind": "noticebridge-local-corpus-batch",
                "schema_version": 1,
                "sources": [
                    {
                        "path": "notice.pdf",
                        "page_count": 1,
                        "issuer_id": "college",
                        "event_family": "admissions-2026",
                        "notice_role": "original",
                        "cohort": "development",
                        "source_url": "https://college.edu.in/notice.pdf",
                        "retrieved_on": "2026-11-30",
                        "published_on": None,
                        "rights": "unknown",
                        "permission_note": "",
                        "index_text": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    result = tmp_path / "v2.json"
    assert (
        corpus_cli.main(
            ["batch", "--registry", str(root), "--manifest", str(manifest), "--output", str(result)]
        )
        == 0
    )
    outcome = read_output(capsys)
    assert outcome["sources_added"] == 1
    assert len(read_registry(result).sources) == 1


def test_batch_with_missing_source_does_not_modify_existing_registry(tmp_path, capsys):
    root = init(tmp_path)
    original = root.read_bytes()
    batch = tmp_path / "batch.json"
    batch.write_text(
        json.dumps({"kind": "noticebridge-local-corpus-batch", "schema_version": 1, "sources": []}),
        encoding="utf-8",
    )
    result = tmp_path / "broken.json"
    assert (
        corpus_cli.main(
            ["batch", "--registry", str(root), "--manifest", str(batch), "--output", str(result)]
        )
        == 1
    )
    assert not result.exists()
    assert root.read_bytes() == original


@pytest.mark.parametrize(
    "action", ["init", "add", "batch", "freeze", "audit", "near-duplicates", "verify"]
)
def test_command_requires_its_documented_flags(action):
    with pytest.raises(SystemExit) as exc:
        corpus_cli.main([action])
    assert exc.value.code == 2


def test_subprocess_success_is_json_not_source_quotes(tmp_path):
    path = tmp_path / "new.json"
    run = subprocess.run(
        [sys.executable, "-m", "noticebridge.corpus_cli", "init", "--output", str(path)],
        text=True,
        capture_output=True,
        timeout=15,
    )
    assert run.returncode == 0
    assert not run.stderr
    assert json.loads(run.stdout)["sources"] == 0


def test_subprocess_error_is_bounded_and_no_private_quote(tmp_path):
    source = pdf(tmp_path, sentence="PRIVATE ONLY EXAM FEE 10 CRORES")
    root = tmp_path / "missing.json"
    run = subprocess.run(
        [sys.executable, "-m", "noticebridge.corpus_cli", "audit", "--registry", str(root)],
        text=True,
        capture_output=True,
        timeout=15,
    )
    assert run.returncode == 1
    assert "PRIVATE ONLY" not in run.stdout + run.stderr
    assert "Corpus operation failed" in run.stderr
