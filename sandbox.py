"""Isolated Docker CLI with a quota-backed workspace and bounded, data-only export."""
import hashlib
import io
import json
import os
import re
import selectors
import subprocess
import tarfile
import time
import unicodedata
from pathlib import PurePosixPath

from config import IMAGE, Settings


class IsolationError(RuntimeError):
    pass


def docker(*args, data=None):
    try:
        proc = subprocess.run(["docker", *args], input=data, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise IsolationError("Docker is unavailable or unresponsive") from error
    if proc.returncode:
        raise IsolationError(f"Docker {args[0]} failed: {proc.stderr[:512].decode(errors='replace')}")
    return proc.stdout


def bounded(args, seconds, limit, *, truncate):
    """Drain both pipes concurrently, keeping at most limit bytes from each."""
    end = time.monotonic() + seconds
    buffers = [bytearray(), bytearray()]
    clipped = False
    expired = False
    with subprocess.Popen(["docker", *args], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            with selectors.DefaultSelector() as selector:
                for index, stream in enumerate((proc.stdout, proc.stderr)):
                    selector.register(stream, selectors.EVENT_READ, index)
                while selector.get_map():
                    remaining = end - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired("docker", seconds)
                    for event, _ in selector.select(remaining):
                        chunk = os.read(event.fd, 65536)
                        if not chunk:
                            selector.unregister(event.fileobj)
                            continue
                        buffer = buffers[event.data]
                        room = limit - len(buffer)
                        buffer.extend(chunk[:room])
                        if len(chunk) > room:
                            clipped = True
                            if not truncate:
                                raise IsolationError("Archive exceeds transfer limit")
                proc.wait(timeout=max(0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            expired = True
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
    return bytes(buffers[0]), bytes(buffers[1]), proc.returncode, expired, clipped


def unpack(raw, destination, budget):
    """Copy regular file bytes into a new private directory. Ignore archive metadata."""
    destination.mkdir(mode=0o700)
    rejected = []
    used = 0
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for index, item in enumerate(archive):
            path = PurePosixPath(item.name)
            if path == PurePosixPath(".") and item.isdir():
                continue
            if index > 1024 or len(path.parts) > 32:
                raise IsolationError("Archive entry limit exceeded")
            if path.is_absolute() or ".." in path.parts or not path.parts:
                raise IsolationError("Unsafe archive path")
            target = destination.joinpath(*path.parts)
            if any(len(p.encode("utf-8", "surrogateescape")) > 255 for p in path.parts):
                rejected.append(item.name[:256])
                continue
            key = unicodedata.normalize("NFD", path.as_posix()).casefold()
            if key in seen:
                raise IsolationError("Archive path collision")
            seen.add(key)
            if item.isdir():
                target.mkdir(mode=0o700, parents=True, exist_ok=True)
            elif item.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not item.sparse:
                used += item.size
                if used > budget:
                    raise IsolationError("Archive size limit exceeded")
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with target.open("xb") as out:
                    out.write(archive.extractfile(item).read())
            else:
                rejected.append(path.as_posix())
    return rejected


class Sandbox:
    def __init__(self, run_id, settings=None):
        if not re.fullmatch("[0-9a-f]{32}", run_id):
            raise ValueError("Invalid run ID")
        self.name = "language-trial-" + run_id
        self.volume = self.name + "-files"
        self.reader = self.name + "-reader"
        self.settings = settings or Settings()
        self.image_id = None
        self.frozen = False

    def exists(self):
        names = docker("ps", "-a", "--filter", f"name=^{self.name}$", "--format", "{{.Names}}")
        return self.name in names.decode().splitlines()

    def start(self, fixtures):
        s = self.settings
        self.image_id = docker("image", "inspect", "--format", "{{.Id}}", IMAGE).decode().strip()
        def tmpfs(path, size, mode):
            return f"{path}:rw,noexec,nosuid,nodev,size={size}m,nr_inodes=512,mode={mode},uid=65534,gid=65534"
        docker("volume", "create", "--driver", "local", "--opt", "type=tmpfs",
               "--opt", "device=tmpfs", "--opt",
               f"o=size={s.workspace_mib}m,nr_inodes=512,uid=65534,gid=65534,mode=0700,nosuid,nodev,noexec",
               self.volume)
        docker("create", "--name", self.name, "--network", "none", "--read-only",
               "--log-driver", "none", "--user", "65534:65534", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges", "--pids-limit", str(s.processes),
               "--memory", f"{s.memory_mib}m", "--memory-swap", f"{s.memory_mib}m",
               "--cpus", str(s.cpus), "--ipc", "none", "--no-healthcheck",
               "--mount", f"type=volume,src={self.volume},dst=/workspace,volume-nocopy",
               "--tmpfs", tmpfs("/tmp", s.temp_mib, "0700"),
               "--workdir", "/workspace", "--entrypoint", "/bin/sleep",
               self.image_id, str(s.trial_seconds + 120))
        info = json.loads(docker("inspect", self.name))[0]
        host = info["HostConfig"]
        allowed_env = {"PATH", "LANG", "GPG_KEY", "PYTHON_VERSION", "PYTHON_SHA256",
                       "PYTHON_PIP_VERSION", "PYTHON_SETUPTOOLS_VERSION"}
        secure = (host["NetworkMode"] == "none" and host["ReadonlyRootfs"]
                  and not host["Privileged"] and not host["PidMode"] and not host["Binds"]
                  and not host["Devices"] and host["CapDrop"] == ["ALL"]
                  and "no-new-privileges" in host["SecurityOpt"]
                  and host["Memory"] == s.memory_mib * 2**20
                  and host["PidsLimit"] == s.processes and host["NanoCpus"] == s.cpus * 10**9
                  and info["Config"]["User"] == "65534:65534"
                  and set(host["Tmpfs"]) == {"/tmp"}
                  and len(info["Mounts"]) == 1 and info["Mounts"][0]["Name"] == self.volume
                  and info["Mounts"][0]["Destination"] == "/workspace"
                  and all(v.split("=", 1)[0] in allowed_env for v in info["Config"]["Env"]))
        if not secure:
            raise IsolationError("Container inspection failed isolation preflight")
        docker("start", self.name)
        for name, data in fixtures.items():
            docker("exec", "-i", self.name, "sh", "-c", 'cat > "$1"', "seed", name, data=data)
            copied = docker("exec", self.name, "sha256sum", "--", name).split()[0]
            if copied.decode() != hashlib.sha256(data).hexdigest():
                raise IsolationError("Container fixture hash mismatch")

    def shell(self, command, seconds):
        out, err, code, expired, clipped = bounded(
            ["exec", self.name, "/bin/sh", "-c", command], seconds,
            self.settings.output_bytes, truncate=True)
        if expired:
            self.freeze()  # stop every descendant before accepting another action
        return dict(stdout=out.decode(errors="replace"), stderr=err.decode(errors="replace"),
                    exit_code=None if expired else code, timed_out=expired, truncated=clipped)

    def freeze(self):
        if not self.frozen:
            docker("pause", self.name)
            self.frozen = True

    def snapshot(self, destination):
        self.freeze()
        budget = self.settings.workspace_mib * 2**20
        raw, _, code, expired, _ = bounded(
            ["run", "--rm", "--name", self.reader, "--network", "none", "--read-only",
             "--log-driver", "none", "--user", "65534:65534", "--cap-drop", "ALL",
             "--security-opt", "no-new-privileges", "--memory", "96m", "--pids-limit", "16",
             "--cpus", "1", "--ipc", "none", "--workdir", "/",
             "--mount", f"type=volume,src={self.volume},dst=/workspace,readonly,volume-nocopy",
             "--entrypoint", "/bin/tar", self.image_id, "-C", "/workspace", "-cf", "-", "."],
            20, budget + 2**20, truncate=False)
        if code or expired:
            raise IsolationError("Could not export frozen workspace")
        self.remove()
        return unpack(raw, destination, budget)

    def remove(self):
        for name in (self.reader, self.name):
            names = docker("ps", "-a", "--filter", f"name=^{name}$", "--format", "{{.Names}}")
            if name in names.decode().splitlines():
                docker("rm", "-f", name)
        volumes = docker("volume", "ls", "--format", "{{.Name}}")
        if self.volume in volumes.decode().splitlines():
            docker("volume", "rm", self.volume)
        if self.exists():
            raise IsolationError("Container cleanup could not be confirmed")
