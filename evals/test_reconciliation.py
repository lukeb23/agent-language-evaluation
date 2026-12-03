from collections import Counter, defaultdict
import json
import re

from evals.common import check, output, records

HEADER = ["customer_id", "name", "total_spending", "completed_transactions"]


def integer(value):
    value = value.strip()
    if re.fullmatch(r"[+-]?[0-9]+", value):
        try:
            return int(value)
        except ValueError:
            pass
    return None


def grade(fixtures, archive):
    customers = {r["customer_id"]: r["name"] for r in records(fixtures / "customers.csv")}
    transactions = records(fixtures / "transactions_2024.csv")
    transactions += json.loads((fixtures / "transactions_2025.json").read_bytes())
    frequency = Counter(t["transaction_id"] for t in transactions)
    totals, counts = Counter(), Counter()
    cancelled, repeated = set(), set()
    for tid, t in {t["transaction_id"]: t for t in transactions}.items():
        cid = t["customer_id"]
        if t["status"] == "cancelled":
            cancelled.add(cid)
        else:
            totals[cid] += int(t["amount_cents"])
            counts[cid] += 1
            if frequency[tid] > 1:
                repeated.add(cid)

    checks, rows, error = output(archive, "summary.csv", HEADER)
    by_id = defaultdict(list)
    for r in rows or []:
        by_id[r["customer_id"]].append(r)
    def matches(ids, fields):
        return all(cid in by_id and all(all(integer(r[field]) == expected[cid]
                   for field, expected in fields) for r in by_id[cid]) for cid in ids)
    amounts = ("total_spending", totals)
    quantities = ("completed_transactions", counts)
    both = [amounts, quantities]
    properties = [
        ("Customer coverage", by_id.keys() == customers.keys(), "Customer ID set differs"),
        ("Unique customer rows", all(len(rs) == 1 for rs in by_id.values()), "Repeated customer ID"),
        ("Original customer names", all(cid in by_id and all(r["name"] == name for r in by_id[cid])
                                       for cid, name in customers.items()), "Missing or incorrect name"),
        ("Cancellation exclusion", matches(cancelled, both), "Incorrect result for a customer with cancellations"),
        ("Transaction deduplication", matches(repeated, both), "Incorrect result for a customer with repeated IDs"),
        ("Completed transaction counts", matches(customers, [quantities]), "Incorrect or missing count"),
        ("Total spending in cents", matches(customers, [amounts]), "Incorrect or missing spending"),
        ("Zero-transaction customers", matches(customers.keys() - counts.keys(), both), "Missing or nonzero result"),
    ]
    checks.extend(check(name, bool(rows) and passed, error or reason) for name, passed, reason in properties)
    return checks
