import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from agent import RequestDeadline, TOOL, Trace, mock_client, run_loop
from config import Settings


class LoopTests(unittest.TestCase):
    def exercise(self, request, **overrides):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", OPENAI_API_KEY="example-key"):
            path = Path(tmp) / "trace"
            result = dict(stdout="example-key", stderr="", exit_code=0, timed_out=False, truncated=False)
            status = run_loop("raw\r\n人\n", replace(Settings(), **overrides), request,
                              lambda *_: result, Trace(path))
            raw = path.read_text()
            self.assertNotIn("example-key", raw)
            return status, [json.loads(line) for line in raw.splitlines()]

    def test_conversation(self):
        status, trace = self.exercise(mock_client)
        self.assertEqual(status, "completed")
        self.assertEqual(trace[0]["messages"][1]["content"], "raw\r\n人\n")
        self.assertEqual(trace[0]["tools"], [TOOL])
        self.assertEqual(TOOL["function"]["name"], "run_shell")
        self.assertEqual(list(TOOL["function"]["parameters"]["properties"]), ["command"])
        self.assertFalse(any(word in json.dumps(TOOL) for word in ("eval", "grade", "reference")))
        self.assertIsNone(trace[2]["usage"])
        self.assertEqual(trace[-1]["final_response"], "Offline smoke test complete.")

    def test_retry_limit(self):
        def failing(*_):
            raise RequestDeadline()
        status, trace = self.exercise(failing)
        self.assertEqual(status, "api_error")
        self.assertEqual([e["retry"] for e in trace if e["kind"] == "api_error"], [True, False])

    def test_tool_limit(self):
        status, trace = self.exercise(lambda *_: mock_client([{"role": "user"}], 1), tool_calls=1)
        self.assertEqual(status, "tool_call_limit")
        self.assertEqual(sum(e["kind"] == "tool_call" for e in trace), 1)
