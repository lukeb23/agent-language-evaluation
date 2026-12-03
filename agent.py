"""One synchronous model conversation. Its only callback is the isolated shell."""
import json
import os
import signal
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import urlsplit

from openai import (APIConnectionError, APIError, APIStatusError, APITimeoutError,
                    AzureOpenAI, DefaultHttpxClient, OpenAI)

from config import AZURE_API_VERSION

SYSTEM = ("Your working directory contains the task's input files. Use run_shell to run "
          "commands in this directory and save the requested output here. Give a final "
          "response when finished.")
TOOL = {"type": "function", "function": {
    "name": "run_shell", "description": "Run a shell command in the working directory.",
    "strict": True, "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                                   "required": ["command"], "additionalProperties": False}}}


def now():
    return datetime.now(timezone.utc).isoformat()


class Trace:
    def __init__(self, path):
        self.path = path
        self.secret = os.getenv("OPENAI_API_KEY") or None

    def write(self, kind, **data):
        record = {"time": now(), "kind": kind, **data}
        line = json.dumps(record, ensure_ascii=True)
        if self.secret:
            escaped = json.dumps(self.secret)[1:-1]
            line = line.replace(escaped, "[REDACTED]")
        with self.path.open("a", encoding="utf-8") as file:
            file.write(line + "\n")


class RequestDeadline(TimeoutError):
    pass


@contextmanager
def hard_timeout(seconds):
    # HTTP read timeouts alone do not bound a slowly streaming HTTP response.
    def expire(*_):
        raise RequestDeadline()
    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def openai_client(model, settings, *, endpoint=None, api_version=AZURE_API_VERSION):
    if endpoint is None:
        client = OpenAI(base_url="https://api.openai.com/v1",
                        api_key=os.environ["OPENAI_API_KEY"], max_retries=0)
    else:
        url = urlsplit(endpoint)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment):
            raise ValueError("OPENAI_ENDPOINT must be an HTTPS Azure endpoint URL")
        client = AzureOpenAI(azure_endpoint=endpoint, api_version=api_version,
                             api_key=os.environ["OPENAI_API_KEY"], max_retries=0,
                             http_client=DefaultHttpxClient(follow_redirects=False))

    def request(messages, timeout):
        response = client.chat.completions.create(
            model=model, messages=messages, tools=[TOOL], reasoning_effort=settings.reasoning,
            max_completion_tokens=settings.completion_tokens, service_tier="default", store=False, timeout=timeout)
        choice = response.choices[0]
        message = choice.message.model_dump(include={"role", "content", "tool_calls", "refusal"},
                                            exclude_none=True)
        usage = response.usage.model_dump() if response.usage else None
        if usage is not None:
            usage["service_tier"] = response.service_tier
        return message, choice.finish_reason, usage, response.model
    return request


def mock_client(messages, timeout):
    if messages[-1]["role"] == "user":
        message = {"role": "assistant", "tool_calls": [{"id": "offline-1", "type": "function",
                   "function": {"name": "run_shell", "arguments": '{"command":"ls -1"}'}}]}
        return message, "tool_calls", None, "offline-mock"
    return {"role": "assistant", "content": "Offline smoke test complete."}, "stop", None, "offline-mock"


def run_loop(prompt, settings, request, shell, trace):
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    trace.write("initial", messages=messages, tools=[TOOL])
    start = time.monotonic()
    started_at = now()
    deadline = start + settings.trial_seconds

    def finish(status, final=None):
        trace.write("termination", status=status, started_at=started_at, ended_at=now(),
                    elapsed_seconds=time.monotonic() - start, final_response=final)
        return status

    try:
        return interact(messages, settings, request, shell, trace, deadline, finish)
    except KeyboardInterrupt:
        return finish("interrupted")
    except Exception as exc:
        trace.write("error", error=type(exc).__name__)
        return finish("harness_error")


def interact(messages, settings, request, shell, trace, deadline, finish):
    tool_count = 0
    while True:
        for attempt in range(settings.retries + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return finish("trial_timeout")
            timeout = min(settings.api_seconds, remaining)
            trace.write("api_request", attempt=attempt + 1)
            try:
                with hard_timeout(timeout):
                    message, reason, usage, model = request(messages, timeout)
                break
            except (APIError, RequestDeadline) as error:
                status = getattr(error, "status_code", None)
                transient = (isinstance(error, (APIConnectionError, RequestDeadline))
                             or isinstance(error, APIStatusError) and
                             (status in {408, 409, 429} or status >= 500))
                retry = transient and attempt < settings.retries and time.monotonic() < deadline
                trace.write("api_error", error=type(error).__name__, http_status=status, retry=retry)
                if not retry:
                    if time.monotonic() >= deadline:
                        return finish("trial_timeout")
                    if isinstance(error, (RequestDeadline, APITimeoutError)):
                        return finish("api_timeout")
                    return finish("api_error")
                time.sleep(min(0.25, max(0, deadline - time.monotonic())))
        trace.write("api_response", message=message, finish_reason=reason, usage=usage, model=model)
        messages.append(message)
        if time.monotonic() >= deadline:
            return finish("trial_timeout")
        calls = message.get("tool_calls", [])
        if not calls:
            final = message.get("content") or message.get("refusal")
            return finish("completed" if reason == "stop" else f"model_{reason}", final)
        for call in calls:
            if tool_count >= settings.tool_calls:
                return finish("tool_call_limit")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return finish("trial_timeout")
            tool_count += 1
            trace.write("tool_call", call=call)
            args = None
            try:
                args = json.loads(call["function"]["arguments"])
            except (ValueError, RecursionError):
                pass
            if (call["function"]["name"] != "run_shell" or not isinstance(args, dict)
                    or set(args) != {"command"} or not isinstance(args["command"], str)
                    or "\x00" in args["command"]):
                result = dict(stdout="", stderr="Invalid run_shell arguments", exit_code=None,
                              timed_out=False, truncated=False)
            else:
                try:
                    result = shell(args["command"], min(settings.command_seconds, remaining))
                except (OSError, RuntimeError, ValueError) as error:
                    trace.write("tool_error", error=type(error).__name__)
                    return finish("sandbox_error")
            reply = {"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)}
            trace.write("tool_result", result=result, message=reply)
            messages.append(reply)
            if result["timed_out"]:
                return finish("trial_timeout" if remaining <= settings.command_seconds
                              else "command_timeout")
