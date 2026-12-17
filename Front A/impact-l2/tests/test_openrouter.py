"""Command-line integration using a simulated HTTPS transport."""
import contextlib
import io
import json
import os
from pathlib import Path
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from analyze_impact import format_report, main

CASE = Path(__file__).resolve().parents[1] / "cases" / "case-2-historical"
ARGS = [
    "--before", str(CASE / "before"), "--after", str(CASE / "after"),
    "--diff", str(CASE / "change.diff"), "--scope", "requests",
]


def invoke_cli(args):
    output, error = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
        exit_code = main(args)
    return exit_code, output.getvalue(), error.getvalue()


def api_response(payload):
    return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


class OpenRouterTests(unittest.TestCase):
    def setUp(self):
        environment_patch = patch.dict(os.environ, {"OPENROUTER_API_KEY": "fixture-key"})
        environment_patch.start()
        self.addCleanup(environment_patch.stop)
        transport_patch = patch("impact.openrouter.build_opener")
        self.request = transport_patch.start().return_value.open
        self.addCleanup(transport_patch.stop)

    def test_report_with_valid_evidence(self):
        def response(request, timeout):
            self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer fixture-key")
            self.assertGreater(timeout, 0)
            body = json.loads(request.data)
            self.assertNotIn("fixture-key", request.data.decode())
            self.assertEqual(body["model"], "test/model")
            self.assertFalse(body["stream"])
            self.assertNotIn("tools", body)
            self.assertEqual(body["messages"][0]["role"], "system")
            self.assertIn("Write every explanation and suggested test in English",
                          body["messages"][0]["content"])
            context = json.loads(body["messages"][1]["content"])
            pairs = context["pairs"]
            self.assertEqual(len(pairs), 2)
            prepare_url = pairs[0]
            self.assertTrue(prepare_url["caller_signature"].startswith("prepare_url("))
            self.assertIn("C403 |         self.url = url", prepare_url["caller"])
            diff_line = next(line for line in prepare_url["diff"].splitlines()
                              if line.endswith("+    except InvalidURL:"))
            ref_diff = diff_line.split(" | ", 1)[0]
            self.assertNotIn("test_requests.py", request.data.decode())
            assessments = [
                {"id": "1", "status": "possible_impact", "impact": "Percent-encoding behavior.",
                 "reference": ref_diff, "suggested_test": "Use %ppicture."},
                {"id": 2, "status": "possible_impact", "impact": "Possible effect on redirects.",
                 "reference": "C135", "suggested_test": "Redirect to a URL containing %ppicture."},
            ]
            return api_response({"model": "test/model", "choices": [
                {"message": {"content": json.dumps({"assessments": assessments})}, "finish_reason": "stop"},
            ]})

        self.request.side_effect = response
        exit_code, text, error = invoke_cli([*ARGS, "--ai", "--model", "test/model", "--json"])
        self.assertEqual(exit_code, 0, error)
        self.request.assert_called_once()
        report = json.loads(text)
        self.assertEqual(report["summary"]["compatible"], 3)
        self.assertEqual(report["ai"]["status"], "assessed")
        self.assertEqual(report["ai"]["resolved_model"], "test/model")
        self.assertEqual(report["ai"]["assessments"][0]["lines"], [402])
        self.assertEqual(report["ai"]["assessments"][1]["lines"], [135, 137])
        diff_evidence = report["ai"]["assessments"][0]["evidence"]
        self.assertEqual(diff_evidence, {"source": "diff", "snippet": "+ except InvalidURL:"})
        caller_evidence = report["ai"]["assessments"][1]["evidence"]
        self.assertEqual(caller_evidence["line"], 135)
        self.assertIn("requote_uri(url)", caller_evidence["snippet"])
        terminal_report = format_report(report)
        self.assertIn("BEHAVIOR ANALYSIS · OPENROUTER", terminal_report)
        self.assertIn("POSSIBLE IMPACT — Percent-encoding behavior.", terminal_report)
        self.assertIn("Suggested test: Use %ppicture.", terminal_report)

    def test_no_request_without_ai_flag(self):
        exit_code, text, _ = invoke_cli([*ARGS, "--json"])
        self.assertEqual(exit_code, 0)
        self.assertNotIn("ai", json.loads(text))
        self.request.assert_not_called()

    def test_list_models_without_sending_context(self):
        self.request.return_value = api_response({"data": [{"id": "test/model"}]})
        exit_code, text, error = invoke_cli(["--list-models"])
        self.assertEqual((exit_code, text.strip(), error), (0, "test/model", ""))
        request = self.request.call_args.args[0]
        self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/models/user")
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)

    def test_failure_preserves_static_report(self):
        self.request.side_effect = HTTPError("https://openrouter.ai", 403, "Forbidden", {},
                                                io.BytesIO(b"response body must stay hidden"))
        exit_code, text, _ = invoke_cli([*ARGS, "--ai", "--model", "test/model"])
        self.assertEqual(exit_code, 1)
        self.assertIn("prepare_url", text)
        self.assertIn("Signature COMPATIBLE", text)
        self.assertIn("HTTP 403", text)
        self.assertNotIn("response body must stay hidden", text)

    def test_missing_key(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            exit_code, text, _ = invoke_cli([*ARGS, "--ai", "--model", "test/model"])
        self.assertEqual(exit_code, 1)
        self.assertIn("OPENROUTER_API_KEY", text)
        self.request.assert_not_called()

    def test_unverified_evidence_is_rejected(self):
        assessments = [
            {"id": 1, "status": "possible_impact", "impact": "Uncertain",
             "reference": "C9999"},
            {"id": 2, "status": "inconclusive", "impact": "A test is needed.",
             "reference": None},
        ]
        self.request.return_value = api_response({"choices": [
            {"message": {"content": json.dumps({"assessments": assessments})}},
        ]})
        with patch.dict(os.environ, {"OPENROUTER_MODEL": "test/model"}):
            exit_code, text, _ = invoke_cli([*ARGS, "--ai", "--json"])
        self.assertEqual(exit_code, 0)
        ai = json.loads(text)["ai"]
        self.assertEqual(ai["status"], "partial")
        self.assertEqual([a["status"] for a in ai["assessments"]], ["inconclusive"])
        self.assertIn("missing reference or reference outside the supplied snippets", ai["warnings"][0])

    def test_valid_json_with_no_acceptable_assessments(self):
        assessments = [
            {"id": 1, "status": "possible_impact", "impact": "Affects the URL",
             "reference": "D1"},
            {"id": 2, "status": "invalid-status", "impact": "Affects redirection"},
        ]
        self.request.return_value = api_response({"choices": [
            {"message": {"content": json.dumps({"assessments": assessments})}},
        ]})
        exit_code, text, _ = invoke_cli([*ARGS, "--ai", "--model", "test/model", "--json"])
        self.assertEqual(exit_code, 1)
        report = json.loads(text)
        self.assertEqual(report["summary"]["compatible"], 3)
        self.assertEqual(report["ai"]["status"], "error")
        warnings = " ".join(report["ai"]["warnings"])
        self.assertIn("missing reference or reference outside the supplied snippets", warnings)
        self.assertIn("invalid status or explanation", warnings)


if __name__ == "__main__":
    unittest.main()
