import csv
import re
import tempfile
import unittest
from pathlib import Path

from evals import test_reconciliation as rec, test_scheduling as sched
from setup_tasks import LANGUAGES, ROOT, TASKS, inputs, sha, verify_inputs


class TaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def flags(self, task, rows=None):
        module, name, header = {
            "scheduling": (sched, "schedule.csv", ["shift_id", "employee_id"]),
            "reconciliation": (rec, "summary.csv", rec.HEADER),
        }[task]
        if rows is not None:
            with (self.out / name).open("w", newline="") as f:
                csv.writer(f).writerows([header, *rows])
        checks = module.grade(ROOT / "tasks" / task / "fixtures", self.out)
        self.assertEqual(len(checks), 10)
        self.assertTrue(all(c["passed"] or c["detail"] for c in checks))
        return [c["passed"] for c in checks]

    def test_sources(self):
        prompts = re.findall(r"```text\n(You are provided.*?)```", (ROOT / "AGENTS.md").read_text(), re.S)
        for task, canonical in zip(TASKS, prompts, strict=True):
            directory = ROOT / "tasks" / task
            english = directory / "prompts/english.txt"
            if task == "reconciliation":
                # Preserve the researcher-supplied English control byte for byte.
                self.assertEqual(sha(english.read_bytes()),
                                 "2c7eb39f9425038ecd9c328766a3f58df12a43c4dd7dc2c20540eef4b22af811")
            else:
                en = english.read_text()
                self.assertEqual([line for line in en.splitlines() if line],
                                 [line for line in canonical.splitlines() if line])
            for language in LANGUAGES[1:]:
                self.assertTrue((directory / "prompts" / f"{language}.txt").is_file())
            fixture_dir = self.out / task
            fixture_dir.mkdir()
            for name, data in inputs(task).items():
                (fixture_dir / name).write_bytes(data)
            self.assertEqual(verify_inputs(task, fixture_dir), verify_inputs(task, directory / "fixtures"))

    def test_missing_and_malformed(self):
        for task, filename in zip(TASKS, ("summary.csv", "schedule.csv")):
            self.assertEqual(self.flags(task), [False] * 10)
            path = self.out / filename
            path.with_name(filename.upper()).write_text("wrong case")
            self.assertEqual(self.flags(task), [False] * 10)
            path.with_name(filename.upper()).unlink()
            for bad in (b'\xff', b'a,b\n"unfinished', b'wrong\n'):
                path.write_bytes(bad)
                self.assertEqual(self.flags(task), [True] + [False] * 9)

    def test_reconciliation(self):
        rows = [
            ["C06", "Mira Ali", 1410, 2], ["C05", "Bo Wu", 890, 1],
            ["C04", "Devi Das", 0, 0], ["C03", "Zoë Park", 0, 0],
            ["C02", "Rao, Anil", 1400, 1], ["C01", "Ada Lin", 800, 2],
        ]
        self.assertTrue(all(self.flags("reconciliation", rows)))
        bad = rows[1:] + [rows[1]]
        for i in (2, 3):
            self.assertFalse(self.flags("reconciliation", bad)[i])
        for index, col, value, failed in [(0, 1, "changed", 4), (4, 2, 3000, 5),
                (5, 2, 1398, 6), (0, 3, "2.1", 7), (0, 2, "14.10", 8), (2, 3, 1, 9)]:
            changed = [r[:] for r in rows]
            changed[index][col] = value
            self.assertFalse(self.flags("reconciliation", changed)[failed])

    def test_scheduling(self):
        def assignments(choices):
            return [(f"S{i}", f"E{e}") for i, pair in enumerate(choices, start=1) for e in pair]
        choices = ["14", "35", "25", "34", "16", "26"]
        rows = assignments(choices)
        self.assertTrue(all(self.flags("scheduling", rows[::-1])))
        self.assertTrue(all(self.flags("scheduling", assignments(["14","35","26","34","16","25"]))))
        for invalid, criterion in [(rows[2:], 2), (rows + [("XX", "Q")], 3),
                (rows[1:], 4), (rows + [rows[0]], 5),
                (assignments(["16", *choices[1:]]), 6),
                (assignments(["24","35","25","24","16","26"]), 7),
                (assignments(["14","35","56","34","16","26"]), 8)]:
            flags = self.flags("scheduling", invalid)
            self.assertFalse(flags[criterion])
            self.assertFalse(flags[9])
        # Twelve assignments across six employees gives a lower bound of 24,
        # attained by both witnesses above. A third feasible schedule is less fair.
        self.assertEqual(self.flags("scheduling", assignments(["24", *choices[1:]])),
                         [True] * 9 + [False])
