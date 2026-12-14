"""Exercise the private document chat through the real ASGI app and parser."""

import os
import unittest
from unittest.mock import patch

import pymupdf
from fastapi.testclient import TestClient

from noticebridge.corpus_pdf import replay_pdf_citation
from noticebridge.corpus_search_cli import CorpusSource, replay_citation
from noticebridge.corpus_upload_api import LocalDocumentChatLimit, app

ROUTE = LocalDocumentChatLimit.path
QUESTION = "What time do applications close?"


def fictional_pdf(line):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        if line is not None:
            page.insert_text((30, 90), line)
        return pdf.tobytes()


class DocumentChatTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(
            app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 52123),
        )
        self.addCleanup(self.client.close)

    def post(self, question, *sources, **kw):
        return self.client.post(
            ROUTE, data={"question": question},
            files=[("files", (s.filename, s.content)) for s in sources], **kw,
        )

    def test_private_page_config_and_text_source_replay(self):
        html = self.client.get("/experimental/document-chat")
        self.assertEqual(html.status_code, 200)
        self.assertIn("Ask your documents", html.text)
        self.assertIn("frame-ancestors 'none'", html.headers["Content-Security-Policy"])
        source = CorpusSource("fictional.txt", b"Orchid ferry boards at noon.")
        answer = self.post("orchid ferry", source)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.headers["Cache-Control"], "no-store")
        self.assertEqual(answer.json()["status"], "excerpts")
        self.assertTrue(replay_citation((source,), answer.json()["citations"][0]))
        other = CorpusSource("other.txt", b"The museum opens in March.")
        self.assertEqual(self.post("orchid ferry", other).json()["status"], "abstain")

    def test_loopback_origin_guard_and_default_pdf_policy(self):
        source = CorpusSource("fictional.pdf", fictional_pdf("Applications close at 17:00 UTC."))
        with patch.dict(os.environ, {"NOTICEBRIDGE_TRUSTED_PDF_PREVIEW": "0"}):
            self.assertFalse(
                self.client.get("/experimental/document-chat/config").json()["trusted_pdf_preview"]
            )
            self.assertEqual(self.post(QUESTION, source).status_code, 415)
        with patch.dict(os.environ, {"NOTICEBRIDGE_TRUSTED_PDF_PREVIEW": "1"}):
            self.assertEqual(
                self.post(QUESTION, source, headers={"Origin": "http://localhost:5173"}).status_code,
                403,
            )
            self.assertEqual(
                self.post(QUESTION, source, headers={"Host": "example.invalid"}).status_code, 403,
            )
            with TestClient(app, base_url="http://127.0.0.1:8000",
                            client=("192.0.2.10", 50000)) as remote:
                self.assertEqual(remote.post(ROUTE, content=b"nope").status_code, 403)

    def test_trusted_pdf_supported_conflicting_blank_and_mixed(self):
        a = CorpusSource("old.pdf", fictional_pdf("Applications close at 17:00 UTC."))
        b = CorpusSource("new.pdf", fictional_pdf("Applications close at 18:15 UTC."))
        unknown = CorpusSource("blank.pdf", fictional_pdf(None))
        text = CorpusSource("other.txt", b"Fictional museum notice.")
        with patch.dict(os.environ, {"NOTICEBRIDGE_TRUSTED_PDF_PREVIEW": "1"}):
            self.assertTrue(
                self.client.get("/experimental/document-chat/config").json()["trusted_pdf_preview"]
            )
            supported = self.post(QUESTION, a)
            self.assertEqual(supported.status_code, 200)
            self.assertEqual(supported.json()["reported_time"], {
                "clock": "17:00", "zone_as_printed": "UTC",
            })
            conflict = self.post(QUESTION, a, b).json()
            self.assertEqual(conflict["status"], "conflicting_excerpts")
            self.assertIsNone(conflict["reported_time"])
            self.assertTrue(all(replay_pdf_citation((a, b), c) for c in conflict["citations"]))
            incomplete = self.post(QUESTION, a, unknown).json()
            self.assertEqual(incomplete["reason"], "pdf_text_incomplete")
            self.assertEqual(self.post(QUESTION, a, text).status_code, 415)
            self.assertEqual(self.post(" " * 513 + QUESTION, a).status_code, 422)
            related = self.post("When do applications close?", a).json()
            self.assertEqual(related["status"], "excerpts")


if __name__ == "__main__":
    unittest.main()
