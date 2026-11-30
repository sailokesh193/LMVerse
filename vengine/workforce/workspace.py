"""Per-worker code workspaces: git repos the worker edits, with commands run in a bubblewrap sandbox.

Sandbox: no network, no view of the host's home directory or secrets, read-only system and Python,
read-write access to the one project directory only, private /tmp, CPU and memory limits, timeout.
If bubblewrap is unavailable, running commands is refused rather than run unsandboxed.
"""

from __future__ import annotations

import os
import resource
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ALLOWED = {"python", "python3", "pytest", "ls", "cat", "head", "tail", "grep", "wc", "find", "diff", "git"}
GIT_READONLY = {"status", "diff", "log", "show"}
OUT_CAP = 6000


def _python_binds() -> list[str]:
    """Bind the venv and every directory its interpreter symlinks through."""
    venv = Path(sys.prefix)
    binds = {str(venv)}
    p = venv / "bin" / "python"
    for _ in range(10):
        if not p.is_symlink():
            break
        target = Path(os.readlink(p))
        p = target if target.is_absolute() else (p.parent / target)
        binds.add(str(p.parent.parent))
    binds.add(str(Path(os.path.realpath(sys.executable)).parent.parent))
    return sorted(binds)


class Workspaces:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.bwrap = shutil.which("bwrap")

    def project(self, wid: str, name: str) -> Path:
        if not name or "/" in name or name.startswith("."):
            raise ValueError("bad project name")
        p = self.root / wid / name
        if not p.is_dir():
            raise FileNotFoundError(f"no project {name!r}; projects: {self.projects(wid)}")
        return p

    def projects(self, wid: str) -> list[str]:
        d = self.root / wid
        return sorted(x.name for x in d.iterdir() if x.is_dir()) if d.exists() else []

    def resolve(self, wid: str, project: str, rel: str) -> Path:
        base = self.project(wid, project).resolve()
        p = (base / rel).resolve()
        if p != base and base not in p.parents:
            raise PermissionError("path escapes the project")
        if ".git" in p.relative_to(base).parts:
            raise PermissionError(".git is not editable")
        return p

    def _git(self, cwd: Path, *args: str) -> str:
        r = subprocess.run(["git", "-c", "user.name=Coworker Studio", "-c", "user.email=worker@coworker.local",
                            "-c", "commit.gpgsign=false", *args], cwd=cwd, capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise RuntimeError(r.stderr.strip() or r.stdout.strip())
        return r.stdout

    def create(self, wid: str, name: str, files: dict[str, str]) -> Path:
        p = self.root / wid / name
        p.mkdir(parents=True, exist_ok=True)
        for rel, text in files.items():
            f = p / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        if not (p / ".git").exists():
            self._git(p, "init", "-q", "-b", "main")
        self._git(p, "add", "-A")
        self._git(p, "commit", "-q", "-m", "Initial project", "--allow-empty")
        return p

    def tree(self, wid: str, project: str) -> list[dict]:
        base = self.project(wid, project)
        out = []
        for f in sorted(base.rglob("*")):
            rel = f.relative_to(base)
            if f.is_file() and not any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                out.append({"path": str(rel), "bytes": f.stat().st_size})
        return out

    def read(self, wid: str, project: str, rel: str) -> str:
        p = self.resolve(wid, project, rel)
        if not p.is_file():
            raise FileNotFoundError(rel)
        return p.read_text(errors="replace")

    def write(self, wid: str, project: str, rel: str, content: str) -> str:
        if len(content) > 100_000:
            raise ValueError("file too large (100 KB max)")
        p = self.resolve(wid, project, rel)
        existed = p.exists()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return f"{'updated' if existed else 'created'} {rel} ({len(content.splitlines())} lines)"

    def diff(self, wid: str, project: str) -> str:
        base = self.project(wid, project)
        self._git(base, "add", "-A", "--intent-to-add")
        return self._git(base, "diff") or "(no changes)"

    def commit(self, wid: str, project: str, message: str) -> str:
        base = self.project(wid, project)
        self._git(base, "add", "-A")
        if not self._git(base, "status", "--porcelain").strip():
            return "nothing to commit"
        self._git(base, "commit", "-q", "-m", message[:500])
        return self._git(base, "log", "-1", "--stat", "--format=%h %s").strip()

    def log(self, wid: str, project: str, n: int = 20) -> list[dict]:
        out = self._git(self.project(wid, project), "log", f"-{n}", "--format=%h%x09%at%x09%s")
        return [dict(zip(("sha", "at", "subject"), line.split("\t", 2))) for line in out.splitlines() if line]

    def run(self, wid: str, project: str, command: str, timeout: int = 120, writable: bool = True) -> str:
        if not self.bwrap:
            raise RuntimeError("sandbox (bubblewrap) is not installed; refusing to run commands unsandboxed")
        argv = shlex.split(command)
        if not argv:
            raise ValueError("empty command")
        if argv[0] not in ALLOWED:
            raise PermissionError(f"command {argv[0]!r} not allowed; allowed: {sorted(ALLOWED)}")
        if argv[0] == "git" and (len(argv) < 2 or argv[1] not in GIT_READONLY):
            raise PermissionError("only read-only git commands (status, diff, log, show); use ws_commit to commit")
        py = str(Path(sys.prefix) / "bin" / "python")
        if argv[0] in ("python", "python3"):
            argv[0] = py
        elif argv[0] == "pytest":
            argv = [py, "-m", "pytest", "-p", "no:cacheprovider", *argv[1:]]
        base = self.project(wid, project)
        cmd = [self.bwrap, "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
               "--symlink", "usr/bin", "/bin", "--ro-bind-try", "/etc/alternatives", "/etc/alternatives"]
        for b in _python_binds():
            cmd += ["--ro-bind", b, b]
        cmd += ["--bind" if writable else "--ro-bind", str(base), "/work", "--tmpfs", "/tmp", "--dev", "/dev", "--proc", "/proc",
                "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
                "--setenv", "PATH", f"{sys.prefix}/bin:/usr/bin", "--setenv", "HOME", "/tmp",
                "--setenv", "PYTHONDONTWRITEBYTECODE", "1", "--setenv", "GIT_CONFIG_NOSYSTEM", "1",
                "--chdir", "/work", *argv]

        def limits():
            resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
            resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout))
            resource.setrlimit(resource.RLIMIT_FSIZE, (50 << 20, 50 << 20))

        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, preexec_fn=limits)
        except subprocess.TimeoutExpired:
            return f"exit=timeout after {timeout}s"
        out = (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip()
        if len(out) > OUT_CAP:
            out = out[: OUT_CAP // 3] + f"\n…[{len(out) - OUT_CAP} chars cut]…\n" + out[-2 * OUT_CAP // 3:]
        return f"exit={r.returncode}\n{out}"
