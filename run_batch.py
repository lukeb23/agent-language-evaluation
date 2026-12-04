"""Shared sequential workflow for the experiment batches."""
import argparse
import re
import subprocess
import sys

import lifecycle as state
from setup_tasks import LANGUAGES, ROOT

TRIALS_PER_LANGUAGE = 30


def run_trial(task, language, mock):
    command = [sys.executable, "run.py", "--task", task, "--language", language,
               "--mock" if mock else "--no-prompt-cache"]
    result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, text=True)
    match = re.search(r"^Run: ([0-9a-f]{32})$", result.stdout, re.MULTILINE)
    if match is None:
        raise RuntimeError(f"Runner did not start a {task}/{language} trial (exit {result.returncode})")
    run_id = match[1]
    _, _, meta = state.active_run(run_id)
    termination = meta["termination"]
    if (meta["phase"] != "awaiting_evaluation" or not meta["valid"]
            or termination in {"api_error", "api_timeout", "interrupted", "pending"}):
        raise RuntimeError(f"{task}/{language} run {run_id} ended with {termination}. "
                           "Inspect its saved trace before clearing the active run.")
    for step in ("evaluate.py", "reset.py"):
        result = subprocess.run([sys.executable, step, "--run-id", run_id], cwd=ROOT,
                                stdout=subprocess.DEVNULL)
        if result.returncode:
            raise RuntimeError(f"{step} failed for run {run_id} (exit {result.returncode})")


def run_batch(task):
    count = TRIALS_PER_LANGUAGE * len(LANGUAGES)
    parser = argparse.ArgumentParser(description=f"Run {count} {task} trials sequentially.")
    parser.add_argument("--mock", action="store_true", help="Use the offline smoke client")
    args = parser.parse_args()
    if active := state.active_id():
        raise ValueError(f"Resolve the active run before starting the {task} batch: {active}")
    for language in LANGUAGES:
        prompt = ROOT / "tasks" / task / "prompts" / f"{language}.txt"
        if not prompt.read_text(encoding="utf-8").strip():
            raise ValueError(f"Empty {task} prompt for {language}")
    for repetition in range(TRIALS_PER_LANGUAGE):
        offset = repetition % len(LANGUAGES)
        for language in LANGUAGES[offset:] + LANGUAGES[:offset]:
            run_trial(task, language, args.mock)
    print(f"Finished {count} {task} trials. See results/summary.csv.")
