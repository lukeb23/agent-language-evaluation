from collections import Counter, defaultdict
from itertools import combinations, product

from evals.common import check, output, records


def optimum(shifts, available, supervisors):
    choices = []
    for shift in shifts:
        staff = sorted(e for s, e in available if s == shift)
        choices.append([pair for pair in combinations(staff, 2) if supervisors.intersection(pair)])
    best = None
    for assignment in product(*choices):
        loads = Counter(e for pair in assignment for e in pair)
        if max(loads.values()) <= 3:
            score = sum(n*n for n in loads.values())
            if best is None or score < best:
                best = score
    if best is None:
        raise ValueError("Trusted scheduling instance is infeasible")
    return best


def grade(fixtures, archive):
    staff = records(fixtures / "employees.csv")
    employees = {r["employee_id"] for r in staff}
    supervisors = {r["employee_id"] for r in staff if r["is_supervisor"] == "1"}
    shifts = {r["shift_id"] for r in records(fixtures / "shifts.csv")}
    available = {(r["shift_id"], r["employee_id"]) for r in records(fixtures / "availability.csv")}
    checks, rows, error = output(archive, "schedule.csv", ["shift_id", "employee_id"])
    pairs = [(r["shift_id"], r["employee_id"]) for r in rows or []]
    loads = Counter(e for s, e in pairs)
    by_shift = defaultdict(list)
    for s, e in pairs:
        by_shift[s].append(e)
    properties = [
        ("Shift coverage", shifts <= by_shift.keys(), "Required shift missing"),
        ("Valid shift and employee IDs", by_shift.keys() <= shifts and loads.keys() <= employees, "Unknown ID"),
        ("Two distinct employees per shift", all(len(by_shift[s]) == len(set(by_shift[s])) == 2
                                                for s in shifts), "Incorrect staffing"),
        ("No duplicate assignments", len(pairs) == len(set(pairs)), "Repeated assignment"),
        ("Employee availability", set(pairs) <= available, "Unavailable assignment"),
        ("Maximum weekly shifts", all(n <= 3 for n in loads.values()), "Weekly assignment limit exceeded"),
        ("Supervisor coverage", all(supervisors.intersection(by_shift[s]) for s in shifts), "Shift lacks a supervisor"),
    ]
    checks.extend(check(name, bool(rows) and passed, error or reason) for name, passed, reason in properties)
    feasible = all(c["passed"] for c in checks)
    score = sum(loads[e] ** 2 for e in employees)
    checks.append(check("Optimal fairness", feasible and score == optimum(shifts, available, supervisors),
                        "Feasible schedule required" if not feasible else "Fairness score above optimum"))
    return checks
