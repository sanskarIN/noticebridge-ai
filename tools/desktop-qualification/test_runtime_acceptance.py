import copy
import json
import unittest
from email.message import Message
from unittest.mock import patch

import runtime_acceptance as probe


class AcceptanceTests(unittest.TestCase):
    def test_generated_pdf_xref_points_to_real_objects(self):
        pdf = probe.make_pdf("Application fee: Rs. 12001")
        offset = int(pdf.split(b"startxref\n")[1].splitlines()[0])
        records = pdf[offset:].splitlines()[3:8]
        self.assertEqual(len(records), 5)
        for ref, record in enumerate(records, 1):
            self.assertTrue(pdf[int(record[:10]):].startswith(f"{ref} 0 obj\n".encode()))

    def test_expected_values_are_transmitted_in_two_distinct_pdfs(self):
        body, expected = probe.comparison_fixture("a" * 32)
        self.assertEqual(body.count(b"%PDF-1.4"), 2)
        self.assertEqual(body.count(b"\r\nfalse\r\n"), 2)
        for name, line in expected.values():
            self.assertIn(name.encode(), body)
            self.assertIn(line.encode(), body)
        self.assertNotEqual(expected["original"][1], expected["revised"][1])

    def test_stale_citation_roles_bad_geometry_and_unconfirmed_data_rejected(self):
        _, expected = probe.comparison_fixture("a" * 32)
        finding = {"category": "fee", "status": "confirmed_change", "match_method": "deterministic"}
        for role, (name, line) in expected.items():
            finding[role] = dict(document_id=role, filename=name, page=1, text=line,
                                 extraction_method="native", bbox=[1, 1, 20, 20])
        report = {"findings": [finding]}
        probe.check_report(report, expected)
        for field, value in [
            ("filename", "sample.pdf"), ("text", "wrong fee"), ("page", True),
            ("document_id", "revised"), ("bbox", [1, 1, 20, 900]), ("extraction_method", "ocr"),
        ]:
            altered = copy.deepcopy(report)
            altered["findings"][0]["original"][field] = value
            with self.subTest(field=field), self.assertRaises(probe.QualificationError):
                probe.check_report(altered, expected)

    def replies(self):
        html, data = Message(), Message()
        html["Content-Type"] = "text/html"
        data["Content-Type"] = "application/json"
        data["Cache-Control"] = "no-store"
        return [(200, html, b"NoticeBridge"), (200, data, json.dumps(
            {"status": "ok", "version": "1.0.0"}).encode()), (421, data, b""),
                (403, data, b""), (200, data, b'{"findings":[]}')]

    def test_completed_probe_sends_identical_fixture_to_negative_and_positive_cases(self):
        with patch.object(probe, "request", side_effect=self.replies()) as run:
            with patch.object(probe, "check_report") as verify:
                probe.qualify(8000, "1.0.0")
        self.assertEqual(run.call_args_list[2].kwargs["host"], "qualification.invalid")
        self.assertEqual(run.call_args_list[3].kwargs["origin"], "https://qualification.invalid")
        self.assertEqual(run.call_args_list[4].kwargs["origin"], "http://127.0.0.1:8000")
        self.assertEqual(run.call_args_list[3].kwargs["body"], run.call_args_list[4].kwargs["body"])
        verify.assert_called_once()

    def test_no_fixture_sent_when_host_gate_fails(self):
        replies = self.replies()
        replies[2] = replies[1]
        with patch.object(probe, "request", side_effect=replies) as run:
            with self.assertRaisesRegex(probe.QualificationError, "Host"):
                probe.qualify(8000, "1.0.0")
        self.assertEqual(run.call_count, 3)

    def test_static_showcase_refuses_runtime_qualification(self):
        replies = self.replies()
        replies[1] = (404, replies[1][1], b"")
        with patch.object(probe, "request", side_effect=replies) as run:
            with self.assertRaisesRegex(probe.QualificationError, "API unavailable"):
                probe.qualify(8000, "1.0.0")
        self.assertEqual(run.call_count, 2)


if __name__ == "__main__":
    unittest.main()