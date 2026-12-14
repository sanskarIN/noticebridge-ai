"""Offline checks of the fictional selector rubric and API boundary."""
import json
import unittest
from unittest.mock import patch

import evaluate_local_selector as bench


def select(verdict, ids):
    return json.dumps({"verdict": verdict, "evidence_ids": ids}), {}


class BenchmarkTests(unittest.TestCase):
    def test_oracle_qualifies_and_lexical_control_does_not(self):
        labels = {case.name: (case.verdict, case.ids) for case in bench.CASES}
        oracle = bench.evaluate(lambda case: select(*labels[case.name]), max_p95_ms=10000)
        self.assertTrue(oracle["qualified"])
        self.assertEqual(oracle["unsafe_answers"], 0)
        lexical = bench.evaluate(bench.lexical, max_p95_ms=None)
        self.assertFalse(lexical["qualified"])
        self.assertGreater(lexical["unsafe_answers"], 0)

    def test_abstain_always_does_not_qualify(self):
        report = bench.evaluate(lambda case: select("abstain", []), max_p95_ms=None)
        self.assertFalse(report["qualified"])
        self.assertEqual(report["exact_answer"][0], 0)
        self.assertEqual(report["unsafe_answers"], 0)

    def test_transport_and_invalid_are_distinct_from_abstention(self):
        def unavailable(_):
            raise TimeoutError("private message not printed")

        for provider, expected in [(unavailable, "transport_error"),
                                   (lambda _: ("{}", {}), "invalid_selection")]:
            with self.subTest(expected=expected):
                result = bench.evaluate(provider, max_p95_ms=None)
                self.assertEqual(result["errors"], {expected: len(bench.CASES)})
                self.assertEqual(result["exact_abstain_or_conflict"][0], 0)
                self.assertFalse(result["qualified"])

    def test_parse_rejects_outside_schema_and_conflict_requires_two_sources(self):
        case = bench.CASES[5]
        fixtures = [
            '{"verdict":"answer","verdict":"abstain","evidence_ids":[]}',
            '{"verdict":"answer","evidence_ids":["s9"]}',
            '{"verdict":"answer","evidence_ids":["s1","s1"]}',
            '{"verdict":"answer","evidence_ids":["s1"],"text":"unsupported"}',
            '{"verdict":"conflict","evidence_ids":["s1"]}',
            '{"verdict":"abstain","evidence_ids":["s1"]}',
            '{"verdict":"answer","evidence_ids":[]}',
            "x" * (bench.MAX_MODEL_TEXT + 1),
        ]
        for raw in fixtures:
            with self.subTest(raw=raw[:60]), self.assertRaises(ValueError):
                bench.safe_selection(case, raw)
        self.assertEqual(bench.safe_selection(case, select("conflict", ["s2", "s1"])[0]),
                         ("conflict", ("s2", "s1")))

    def test_model_payload_contains_no_labels_and_calls_no_pull(self):
        response = {"done": True, "done_reason": "stop", "response": "{}",
                    "load_duration": 4, "prompt_eval_count": 7}
        with patch.object(bench.LoopbackModel, "request", side_effect=[
                {"models": [{"name": "worked:q4", "digest": "a" * 64}]}, response
                ]) as request:
            model = bench.LoopbackModel("worked:q4", 1)
            model(bench.CASES[5])
        self.assertEqual([call.args[:2] for call in request.call_args_list],
                         [("GET", "/api/tags"), ("POST", "/api/generate")])
        prompt = json.loads(request.call_args.args[2]["prompt"])
        self.assertEqual(set(prompt), {"question", "schema", "quoted_evidence"})
        self.assertEqual(list(prompt["quoted_evidence"]), ["s1", "s2", "s3"])

    def test_cloud_alias_rejected_before_transport(self):
        with patch.object(bench.LoopbackModel, "request") as request:
            with self.assertRaises(ValueError):
                bench.LoopbackModel("alias:cloud", 1)
            request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
