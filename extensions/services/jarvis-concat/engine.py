"""Runs Concat's own engine (its MCP mode, no window) in a locked box: no internet, no access to the home folder except
reading videos, music and Jarvis's incoming files, and writing only to ~/Videos/Jarvis/concat."""

import json
import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path

HOME = Path.home()
APPIMAGE = HOME / "Applications/Concat/Concat.AppImage"
DATA = HOME / "ods/data/jarvis-concat"
PROJECTS = Path(os.environ.get("JARVIS_CONCAT_PROJECTS", HOME / "Videos/Jarvis/concat"))
READ_ONLY = [HOME / "Videos", HOME / "Music/Jarvis"]


def app() -> Path:
    """Concat unpacked, because an AppImage can't mount itself inside the box. Redone when the AppImage is updated."""
    out = DATA / "app"
    stamp = out / "from"
    want = f"{APPIMAGE.stat().st_mtime_ns} {APPIMAGE.stat().st_size}"
    if not stamp.exists() or stamp.read_text() != want:
        tmp = DATA / "app.new"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        subprocess.run([str(APPIMAGE), "--appimage-extract"], cwd=tmp, check=True, stdout=subprocess.DEVNULL, timeout=120)
        (tmp / "from").write_text(want)
        shutil.rmtree(out, ignore_errors=True)
        tmp.rename(out)
    return out / "squashfs-root"


def box(command: list[str]) -> list[str]:
    a = ["bwrap", "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
         "--symlink", "usr/bin", "/bin", "--ro-bind", "/etc", "/etc", "--ro-bind", "/sys", "/sys", "--proc", "/proc",
         "--dev", "/dev", "--dev-bind-try", "/dev/dri", "/dev/dri", "--tmpfs", "/tmp", "--tmpfs", str(HOME)]
    for p in READ_ONLY:
        a += ["--ro-bind-try", str(p), str(p)]
    return a + ["--bind", str(PROJECTS), str(PROJECTS), "--ro-bind", str(app()), "/opt/concat", "--unshare-net",
                "--unshare-pid", "--die-with-parent", "--new-session", "--clearenv", "--setenv", "HOME", str(HOME),
                "--setenv", "PATH", "/usr/bin", "--setenv", "LANG", "C.UTF-8",
                "--setenv", "CONCAT_MCP_ROOTS", str(PROJECTS), *command]


class Engine:
    """One Concat, started for one job and ended after it, so it never keeps a project locked."""

    def __enter__(self):
        PROJECTS.mkdir(parents=True, exist_ok=True)
        self.p = subprocess.Popen(box(["/opt/concat/AppRun", "--mcp", "headless"]), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.q, self.n = queue.Queue(), 0
        threading.Thread(target=self._read, daemon=True).start()
        self._ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "jarvis-concat", "version": "1"}}, 30)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self

    def __exit__(self, *_):
        self.p.stdin.close()
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()

    def _read(self):
        for line in self.p.stdout:
            self.q.put(line)
        self.q.put(None)

    def _send(self, o):
        self.p.stdin.write(json.dumps(o) + "\n")
        self.p.stdin.flush()

    def _ask(self, method, params, timeout):
        self.n += 1
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            try:
                line = self.q.get(timeout=timeout)
            except queue.Empty:
                raise RuntimeError("Concat didn't answer in time.")
            if line is None:
                raise RuntimeError("Concat stopped unexpectedly.")
            r = json.loads(line)
            if r.get("id") == self.n:
                if "error" in r:
                    raise RuntimeError(r["error"].get("message", "Concat refused that."))
                return r["result"]

    def call(self, tool, timeout=120, **args):
        r = self._ask("tools/call", {"name": tool, "arguments": args}, timeout)
        if r.get("isError"):
            raise RuntimeError(" ".join(c.get("text", "") for c in r.get("content", []))[:500])
        return r.get("structuredContent") or {}
