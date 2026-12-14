"""Fictional multipart requests through the opt-in local API."""
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from noticebridge import corpus_upload_api as api
from noticebridge.corpus_search_cli import CorpusSource, replay_citation

ROUTE = api.CorpusBodyLimit.path


class LocalCorpusUploadTest(unittest.TestCase):
    def setUp(self):
        self.sources = (
            CorpusSource("notice.txt", b"Fictional orchid boarding opens Monday."),
            CorpusSource("details.md", b"# Orchid\n\nOrchid boarding closes Friday."),
            CorpusSource("schedule.csv", b"event,day\nOrchid boarding,Tuesday"),
        )
        self.files = [("files", (s.filename, s.content)) for s in self.sources]
        self.client = TestClient(api.app)
        self.addCleanup(self.client.close)

    def test_explicit_sources_are_replayable_and_requests_are_disjoint(self):
        result = self.client.post(ROUTE, data={"question": "orchid boarding"}, files=self.files)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        payload = result.json()
        self.assertEqual(payload["status"], "excerpts")
        self.assertEqual(len(payload["citations"]), 3)
        self.assertTrue(all(replay_citation(self.sources, x) for x in payload["citations"]))
        control = self.client.post(
            ROUTE,
            data={"question": "orchid boarding"},
            files=[("files", ("other.txt", b"Fictional unrelated sky blue."))],
        )
        self.assertEqual(control.json()["status"], "abstain")
        self.assertEqual(control.json()["citations"], [])

    def test_formats_and_forms_are_safe_and_atomic(self):
        for data, files, status in (
            ({"question": "orchid"}, [*self.files, ("files", ("private.pdf", b"%PDF-1"))], 415),
            ({"question": "orchid"}, [("files", ("private.txt", b"%PDF-1"))], 415),
            ({"question": "orchid", "privateField": "privateValue"}, self.files, 422),
            ({"question": "orchid"}, [("files", ("x/private.txt", b"foo"))], 422),
            ({"question": "orchid"}, [("question", ("private.txt", b"foo")), *self.files], 422),
        ):
            with self.subTest(status=status, field_count=len(data), file_count=len(files)):
                response = self.client.post(ROUTE, data=data, files=files)
                self.assertEqual(response.status_code, status)
                self.assertNotIn("private", response.text)
                self.assertNotIn("citations", response.text)
        response = self.client.post(
            ROUTE, content=b"bad payload",
            headers={"Content-Type": "multipart/form-data; boundary=example"},
        )
        self.assertEqual(response.status_code, 422)

    def test_limits_and_origin_before_question_handling(self):
        forbidden = self.client.post(
            ROUTE, headers={"Origin": "https://foreign.invalid"},
            data={"question": "orchid"}, files=self.files,
        )
        self.assertEqual(forbidden.status_code, 403)
        with patch.object(api, "MAX_UPLOAD_BODY", 32):
            too_large = self.client.post(ROUTE, content=iter([b"x" * 32, b"x"]))
            self.assertEqual(too_large.status_code, 413)
        with patch.object(api, "MAX_SOURCE_BYTES", 4):
            too_large = self.client.post(ROUTE, data={"question": "orchid"}, files=self.files)
            self.assertEqual(too_large.status_code, 413)
        with patch.object(api, "MAX_ACTIVE_UPLOADS", 0):
            busy = self.client.post(ROUTE, data={"question": "orchid"}, files=self.files)
            self.assertEqual(busy.status_code, 503)

    def test_default_comparison_guard_profiles_unchanged(self):
        from noticebridge import body_limit
        from noticebridge.api import app

        self.assertNotIn(ROUTE, {r.path for r in app.routes})
        with TestClient(app) as client, patch.object(body_limit, "MAX_COMPARE_BODY_BYTES", 4):
            response = client.post("/api/compare", content=b"large")
            self.assertEqual(response.status_code, 413)
            self.assertEqual(response.json()["detail"], "Comparison upload is too large")
