"""Standard-library exact citation receipt controls."""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from noticebridge.corpus_search_cli import CorpusSource, replay_citation, search_corpus


class CitationReplayTest(unittest.TestCase):
    def setUp(self):
        self.sources = (
            CorpusSource("other.txt", b"Fictional ferry rota: noon."),
            CorpusSource("schedule.csv", "topic,day\r\nÉcho,Monday\r\n".encode()),
        )
        self.citation = search_corpus(self.sources, "Écho")["citations"][0]

    def test_replay_rejects_metadata_and_normalized_text_tampering(self):
        self.assertTrue(replay_citation(self.sources, self.citation))
        edits = {
            "schema": "noticebridge-lexical-citation-v2",
            "source_slot": 1,
            "filename": "other.csv",
            "sha256": "0" * 64,
            "format": "txt",
            "evidence_id": "unrelated",
            "extraction_method": "utf8_text",
            "start": False,
            "end": float(self.citation["end"]),
            "quote": self.citation["quote"].replace("Monday", "Friday"),
            "location": dict(self.citation["location"], start_line=True),
        }
        for key, value in edits.items():
            with self.subTest(field=key):
                self.assertFalse(replay_citation(self.sources, dict(self.citation, **{key: value})))
        trimmed = copy.deepcopy(self.citation)
        trimmed["location"].pop("record")
        self.assertFalse(replay_citation(self.sources, trimmed))
        self.assertFalse(replay_citation(self.sources, dict(self.citation, unexpected=None)))

    def test_source_order_name_and_exact_bytes(self):
        first, second = self.sources
        self.assertFalse(replay_citation((second, first), self.citation))
        self.assertFalse(replay_citation((first,), self.citation))
        self.assertFalse(replay_citation(
            (first, CorpusSource("renamed.csv", second.content)), self.citation
        ))
        self.assertFalse(replay_citation(
            (first, CorpusSource(second.filename, second.content.replace(b"\r\n", b"\n"))),
            self.citation,
        ))

    def test_command_replays_without_printing_quote(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            paths = []
            for source in self.sources:
                path = folder / source.filename
                path.write_bytes(source.content)
                paths.append(str(path))
            citation = folder / "citation.json"
            base = [sys.executable, "-B", "-m", "noticebridge.corpus_search_cli"]
            search = subprocess.run(
                [*base, "--question", "Écho", *paths],
                capture_output=True, text=True, check=True, timeout=10,
            )
            found = json.loads(search.stdout)["citations"][0]
            verify = [*base, "--verify-citation", str(citation), *paths]
            citation.write_text(json.dumps(found), encoding="utf-8")
            good = subprocess.run(verify, capture_output=True, text=True, timeout=10)
            self.assertEqual(good.returncode, 0)
            self.assertIs(json.loads(good.stdout)["verified"], True)
            self.assertNotIn("Monday", good.stdout)
            citation.write_text(json.dumps(dict(found, quote="wrong")), encoding="utf-8")
            bad = subprocess.run(verify, capture_output=True, text=True, timeout=10)
            self.assertEqual(bad.returncode, 1)
            self.assertIs(json.loads(bad.stdout)["verified"], False)
            citation.write_text('{"schema":0,"schema":1}', encoding="utf-8")
            error = subprocess.run(verify, capture_output=True, text=True, timeout=10)
            self.assertEqual(error.returncode, 2)
            self.assertEqual(error.stdout, "")
            citation.write_bytes(b" " * (64 * 1024 + 1))
            oversize = subprocess.run(verify, capture_output=True, text=True, timeout=10)
            self.assertEqual(oversize.returncode, 2)
            self.assertEqual(oversize.stdout, "")


if __name__ == "__main__":
    unittest.main()
