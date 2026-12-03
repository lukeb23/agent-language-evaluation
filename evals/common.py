"""Read archived CSV as data only."""
import csv
from pathlib import Path


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file, strict=True))


def output(archive, name, header):
    path = Path(archive) / name
    # Preserve Linux workspace filename semantics on case-insensitive hosts.
    exists = (path.parent.is_dir() and any(p.name == name for p in path.parent.iterdir())
              and not path.is_symlink() and path.is_file())
    error = ""
    rows = None
    exact = False
    if exists:
        try:
            with path.open(encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file, strict=True)
                exact = reader.fieldnames == header
                if not reader.fieldnames or not set(header) <= set(reader.fieldnames):
                    raise ValueError("Missing required columns")
                rows = []
                for row in reader:
                    if None in row or None in row.values():
                        raise ValueError("Ragged CSV record")
                    if len(rows) >= 10000:
                        raise ValueError("Excessive assignment or customer rows")
                    rows.append(row)
        except (ValueError, csv.Error, OSError) as exc:
            rows = None
            error = str(exc)
    else:
        error = f"Missing {name}"
    checks = [check("Output file exists", exists, error),
              check("CSV schema and column order", exact and rows is not None,
                    error or "Unexpected CSV header")]
    return checks, rows, error


def check(name, passed, detail):
    return {"name": name, "passed": bool(passed), "detail": "" if passed else detail}
