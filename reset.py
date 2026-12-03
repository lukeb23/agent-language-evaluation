"""Release a graded workspace or explicitly abandon an interrupted trial."""
import shutil

import lifecycle as state
from sandbox import Sandbox
from setup_tasks import ROOT


def main():
    p = state.parser(__doc__)
    p.add_argument("--abandon", action="store_true", help="Record an ungraded trial as abandoned")
    args = p.parse_args()
    with state.lock():
        folder, workspace, meta = state.active_run(args.run_id)
        if meta["phase"] not in {"evaluated", "reset"} and not args.abandon:
            raise ValueError("Grade this trial first, or explicitly use --abandon")
        box = Sandbox(args.run_id)
        box.remove()
        if workspace.parent != ROOT / "workspaces" or workspace.is_symlink():
            raise ValueError("Unsafe workspace path")
        if workspace.exists():
            shutil.rmtree(workspace)
        if meta["phase"] not in {"evaluated", "reset"}:
            meta.update(valid=False, abandoned=True)
            if meta["termination"] == "pending":
                meta["termination"] = "abandoned"
        meta["phase"] = "reset"
        state.write_json(folder / "run.json", meta)
        (state.RESULTS / "active.json").unlink()
        print(f"Reset {args.run_id}" + (" (abandoned)" if meta.get("abandoned") else ""))


if __name__ == "__main__":
    raise SystemExit(state.cli(main))
