"""Run, evaluate, and reset 30 reconciliation trials per prompt language."""

import lifecycle as state
from run_batch import run_batch


def main():
    return run_batch("reconciliation")


if __name__ == "__main__":
    raise SystemExit(state.cli(main))
