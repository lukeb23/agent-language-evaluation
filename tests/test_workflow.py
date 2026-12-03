import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from evaluate import observations, price
from setup_tasks import ROOT


class MetricsTests(unittest.TestCase):
    def test_usage_and_rates(self):
        usage = dict(prompt_tokens=100, completion_tokens=20, total_tokens=120,
                     prompt_tokens_details={"cached_tokens": 40},
                     completion_tokens_details={"reasoning_tokens": 10})
        events = [{"kind": "api_request"}, {"kind": "api_response", "usage": usage}] * 2
        totals = observations(events)["tokens"]
        self.assertEqual(totals, dict(input=200, output=40, total=240, cached=80, reasoning=20))
        rates = dict(input="2", cached_input="0.5", output="10")
        self.assertEqual(price(totals, rates), "0.00068")
        published = dict(input="0.20", cached_input="0.02", output="1.20", cache_write="0.25")
        self.assertIsNone(price(totals, published, events))
        usage["prompt_tokens_details"]["cache_write_tokens"] = 10
        usage["service_tier"] = "default"
        self.assertEqual(price(totals, published, events), "0.0000746")
        self.assertIsNone(price(totals, None))
        self.assertIsNone(observations(events + [{"kind": "api_request"}])["tokens"]["total"])
        usage.pop("prompt_tokens_details")
        self.assertIsNone(observations(events)["tokens"]["cached"])
        self.assertIsNone(price(observations(events)["tokens"], rates))


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for path in ROOT.glob("*.py"):
            shutil.copy(path, self.root)
        for name in ("evals", "tasks"):
            shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns("__pycache__"))
        self.results = self.root / "results"
        # Explicitly exclude all account credentials and local experiment settings.
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("OPENAI_", "TRIAL_", "USD_PER_M_", "PYTHONPATH"))}
        self.run_args = ("run.py", "--task", "reconciliation", "--language", "english", "--mock")

    def command(self, *args, ok=True):
        p = subprocess.run([sys.executable, *args], cwd=self.root, env=self.env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def test_manual_workflow(self):
        (self.root / "tasks/scheduling/prompts/telugu.txt").write_bytes(b"")
        self.assertIn("Empty prompt", self.command("run.py", "--task", "scheduling", "--language",
                                                  "telugu", "--mock", ok=False))
        started = self.command(*self.run_args)
        run_id = json.loads((self.results / "active.json").read_text())
        folder = self.results / run_id
        self.assertIn("Termination: completed", started)
        self.assertNotIn("Score:", started)
        self.assertFalse((folder / "evaluation.json").exists())
        self.assertFalse((self.results / "summary.csv").exists())
        self.command(*self.run_args, ok=False)
        self.command("reset.py", "--run-id", run_id, ok=False)
        self.assertEqual({p.name for p in (folder / "artifacts").iterdir()},
                         {"customers.csv", "transactions_2024.csv", "transactions_2025.json"})
        observed = (folder / "trace.jsonl").read_text()
        self.assertNotIn("evaluation.json", observed)
        evaluated = self.command("evaluate.py", "--run-id", run_id, "--notes", "offline only")
        self.assertIn("Score: 0/10", evaluated)
        self.assertIn("total=unavailable", evaluated)
        self.assertEqual(self.command("evaluate.py", "--run-id", run_id), evaluated)
        self.command("reset.py", "--run-id", run_id)
        self.assertFalse((self.root / "workspaces" / run_id).exists())
        original = (folder / "artifacts/customers.csv").read_bytes()
        self.assertEqual(original, (self.root / "tasks/reconciliation/fixtures/customers.csv").read_bytes())
        self.command(*self.run_args)
        second = json.loads((self.results / "active.json").read_text())
        self.assertNotEqual(second, run_id)
        self.assertEqual(original, (self.results / second / "artifacts/customers.csv").read_bytes())
        self.command("evaluate.py", "--run-id", second)
        self.command("reset.py", "--run-id", second)
        with (self.results / "summary.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["run_id"] for r in rows], [run_id, second])
        self.assertEqual(rows[0]["notes"], "offline only")

    def test_active_process_and_crash_recovery(self):
        # Pause only the mock client, after Docker startup and the first request.
        program = ("import run,time; run.mock_client=lambda *_: time.sleep(40); "
                   "run.launch('scheduling','english',True)")
        proc = subprocess.Popen([sys.executable, "-c", program], cwd=self.root, env=self.env,
                                stdout=subprocess.DEVNULL)
        run_id = None
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                pointer = self.results / "active.json"
                if pointer.exists():
                    run_id = json.loads(pointer.read_text())
                    trace = self.results / run_id / "trace.jsonl"
                    if trace.exists() and "api_request" in trace.read_text():
                        break
                time.sleep(0.05)
            else:
                self.fail("Mock client did not reach first request")
            for script in ("evaluate.py", "reset.py"):
                self.assertIn("active", self.command(script, "--run-id", run_id, ok=False))
            self.command(*self.run_args, ok=False)
            proc.kill()
            proc.wait(timeout=5)
            self.assertIn("terminated", self.command("evaluate.py", "--run-id", run_id, ok=False))
            self.command(*self.run_args, ok=False)
            self.assertFalse((self.results / "summary.csv").exists())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if run_id:
                self.command("reset.py", "--run-id", run_id, "--abandon")
        meta = json.loads((self.results / run_id / "run.json").read_text())
        self.assertTrue(meta["abandoned"])
        self.assertFalse(meta["valid"])
        self.assertEqual(meta["termination"], "abandoned")
        self.assertFalse((self.results / "active.json").exists())

    def test_timeout_can_have_correct_output(self):
        command = """cat > summary.csv <<'CSV'
customer_id,name,total_spending,completed_transactions
C01,Ada Lin,800,2
C02,"Rao, Anil",1400,1
C03,Zoë Park,0,0
C04,Devi Das,0,0
C05,Bo Wu,890,1
C06,Mira Ali,1410,2
CSV
echo damaged > customers.csv
sleep 10"""
        message = {"role": "assistant", "tool_calls": [{"id": "offline", "type": "function",
                   "function": {"name": "run_shell", "arguments": json.dumps({"command": command})}}]}
        self.env["TRIAL_COMMAND_SECONDS"] = "1"
        program = ("import run,sys; run.mock_client=lambda *_: (" + repr(message) +
                   ",'tool_calls',None,'offline-mock'); sys.exit(run.launch('reconciliation','english',True))")
        self.assertIn("command_timeout", self.command("-c", program, ok=False))
        run_id = json.loads((self.results / "active.json").read_text())
        folder = self.results / run_id
        self.assertEqual((folder / "artifacts/customers.csv").read_text(), "damaged\n")
        self.assertFalse((folder / "evaluation.json").exists())
        report = self.command("evaluate.py", "--run-id", run_id)
        self.assertIn("Termination: command_timeout", report)
        self.assertIn("Score: 10/10", report)
        self.command("reset.py", "--run-id", run_id)

    def test_failed_isolation_prevents_model_call_and_grading(self):
        program = ("import run,sys; from unittest.mock import patch; "
                   "guard=patch.object(run.Sandbox,'start',side_effect=run.IsolationError('preflight')); "
                   "guard.start(); sys.exit(run.launch('scheduling','english',True))")
        self.assertIn("invalid trial", self.command("-c", program, ok=False))
        run_id = json.loads((self.results / "active.json").read_text())
        folder = self.results / run_id
        self.assertNotIn("api_request", (folder / "trace.jsonl").read_text())
        self.assertIn("Invalid trial", self.command("evaluate.py", "--run-id", run_id, ok=False))
        self.command("reset.py", "--run-id", run_id, "--abandon")
        self.assertFalse((self.results / "summary.csv").exists())
