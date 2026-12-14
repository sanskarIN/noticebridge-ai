"""Independent fictional PDF controls for the explicit closing-time path."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase

from test_corpus_pdf import sample

from noticebridge.corpus_pdf import replay_pdf_citation
from noticebridge.corpus_search_cli import CorpusSource
from noticebridge.pdf_closing_time import inspect_closing_time


def pdf(name, *pages):
    return CorpusSource(name, sample(*pages))


class ClosingTimeTest(TestCase):
    def test_explicit_equivalent_clocks_retain_both_citations(self):
        sources = (
            pdf("original.pdf", "Fictional admissions notice.",
                "Applications close on 29 February 2028 at 5:00 PM IST."),
            pdf("revised.pdf", "Application closing time: 17:00 IST."),
        )
        result = inspect_closing_time(sources)
        self.assertEqual(result["status"], "explicit_excerpt")
        self.assertEqual(result["reported_time"], {"clock": "17:00", "zone_as_printed": "IST"})
        self.assertIs(result["authority_or_applicability_verified"], False)
        self.assertEqual([(c["source_slot"], c["location"]["page"]) for c in result["citations"]],
                         [(1, 2), (2, 1)])
        self.assertTrue(all(replay_pdf_citation(sources, c) for c in result["citations"]))

    def test_conflicts_do_not_get_resolved_by_source_order_or_lexical_rank(self):
        first = pdf("first.pdf", *["Application closing time: 17:00 UTC"] * 5)
        last = pdf("last.pdf", "Administrative notes.", "Applications close at 6:15 PM UTC.")
        for sources in ((first, last), (last, first)):
            result = inspect_closing_time(sources)
            self.assertEqual(result["status"], "conflicting_excerpts")
            self.assertIsNone(result["reported_time"])
            self.assertEqual(
                {c["filename"] for c in result["citations"]}, {"first.pdf", "last.pdf"},
            )
            self.assertTrue(all(replay_pdf_citation(sources, c) for c in result["citations"]))

    def test_no_answer_for_date_only_scope_condition_invalid_clock_or_blank_page(self):
        clean = pdf("clean.pdf", "Applications close at 12:00 AM UTC.")
        ambiguous = "no_unambiguous_explicit_time_in_every_source"
        cases = [
            ("Application deadline: 14 December 2026.", ambiguous),
            ("Scholarship applications close at 1:00 PM UTC.", ambiguous),
            ("Applications close at 17:00 UTC, except for returning applicants.",
             ambiguous),
            ("Applications close on 29 February 2027 at 5:00 PM UTC.",
             ambiguous),
            ("Application closing time: 24:00 UTC.", ambiguous),
            ("Application closing time: 0:10 AM UTC.", ambiguous),
            ("Office hours end at 17:00 UTC.", ambiguous),
            (None, "pdf_text_incomplete"),
        ]
        for page, reason in cases:
            with self.subTest(reason=reason, page=page):
                result = inspect_closing_time((clean, pdf("other.pdf", page)))
                self.assertEqual(result["status"], "abstain")
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["citations"], [])
                self.assertIsNone(result["reported_time"])

    def test_distinct_printed_zones_are_not_silently_equated(self):
        a = pdf("a.pdf", "Applications close at 17:00 UTC.")
        b = pdf("b.pdf", "Applications close at 17:00 IST.")
        self.assertEqual(inspect_closing_time((a, b))["status"], "conflicting_excerpts")

    def test_cli_reopens_bytes_and_fails_without_parser_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "fictional.pdf")
            path.write_bytes(sample("Application submission closing time: 12:01 PM."))
            cmd = [sys.executable, "-B", "-m", "noticebridge.pdf_closing_time", str(path)]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=True)
            self.assertEqual(json.loads(result.stdout)["reported_time"],
                             {"clock": "12:01", "zone_as_printed": None})
            path.write_bytes(b"%PDF-malformed")
            failed = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            self.assertEqual(failed.returncode, 2)
            self.assertEqual(failed.stdout, "")
            self.assertNotIn(str(path), failed.stderr)
