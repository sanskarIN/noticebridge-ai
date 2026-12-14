"""Only generated fictional PDFs; no endpoint or network needed."""

import hashlib
import json
import subprocess
import unittest
from unittest.mock import patch

import pymupdf

from noticebridge import corpus_pdf as pdf
from noticebridge.corpus_search_cli import CorpusSource
from noticebridge.document_ingestion import IngestionError

FIRST = "Applications close on 18 January 2027 at 5:00 PM IST."
SECOND = "Applications close on 20 January 2027 at 5:00 PM IST."


def sample(*texts: str | None, encrypted: bool = False) -> bytes:
    with pymupdf.open() as doc:
        for text in texts:
            # Deliberately wide enough to keep the long-line cutoff fixture
            # on one extracted text line.
            page = doc.new_page(width=4600, height=300)
            if text is not None:
                page.insert_text((30, 80), text, fontsize=10)
        kwargs = {}
        if encrypted:
            kwargs = {
                "encryption": pymupdf.PDF_ENCRYPT_AES_256,
                "user_pw": "fixture-only", "owner_pw": "fixture-owner",
            }
        return doc.tobytes(no_new_id=True, **kwargs)


class PdfAdapterTest(unittest.TestCase):
    def test_replayable_exact_extracted_line_and_conflict(self):
        first = CorpusSource("fictional-notice.pdf", sample("Fictional archive.", FIRST))
        second = CorpusSource("fictional-update.pdf", sample(SECOND))
        result = pdf.search_pdf_corpus((first, second), "When do applications close?")
        self.assertEqual(result["status"], "excerpts")
        self.assertEqual([item["quote"] for item in result["citations"]], [FIRST, SECOND])
        cite = result["citations"][0]
        self.assertEqual(cite["location"], {"kind": "pdf_text_line", "page": 2, "line": 1})
        self.assertEqual(cite["sha256"], hashlib.sha256(first.content).hexdigest())
        self.assertTrue(pdf.replay_pdf_citation((first, second), cite))
        self.assertFalse(pdf.replay_pdf_citation((second, first), cite))
        self.assertFalse(pdf.replay_pdf_citation((first, second), {**cite, "quote": SECOND}))
        self.assertFalse(
            pdf.replay_pdf_citation(
                (first, second), {**cite, "location": {**cite["location"], "page": 1}}
            )
        )
        self.assertFalse(pdf.replay_pdf_citation((first, second), {**cite, "source_slot": True}))
        renamed = CorpusSource("other.pdf", first.content)
        self.assertFalse(pdf.replay_pdf_citation((renamed, second), cite))
        changed = CorpusSource(first.filename, first.content + b"\n")
        self.assertFalse(pdf.replay_pdf_citation((changed, second), cite))

    def test_unrelated_and_incomplete_coverage_abstain(self):
        good = CorpusSource("good.pdf", sample(FIRST))
        unrelated = pdf.search_pdf_corpus((good,), "Where is the venue?")
        self.assertEqual(unrelated["reason"], "no_full_term_match")
        self.assertEqual(unrelated["citations"], [])
        for lines in ((FIRST, None, SECOND), (FIRST, "x" * 481, SECOND)):
            with self.subTest(fixture=lines[1] is None):
                incomplete = CorpusSource("incomplete.pdf", sample(*lines))
                result = pdf.search_pdf_corpus((good, incomplete), "applications close")
                self.assertEqual(result["status"], "abstain")
                self.assertEqual(result["reason"], "pdf_text_incomplete")
                self.assertEqual(result["citations"], [])
                source = result["sources"][1]
                self.assertEqual(source["unindexed_pages"], [2, 3])
                failure = "no_native_text" if lines[1] is None else "extraction_limit"
                self.assertEqual(source["page_status"], ["native_text", failure, "not_examined"])

    def test_bad_and_excessive_inputs_fail_without_quotes(self):
        for content in (
            sample(FIRST, encrypted=True), b"", b"%PDF-malformed",
            sample(*([FIRST] * (pdf.MAX_PDF_PAGES + 1))),
        ):
            with self.subTest(length=len(content)), self.assertRaises(IngestionError) as error:
                pdf.extract_pdf_lines(content)
            self.assertNotIn(FIRST, str(error.exception))
        source = CorpusSource("safe.pdf", sample(FIRST))
        with patch.object(pdf, "extract_pdf_lines") as extract:
            with self.assertRaises(IngestionError):
                pdf.search_pdf_corpus((source, source), "applications")
            with self.assertRaises(IngestionError):
                mixed = (source, CorpusSource("mixed.txt", b"sample"))
                pdf.search_pdf_corpus(mixed, "applications")
            with self.assertRaises(IngestionError):
                pdf.search_pdf_corpus((source, source, source), "applications")
            extract.assert_not_called()

    def test_worker_schema_rejects_hash_and_incomplete_or_forged_coordinates(self):
        fingerprint = "a" * 64
        envelope = {
            "schema": pdf.WORKER_SCHEMA, "sha256": fingerprint,
            "page_count": 2, "page_status": ["native_text", "native_text"],
            "lines": [[1, 1, FIRST], [2, 1, SECOND]],
        }
        for altered in (
            {**envelope, "sha256": "b" * 64},
            {**envelope, "lines": [[1, 1, FIRST]]},
            {**envelope, "lines": [[1, 1, FIRST], [2, True, SECOND]]},
            {**envelope, "lines": [[2, 1, FIRST], [2, 2, SECOND]]},
            {**envelope, "page_status": ["native_text", "no_native_text"]},
            {**envelope, "lines": [], "page_status": ["native_text", True]},
            {**envelope, "lines": [], "page_status": ["not_examined", "no_native_text"]},
            {**envelope, "lines": [], "page_status": ["extraction_limit", "native_text"]},
        ):
            with self.subTest(variant=altered), self.assertRaises(pdf.PdfWorkerUnavailable):
                pdf._decode_worker(json.dumps(altered).encode(), fingerprint)
        duplicate = json.dumps(envelope).replace(
            '"page_count": 2', '"page_count": 2,"page_count": 2'
        )
        with self.assertRaises(pdf.PdfWorkerUnavailable):
            pdf._decode_worker(duplicate.encode(), fingerprint)

    def test_timeout_kills_worker_without_leaking_source(self):
        source = sample(FIRST)
        with (
            patch.object(pdf.subprocess, "Popen") as start,
            patch.object(pdf, "_windows_job", return_value=None),
            patch.object(pdf, "_kill") as kill,
        ):
            worker = start.return_value
            worker.communicate.side_effect = [
                subprocess.TimeoutExpired("pdf-worker", 10), (b"", b""),
            ]
            with self.assertRaises(pdf.PdfWorkerUnavailable) as error:
                pdf.extract_pdf_lines(source)
        kill.assert_called_once_with(worker)
        self.assertNotIn(FIRST, str(error.exception))
        self.assertEqual(worker.communicate.call_args_list[0].kwargs["input"], source)
        self.assertNotIn(FIRST, str(start.call_args.args))
        self.assertIsNone(start.call_args.kwargs["env"].get("OLLAMA_HOST"))

    def test_current_upload_still_rejects_pdf(self):
        from fastapi.testclient import TestClient

        from noticebridge.corpus_upload_api import app

        with TestClient(app) as client:
            response = client.post(
                "/api/experimental/corpus-search",
                data={"question": "applications close"},
                files=[("files", ("fictional.pdf", sample(FIRST)))],
            )
            self.assertEqual(response.status_code, 415)
            self.assertNotIn(FIRST, response.text)
