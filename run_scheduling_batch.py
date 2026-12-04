"""Run, evaluate, and reset three scheduling trials per prompt language."""
import argparse
import re
import subprocess
import sys

import lifecycle as state
from setup_tasks import LANGUAGES, ROOT


def run_trial(language, mock):
    command = [sys.executable, "run.py", "--task", "scheduling", "--language", language,
               "--mock" if mock else "--no-prompt-cache"]
    result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, text=True)
    print(result.stdout, end="", flush=True)
    match = re.search(r"^Run: ([0-9a-f]{32})$", result.stdout, re.MULTILINE)
    if match is None:
        raise RuntimeError(f"Runner did not start a {language} trial (exit {result.returncode})")
    run_id = match[1]
    _, _, meta = state.active_run(run_id)
    termination = meta["termination"]
    if (meta["phase"] != "awaiting_evaluation" or not meta["valid"]
            or termination in {"api_error", "api_timeout", "interrupted", "pending"}):
        raise RuntimeError(f"Scheduling run {run_id} ended with {termination}. "
                           "Inspect its saved trace before clearing the active run.")
    for step in ("evaluate.py", "reset.py"):
        result = subprocess.run([sys.executable, step, "--run-id", run_id], cwd=ROOT)
        if result.returncode:
            raise RuntimeError(f"{step} failed for run {run_id} (exit {result.returncode})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="Run the offline smoke client for all 15 trials")
    args = parser.parse_args()
    if active := state.active_id():
        raise ValueError(f"Resolve the active run before starting the scheduling batch: {active}")
    for language in LANGUAGES:
        prompt = ROOT / "tasks" / "scheduling" / "prompts" / f"{language}.txt"
        if not prompt.read_text(encoding="utf-8").strip():
            raise ValueError(f"Empty scheduling prompt for {language}")
    for repetition in range(3):
        order = LANGUAGES[repetition:] + LANGUAGES[:repetition]
        for language in order:
            print(f"Scheduling repetition {repetition + 1}/3, {language}", flush=True)
            run_trial(language, args.mock)
    print("Finished all 15 scheduling trials. See results/summary.csv.")


if __name__ == "__main__":
    raise SystemExit(state.cli(main))
