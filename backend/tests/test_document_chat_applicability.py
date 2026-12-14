"""Synthetic through-app controls for superseded closing-time notices."""

import os
import unittest
from unittest.mock import patch

import pymupdf
from fastapi.testclient import TestClient

from noticebridge.corpus_pdf import replay_pdf_citation
from noticebridge.corpus_search_cli import CorpusSource
from noticebridge.corpus_upload_api import LocalDocumentChatLimit, app

QUESTION = {"question": "What time do applications close?"}


def source(name, *pages):
    with pymupdf.open() as pdf:
        for lines in pages:
            page = pdf.new_page()
            for row, line in enumerate(lines):
                page.insert_text((36, 72 + row * 20), line)
        return CorpusSource(name, pdf.tobytes())


class ClosingTimeApplicabilityTest(unittest.TestCase):
    def setUp(self):
        local = TestClient(app, base_url="http://127.0.0.1:8189", client=("127.0.0.1", 51990))
        self.addCleanup(local.close)
        self.local = local
        opt_in = patch.dict(os.environ, {"NOTICEBRIDGE_TRUSTED_PDF_PREVIEW": "1"})
        opt_in.start()
        self.addCleanup(opt_in.stop)

    def decision(self, *sources):
        out = self.local.post(
            LocalDocumentChatLimit.path, data=QUESTION,
            files=[("files", (item.filename, item.content)) for item in sources],
        )
        self.assertEqual(out.status_code, 200)
        return out.json()

    def test_does_not_report_time_from_explicitly_withdrawn_notice(self):
        notice = source("withdrawn.pdf", ["THIS NOTICE HAS BEEN WITHDRAWN."],
                        ["Applications close at 17:00 UTC."])
        out = self.decision(notice)
        self.assertEqual(out["status"], "abstain")
        self.assertEqual(out["reason"], "source_marked_inactive")
        self.assertIsNone(out["reported_time"])

    def test_does_not_rank_superseded_and_unmarked_notice_as_current(self):
        prior = source("prior.pdf", ["This notice has been superseded.",
                                    "Applications close at 17:00 UTC."])
        later = source("later.pdf", ["Applications close at 18:15 UTC."])
        out = self.decision(prior, later)
        self.assertEqual(out["status"], "abstain")
        self.assertEqual(out["reason"], "source_marked_inactive")
        self.assertIsNone(out["reported_time"])

    def test_unrelated_and_negated_headings_are_not_withdrawal_metadata(self):
        notice = source("active.pdf", ["This notice has not been withdrawn.",
                                     "Equipment can be withdrawn after use.",
                                     "Applications close at 17:00 UTC."])
        out = self.decision(notice)
        self.assertEqual(out["status"], "explicit_excerpt")
        self.assertTrue(all(replay_pdf_citation((notice,), c) for c in out["citations"]))

    def test_two_unmarked_sources_still_surface_their_disagreement(self):
        a = source("a.pdf", ["Applications close at 17:00 UTC."])
        b = source("b.pdf", ["Applications close at 18:15 UTC."])
        out = self.decision(a, b)
        self.assertEqual(out["status"], "conflicting_excerpts")
        self.assertEqual(len(out["citations"]), 2)
        self.assertTrue(all(replay_pdf_citation((a, b), c) for c in out["citations"]))

    def test_different_dates_with_same_clock_keep_both_passages(self):
        a = source("a.pdf", ["Applications close on 20 December 2026 at 17:00 UTC."])
        b = source("b.pdf", ["Applications close on 22 December 2026 at 17:00 UTC."])
        for ordered in ((a, b), (b, a)):
            with self.subTest(files=[item.filename for item in ordered]):
                out = self.decision(*ordered)
                self.assertEqual(out["status"], "conflicting_excerpts")
                self.assertIsNone(out["reported_time"])
                self.assertEqual(len(out["citations"]), 2)
                self.assertTrue(all(replay_pdf_citation(ordered, c) for c in out["citations"]))

    def test_mixed_dates_report_only_the_shared_clock_with_a_caveat(self):
        a = source("dated.pdf", ["Applications close on 20 December 2026 at 17:00 UTC."])
        b = source("undated.pdf", ["Applications close at 17:00 UTC."])
        out = self.decision(a, b)
        self.assertEqual(out["status"], "explicit_excerpt")
        self.assertEqual(out["reason"], "clock_only_missing_date")
        self.assertEqual(out["reported_time"], {"clock": "17:00", "zone_as_printed": "UTC"})

    def test_same_stated_date_and_clock_agree_with_both_citations(self):
        a = source("a.pdf", ["Applications close on 20 December 2026 at 17:00 UTC."])
        b = source("b.pdf", ["Applications close on 20 December 2026 at 5:00 PM UTC."])
        out = self.decision(a, b)
        self.assertEqual(out["status"], "explicit_excerpt")
        self.assertEqual(out["reported_time"], {"clock": "17:00", "zone_as_printed": "UTC"})
        self.assertEqual(len(out["citations"]), 2)
        self.assertTrue(all(replay_pdf_citation((a, b), c) for c in out["citations"]))
