"""Run one fresh conversation. Manual evaluation is a separate CLI."""
import argparse
import os
import shutil
import signal
import uuid
from dataclasses import asdict
from decimal import Decimal, InvalidOperation

import lifecycle as state
from agent import Trace, mock_client, now, openai_client, run_loop
from config import AZURE_API_VERSION, MODEL, Settings
from sandbox import IsolationError, Sandbox
from setup_tasks import LANGUAGES, ROOT, TASKS, sha, verify_inputs


def rates(endpoint=None):
    names = ("input", "cached_input", "output")
    raw = {n: os.getenv("USD_PER_M_" + n.upper()) for n in names}
    if not any(raw.values()):
        if endpoint is not None:
            return None
        return dict(input="0.20", cached_input="0.02", output="1.20", cache_write="0.25",
                    source="OpenAI standard pricing, verified 2026-12-03",
                    url="https://developers.openai.com/api/docs/models/gpt-5.6-luna")
    try:
        if all(v and Decimal(v).is_finite() and 0 <= Decimal(v) <= 1000000 for v in raw.values()):
            return {**raw, "source": "researcher-configured effective rates"}
    except InvalidOperation:
        pass
    raise ValueError("Set all three USD_PER_M rates to nonnegative finite amounts, or leave all blank")


def launch(task, language, mock, *, no_prompt_cache=False):
    with state.lock():
        previous = state.active_id()
        if previous:
            raise ValueError(f"Reset the active run first: {previous}")
        settings = Settings.load()
        endpoint = os.getenv("AZURE_OPENAI_ENDPOINT", os.getenv("OPENAI_ENDPOINT"))
        api_version = os.getenv("OPENAI_API_VERSION", AZURE_API_VERSION)
        source = ROOT / "tasks" / task
        prompt = (source / "prompts" / f"{language}.txt").read_bytes()
        text = prompt.decode("utf-8")
        if not text.strip():
            raise ValueError(f"Empty prompt for {task}/{language}")
        hashes = verify_inputs(task, source / "fixtures")
        model = "offline-mock" if mock else os.getenv("OPENAI_MODEL", "")
        if not mock and (model != MODEL or not os.getenv("OPENAI_API_KEY")):
            raise ValueError(f"Configure OPENAI_API_KEY and OPENAI_MODEL={MODEL} in .env")
        request = mock_client if mock else openai_client(
            model, settings, endpoint=endpoint, api_version=api_version, no_prompt_cache=no_prompt_cache)
        run_id = uuid.uuid4().hex
        box = Sandbox(run_id, settings)
        folder, workspace = state.paths(run_id)
        meta = dict(run_id=run_id, task=task, language=language, model=model, mock=mock,
                    prompt_cache_disabled=no_prompt_cache and not mock,
                    endpoint=endpoint if not mock else None,
                    api_version=api_version if endpoint and not mock else None,
                    settings=asdict(settings), rates=rates(endpoint), fixture_hashes=hashes,
                    prompt_sha256=sha(prompt), created=now(), phase="running", termination="pending",
                    valid=True)
        folder.mkdir(mode=0o700)
        state.write_json(folder / "run.json", meta)
        state.write_json(state.RESULTS / "active.json", run_id)
        print(f"Run: {run_id}", flush=True)
        trace = Trace(folder / "trace.jsonl")
        started = False
        try:
            workspace.mkdir(mode=0o700)
            stage = workspace / "inputs"
            shutil.copytree(source / "fixtures", stage)
            verify_inputs(task, stage)
            box.start({name: (stage / name).read_bytes() for name in hashes})
            started = True
            meta["image_id"] = box.image_id
            state.write_json(folder / "run.json", meta)
            meta["termination"] = run_loop(
                text, settings, request, box.shell, trace, require_uncached=no_prompt_cache and not mock)
            if meta["termination"] in {"sandbox_error", "harness_error", "cache_check_failed"}:
                meta["valid"] = False
        except KeyboardInterrupt:
            meta.update(termination="interrupted", valid=started)
            trace.write("interrupted")
        except Exception as exc:
            meta.update(termination="setup_error" if not started else "harness_error", valid=False)
            trace.write("error", error=type(exc).__name__,
                        detail=str(exc) if isinstance(exc, IsolationError) else "See termination status")
        finally:
            try:
                if started:
                    snapshot = workspace / "snapshot"
                    meta["rejected_artifacts"] = box.snapshot(snapshot)
                    shutil.copytree(snapshot, folder / "artifacts")
            except Exception as exc:
                meta["valid"] = False
                trace.write("archive_error", error=type(exc).__name__, detail=str(exc))
            finally:
                # If Docker is unavailable the running marker survives for explicit recovery.
                state.write_json(folder / "run.json", meta)
                box.remove()
            meta["phase"] = "awaiting_evaluation"
            state.write_json(folder / "run.json", meta)
        print(f"Termination: {meta['termination']}" + ("" if meta["valid"] else " (invalid trial)"))
        return 0 if meta["valid"] and meta["termination"] == "completed" else 1


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--task", required=True, choices=TASKS)
    p.add_argument("--language", required=True, choices=LANGUAGES)
    p.add_argument("--mock", action="store_true", help="Run the offline smoke conversation")
    p.add_argument("--no-prompt-cache", action="store_true",
                   help="Disable API prompt caching and require a zero cached-token count")
    args = p.parse_args()
    def interrupt(*_):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, interrupt)
    return launch(args.task, args.language, args.mock, no_prompt_cache=args.no_prompt_cache)


if __name__ == "__main__":
    raise SystemExit(state.cli(main))
