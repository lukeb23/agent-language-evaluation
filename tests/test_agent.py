import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from agent import RequestDeadline, TOOL, Trace, mock_client, run_loop
from config import Settings


class LoopTests(unittest.TestCase):
    def exercise(self, request, *, require_uncached=False, **overrides):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", OPENAI_API_KEY="example-key"):
            path = Path(tmp) / "trace"
            result = dict(stdout="example-key", stderr="", exit_code=0, timed_out=False, truncated=False)
            status = run_loop("raw\r\n人\n", replace(Settings(), **overrides), request,
                              lambda *_: result, Trace(path), require_uncached=require_uncached)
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
        self.assertEqual(status, "api_timeout")
        self.assertEqual([e["retry"] for e in trace if e["kind"] == "api_error"], [True, False])

    def test_tool_limit(self):
        status, trace = self.exercise(lambda *_: mock_client([{"role": "user"}], 1), tool_calls=1)
        self.assertEqual(status, "tool_call_limit")
        self.assertEqual(sum(e["kind"] == "tool_call" for e in trace), 1)

    def test_uncached_mode_requires_zero_reported_hits(self):
        for details, expected in [
            ({"cached_tokens": 0}, "completed"),
            ({"cached_tokens": 5}, "cache_check_failed"),
            ({"cached_tokens": 0, "cache_write_tokens": 5}, "cache_check_failed"),
            ({}, "cache_check_failed"),
        ]:
            with self.subTest(details=details):
                def request(messages, timeout):
                    usage = {"prompt_tokens_details": details}
                    return {"role": "assistant", "content": "done"}, "stop", usage, "offline"
                status, _ = self.exercise(request, require_uncached=True)
                self.assertEqual(status, expected)

    def test_sdk_request_and_usage_without_network(self):
        import httpx
        from openai import OpenAI
        from agent import openai_client
        from config import MODEL

        def endpoint(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], MODEL)
            self.assertEqual(payload["tools"], [TOOL])
            self.assertEqual(payload["reasoning_effort"], "medium")
            self.assertEqual(payload["max_completion_tokens"], 4096)
            self.assertEqual(payload["service_tier"], "default")
            self.assertIs(payload["store"], False)
            self.assertEqual(request.url.path, "/v1/chat/completions")
            return httpx.Response(200, json={
                "id": "offline", "created": 1, "object": "chat.completion", "model": MODEL,
                "service_tier": "default", "choices": [{"index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "done"}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 7, "total_tokens": 57,
                          "completion_tokens_details": {"reasoning_tokens": 3}}})
        with httpx.Client(transport=httpx.MockTransport(endpoint)) as transport:
            def local_client(**kwargs):
                return OpenAI(http_client=transport, **kwargs)
            with patch("agent.OpenAI", side_effect=local_client), patch.dict("os.environ", OPENAI_API_KEY="offline"):
                reply, reason, usage, model = openai_client(MODEL, Settings())(
                    [{"role": "user", "content": "test"}], 1)
            self.assertEqual((reply["content"], reason, model), ("done", "stop", MODEL))
            self.assertEqual(usage["completion_tokens_details"]["reasoning_tokens"], 3)
            self.assertIsNone(usage["prompt_tokens_details"])

    def test_unc_gateway_from_dotenv(self):
        import httpx
        from openai import OpenAI
        from agent import openai_client
        from config import MODEL
        from run import rates

        gateway = "https://azureaiapi.cloud.unc.edu"
        def endpoint(request):
            self.assertEqual(str(request.url), f"{gateway}/openai/v1/chat/completions")
            self.assertEqual(request.headers["authorization"], "Bearer offline")
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], MODEL)
            self.assertEqual(payload["prompt_cache_options"], {"mode": "explicit"})
            self.assertEqual(payload["messages"], [{"role": "user", "content": "test"}])
            return httpx.Response(200, json={
                "id": "offline", "object": "chat.completion", "created": 1, "model": MODEL,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "done"}}]})

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, clear=True):
            (Path(tmp) / ".env").write_text(f"OPENAI_ENDPOINT='{gateway}'\nOPENAI_API_KEY=offline\nOPENAI_MODEL={MODEL}\n")
            with patch("config.ROOT", Path(tmp)):
                settings = Settings.load()
            with httpx.Client(transport=httpx.MockTransport(endpoint)) as transport:
                with patch("unc_provider.OpenAI",
                           side_effect=lambda **kwargs: OpenAI(http_client=transport, **kwargs)):
                    request = openai_client(MODEL, settings, endpoint=os.environ["OPENAI_ENDPOINT"],
                                            no_prompt_cache=True)
                    self.assertEqual(request([{"role": "user", "content": "test"}], 1)[1], "stop")
            self.assertIsNone(rates(gateway))
