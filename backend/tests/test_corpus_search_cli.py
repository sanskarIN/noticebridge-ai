"""Fictional local corpus fixtures and exact citation replay."""

import hashlib
import json
import subprocess
import sys
from dataclasses import asdict

import pytest
from test_document_ingestion import package

from noticebridge import corpus_search_cli as corpus
from noticebridge.corpus_search_cli import CorpusSource, SearchError, search_corpus
from noticebridge.document_ingestion import IngestionError, ingest_document, verify_quotation


@pytest.fixture
def documents():
    return (
        CorpusSource("public.txt", "Écho Orchid enrolment closes on Monday.\r\n".encode()),
        CorpusSource("board.md", b"# Orchid enrolment\n\nOrchid enrolment closes on Tuesday.\n"),
        CorpusSource("schedule.csv", b"group,subject,deadline\nOrchid,enrolment,Wednesday\n"),
        CorpusSource(
            "memo.docx", package("<w:p><w:r><w:t>Orchid enrolment Friday</w:t></w:r></w:p>")
        ),
    )


def test_mixed_fictional_sources_replay_every_citation(documents):
    result = search_corpus(documents, "When is Orchid enrolment?")
    assert result == search_corpus(documents, "When is Orchid enrolment?")
    assert result["status"] == "excerpts"
    assert set(result) == {"schema", "status", "reason", "sources", "citations", "limitations"}
    assert {c["format"] for c in result["citations"]} == {"txt", "markdown", "csv", "docx"}
    for c in result["citations"]:
        s = documents[c["source_slot"] - 1]
        assert c["sha256"] == hashlib.sha256(s.content).hexdigest()
        doc = ingest_document(s.content, filename=s.filename, expected_sha256=c["sha256"])
        assert verify_quotation(doc, c["evidence_id"], c["quote"], start=c["start"])
        passage = next(x for x in doc.passages if x.evidence_id == c["evidence_id"])
        assert c["end"] == c["start"] + len(c["quote"])
        assert c["location"] == asdict(passage.location)
        assert not verify_quotation(doc, c["evidence_id"], c["quote"], start=c["start"] + 1)
    assert "no generated answer" in result["limitations"][0]


@pytest.mark.parametrize(("question", "reason"), [
    ("Orchid helicopter", "no_full_term_match"), ("where is it?", "no_search_terms"),
    ("!!!", "no_search_terms"),
])
def test_abstention_without_full_lexical_evidence(documents, question, reason):
    response = search_corpus(documents, question)
    assert (response["status"], response["reason"], response["citations"]) == (
        "abstain", reason, [],
    )


@pytest.mark.parametrize("question", ["", "x"*513, "ring\ncontrol", "\ud800",
                                      " ".join(f"x{i}" for i in range(25))])
def test_invalid_questions(documents, question):
    with pytest.raises(SearchError):
        search_corpus(documents, question)


def test_duplicate_caps_and_invalid_input_are_atomic(documents, monkeypatch):
    with pytest.raises(SearchError, match="Duplicate"):
        search_corpus((documents[0], CorpusSource("renamed.txt", documents[0].content)), "Orchid")
    with pytest.raises(SearchError, match="eight"):
        search_corpus(documents * 3, "Orchid")
    with pytest.raises(SearchError, match="limit"):
        search_corpus(documents, "Orchid", limit=True)
    with pytest.raises(IngestionError, match="TXT"):
        search_corpus((*documents, CorpusSource("paper.pdf", b"%PDF-")), "Orchid")
    monkeypatch.setattr(corpus, "MAX_CORPUS_CHARACTERS", 25)
    with pytest.raises(SearchError, match="extracted"):
        search_corpus(documents, "Orchid")


def test_entrypoint_scope_and_no_partial_error_output(tmp_path, documents):
    for source in documents:
        (tmp_path / source.filename).write_bytes(source.content)
    (tmp_path / "other.txt").write_text("secret fictional competitor notice")
    cmd = [
        sys.executable, "-m", "noticebridge.corpus_search_cli",
        "--question", "Orchid enrolment", "--limit", "1",
    ]
    completed = subprocess.run(
        cmd + [str(tmp_path / s.filename) for s in documents],
        capture_output=True, text=True, timeout=15, check=True,
    )
    result = json.loads(completed.stdout)
    assert len(result["citations"]) == 1 and not completed.stderr
    assert len(result["sources"]) == 4
    assert "other.txt" not in completed.stdout
    for question, expected in (("competitor notice", "abstain"), ("Écho Orchid", "excerpts")):
        p = subprocess.run(
            [*cmd[:3], "--question", question, str(tmp_path / "public.txt")],
            capture_output=True, text=True, timeout=15, check=True,
        )
        assert json.loads(p.stdout)["status"] == expected
    invalid = subprocess.run(
        cmd + [str(tmp_path / "public.txt"), str(tmp_path / "unreadable.txt")],
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert invalid.returncode == 2 and not invalid.stdout
    assert "unreadable.txt" not in invalid.stderr
