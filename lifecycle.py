"""Host-only state for one active run. All CLI transitions hold the same POSIX lock."""
import argparse
import fcntl
import json
import os
import re
import sys
from contextlib import contextmanager
from pathlib import Path

from setup_tasks import ROOT

RESULTS = ROOT / "results"
WORK = ROOT / "workspaces"


def atomic_text(path, text):
    tmp = path.with_name("." + path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def write_json(path, data):
    atomic_text(path, json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False) + "\n")


def read_json(path):
    return json.loads(path.read_bytes())


@contextmanager
def lock():
    os.umask(0o077)
    RESULTS.mkdir(mode=0o700, exist_ok=True)
    WORK.mkdir(mode=0o700, exist_ok=True)
    with (RESULTS / ".lock").open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another trial operation is active") from None
        yield


def active_id():
    pointer = RESULTS / "active.json"
    return read_json(pointer) if pointer.exists() else None


def paths(run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Invalid run ID")
    return RESULTS / run_id, WORK / run_id


def active_run(run_id):
    folder, workspace = paths(run_id)
    if active_id() != run_id:
        raise ValueError("Run ID does not match the active workspace")
    return folder, workspace, read_json(folder / "run.json")


def parser(description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--run-id", required=True)
    return p


def cli(main):
    try:
        return main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
