"""Manually evaluate one closed trial and upsert its private summary row."""
import csv
import io
import json
import time
from decimal import Decimal

import lifecycle as state
from evals import test_reconciliation, test_scheduling
from sandbox import Sandbox
from setup_tasks import ROOT, verify_inputs


def observations(events):
    responses = [e for e in events if e["kind"] == "api_response"]
    requests = [e for e in events if e["kind"] == "api_request"]
    results = [e["result"] for e in events if e["kind"] == "tool_result"]
    complete = bool(requests) and len(responses) == len(requests)
    fields = dict(input=("prompt_tokens",), output=("completion_tokens",), total=("total_tokens",),
                  cached=("prompt_tokens_details", "cached_tokens"),
                  reasoning=("completion_tokens_details", "reasoning_tokens"))
    totals = {}
    for name, path in fields.items():
        values = []
        for response in responses:
            value = response["usage"]
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            values.append(value)
        totals[name] = sum(values) if complete and all(v is not None for v in values) else None
    span = next((e for e in reversed(events) if "elapsed_seconds" in e), {})
    return dict(elapsed_seconds=span.get("elapsed_seconds"), tokens=totals,
                tool_calls=sum(e["kind"] == "tool_call" for e in events),
                failed_commands=sum(r["exit_code"] != 0 for r in results)
                                + sum(e["kind"] == "tool_error" for e in events))


def price(tokens, rates, events=()):
    if not rates or any(tokens[k] is None for k in ("input", "output")):
        return None
    regular, cached, output = [Decimal(rates[k]) for k in ("input", "cached_input", "output")]
    hits = tokens["cached"]
    if hits is None and regular != cached:
        return None
    cost = tokens["input"] * regular + (hits or 0) * (cached - regular) + tokens["output"] * output
    if "cache_write" in rates:
        for event in events:
            if event["kind"] != "api_response":
                continue
            usage = event["usage"]
            writes = (usage.get("prompt_tokens_details") or {}).get("cache_write_tokens")
            if (writes is None or usage.get("service_tier") != "default"
                    or usage["prompt_tokens"] > 272000):
                return None
            cost += writes * (Decimal(rates["cache_write"]) - regular)
    return format(cost / 1000000, "f")


def summary(report):
    flat = {k: v for k, v in report.items() if k not in {"tokens", "checks"}}
    flat.update({f"tokens_{k}": v for k, v in report["tokens"].items()})
    flat.update({f"check_{i:02d}": "PASS" if c["passed"] else "FAIL"
                 for i, c in enumerate(report["checks"], 1)})
    path = state.RESULTS / "summary.csv"
    previous = []
    if path.exists():
        with path.open(newline="", encoding="utf-8") as f:
            previous = [row for row in csv.DictReader(f) if row["run_id"] != report["run_id"]]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(flat))
    writer.writeheader()
    writer.writerows(previous)
    writer.writerow(flat)
    state.atomic_text(path, stream.getvalue())


def display(report):
    r = report
    def show(value):
        return "unavailable" if value is None else value
    print(f"Run: {r['run_id']} | Task: {r['task']} | Language: {r['language']}")
    print(f"Model: {r['model']} | Termination: {r['termination']}")
    elapsed = r["elapsed_seconds"]
    print(f"Elapsed: {show(round(elapsed, 3) if elapsed is not None else None)} s")
    print("Tokens:", " ".join(f"{k}={show(r['tokens'][k])}" for k in ("input", "output", "total")))
    print("Token cost:", "unavailable" if r["cost_usd"] is None else f"${r['cost_usd']}")
    print(f"Tool calls: {r['tool_calls']} | Failed commands: {r['failed_commands']}\n")
    for i, check in enumerate(r["checks"], 1):
        detail = f" ({check['detail']})" if check["detail"] else ""
        print(f"{i:02d}  {'PASS' if check['passed'] else 'FAIL'}  {check['name']}{detail}")
    print(f"\nScore: {r['passed']}/10 ({r['percentage']}%)")
    print("Full task success:", "yes" if r["full_task_success"] else "no")


def main():
    p = state.parser(__doc__)
    p.add_argument("--notes", help="Set or replace private qualitative notes")
    args = p.parse_args()
    with state.lock():
        folder, _, meta = state.active_run(args.run_id)
        if meta["phase"] not in {"awaiting_evaluation", "evaluated"}:
            raise ValueError("Evaluation requires a terminated trial")
        if not meta["valid"]:
            raise ValueError("Invalid trial. Inspect the private trace and reset with --abandon")
        if Sandbox(args.run_id).exists():
            raise ValueError("Trial container still exists. Grading refused")
        path = folder / "evaluation.json"
        if path.exists():
            report = state.read_json(path)
        else:
            start = time.monotonic()
            fixtures = ROOT / "tasks" / meta["task"] / "fixtures"
            if verify_inputs(meta["task"], fixtures) != meta["fixture_hashes"]:
                raise ValueError("Trusted fixtures differ from trial inputs")
            module = {"reconciliation": test_reconciliation, "scheduling": test_scheduling}[meta["task"]]
            checks = module.grade(fixtures, folder / "artifacts")
            with (folder / "trace.jsonl").open(encoding="utf-8") as f:
                events = [json.loads(line) for line in f]
            metrics = observations(events)
            passed = sum(c["passed"] for c in checks)
            report = {k: meta[k] for k in ("run_id", "task", "language", "model", "termination", "mock")}
            report.update(metrics, checks=checks, passed=passed, score=passed / 10,
                          percentage=passed * 10, full_task_success=passed == 10,
                          cost_usd=price(metrics["tokens"], meta["rates"], events), notes="",
                          evaluation_seconds=time.monotonic() - start)
        if args.notes is not None:
            report["notes"] = args.notes
        state.write_json(path, report)
        summary(report)
        meta["phase"] = "evaluated"
        state.write_json(folder / "run.json", meta)
        display(report)


if __name__ == "__main__":
    raise SystemExit(state.cli(main))
