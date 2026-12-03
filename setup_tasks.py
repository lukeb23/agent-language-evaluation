"""Generate the two fixed sets of synthetic inputs."""
import csv
import hashlib
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TASKS = ("reconciliation", "scheduling")
LANGUAGES = ("english", "chinese", "telugu", "python", "lean")


def csv_bytes(header, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(header.split(","))
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def inputs(task):
    if task == "reconciliation":
        customers = [("C01", "Ada Lin"), ("C02", "Rao, Anil"), ("C03", "Zoë Park"),
                     ("C04", "Devi Das"), ("C05", "Bo Wu"), ("C06", "Mira Ali")]
        header = "transaction_id,customer_id,amount_cents,status"
        old = [("T01", "C01", 299, "completed"), ("T02", "C02", 1400, "completed"),
               ("T03", "C03", 375, "cancelled"), ("T04", "C05", 890, "completed"),
               ("T01", "C01", 299, "completed")]
        new = [old[0], old[2], ("T05", "C02", 1600, "cancelled"),
               ("T06", "C01", 501, "completed"), ("T07", "C06", 705, "completed"),
               ("T08", "C06", 705, "completed")]
        records = [dict(zip(header.split(","), row)) for row in new]
        return {"customers.csv": csv_bytes("customer_id,name", customers),
                "transactions_2024.csv": csv_bytes(header, old),
                "transactions_2025.json": (json.dumps(records, indent=2) + "\n").encode()}
    if task == "scheduling":
        employees = [(f"E{i}", int(i <= 3)) for i in range(1, 7)]
        days = [1, 2, 3, 3, 4, 5]
        shifts = [(f"S{i}", day) for i, day in enumerate(days, start=1)]
        available = ["124", "135", "2456", "234", "136", "256"]
        pairs = [(f"E{e}", shift) for (shift, _), ids in zip(shifts, available) for e in ids]
        return {"employees.csv": csv_bytes("employee_id,is_supervisor", employees),
                "shifts.csv": csv_bytes("shift_id,day", shifts),
                "availability.csv": csv_bytes("employee_id,shift_id", pairs)}
    raise ValueError("Unknown task")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_inputs(task, directory):
    expected = inputs(task)
    if set(directory.iterdir()) != {directory / name for name in expected}:
        raise ValueError("Unexpected fixture file set. Run setup_tasks.py and inspect fixtures.")
    hashes = {}
    for name, data in expected.items():
        path = directory / name
        if path.is_symlink() or not path.is_file() or sha(path.read_bytes()) != sha(data):
            raise ValueError(f"Fixture mismatch: {name}")
        hashes[name] = sha(data)
    return hashes


if __name__ == "__main__":
    for task in TASKS:
        directory = ROOT / "tasks" / task / "fixtures"
        directory.mkdir(parents=True, exist_ok=True)
        for name, data in inputs(task).items():
            (directory / name).write_bytes(data)
        verify_inputs(task, directory)
        print(f"Verified {task} fixtures")
