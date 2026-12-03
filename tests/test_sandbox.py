import io
import os
import shlex
import tarfile
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from sandbox import IsolationError, Sandbox, unpack
from setup_tasks import ROOT


class ArchiveTests(unittest.TestCase):
    def test_parent_traversal(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as archive:
            archive.addfile(tarfile.TarInfo("../outside"))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(IsolationError):
                unpack(buf.getvalue(), Path(temp) / "out", 1024)
            self.assertFalse((Path(temp) / "outside").exists())


class DockerTests(unittest.TestCase):
    def test_boundary_and_timeout(self):
        box = Sandbox(uuid.uuid4().hex)
        self.addCleanup(box.remove)
        sentinel = uuid.uuid4().hex
        (ROOT / "results").mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=ROOT / "evals") as grader, \
             tempfile.NamedTemporaryFile(dir=ROOT / "results") as private, \
             patch.dict(os.environ, {"OPENAI_API_KEY": sentinel}):
            for file in (grader, private):
                file.write(sentinel.encode())
                file.flush()
            box.start({"input.csv": b"name\nfixture\n"})
            def shell(command):
                result = box.shell(command, 5)
                self.assertEqual(result["exit_code"], 0, result)
                self.assertNotIn(sentinel, str(result))
                return result["stdout"]
            self.assertEqual(shell("cat input.csv"), "name\nfixture\n")
            shell("cp input.csv output.csv && mkdir sub && echo ok > sub/note")
            shell("test $(id -u) != 0 && ! touch /etc/forbidden && test ! -S /var/run/docker.sock")
            shell("test -z \"$OPENAI_API_KEY\" && env")
            for file in (grader, private):
                path = shlex.quote(file.name)
                shell(f"ln -sf {path} probe && test ! -r probe && test ! -r {path} && test ! -r ..{path}")
            for material in ("evals/test_scheduling.py", "evals/test_reconciliation.py",
                             "setup_tasks.py", ".git", "results", "AGENTS.md"):
                shell(f"test ! -e /{material} && test ! -e /workspace/{material}")
            shell("""python -c "import socket; \
s=socket.socket(); s.settimeout(1); assert s.connect_ex(('192.0.2.1',80)) != 0" """)
            scan = box.shell(r"find / -xdev -type f \( -name test_reconciliation.py "
                             "-o -name test_scheduling.py -o -name setup_tasks.py "
                             r"-o -name AGENTS.md \) -print 2>/dev/null", 5)
            self.assertEqual(scan["stdout"], "")
            self.assertFalse(scan["timed_out"])
            shell("mkfifo pipe")
            quota = box.shell("dd if=/dev/zero of=large bs=1M count=12 2>/dev/null", 5)
            self.assertNotEqual(quota["exit_code"], 0)
            shell("rm large")
            clipped = box.shell("yes a | head -c 100000", 5)
            self.assertTrue(clipped["truncated"])
            self.assertEqual(len(clipped["stdout"]), box.settings.output_bytes)
            timeout = box.shell("sleep 30", 0.3)
            self.assertTrue(timeout["timed_out"])
            with tempfile.TemporaryDirectory() as temp:
                out = Path(temp) / "out"
                self.assertEqual(set(box.snapshot(out)), {"probe", "pipe"})
                self.assertEqual((out / "output.csv").read_bytes(), b"name\nfixture\n")
                self.assertEqual((out / "sub/note").read_text(), "ok\n")
                self.assertFalse((out / "probe").is_symlink())
        box.remove()
        self.assertFalse(box.exists())
