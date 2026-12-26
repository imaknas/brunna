"""A v0.7 instance with the names from before the rename, in a fake HOME, for the migrate-names tests
(docs/design/rename-migrate.md, "Release"): a checkout (a git repo of this tree) with its origin, the instance at its old
name with hub.json, the bus and evals folders at theirs, the old venv; projects (one plain with a linked worktree, one
sandboxed, one fenced off its git dir where the system can fence), each with its platform folders and refs in the old
spelling; open letters and an owner task; the scheduler's state; units written by the platform's own renderers (a
service, an interval job: a timer pair on systemd) plus one of the old spelling; links into the moved folders; a rules
file importing from the instance; a coding agent's records of the checkout; the config repo with its hooks path.

Built once per test class at a fixed path (paths are absolute everywhere), kept as a pristine copy and put back before
each scenario.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import names  # noqa: E402

OLD, NEW = names.old("product"), names.new("product")
SITE = sysconfig.get_paths()["purelib"]
BASE_PY = getattr(sys, "_base_executable", sys.executable)

STUB_SETUP = """#!/bin/sh
# the tests' stand-in for setup-python: a venv of the base interpreter that sees the real one's packages
set -eu
_py_env="${%(old)s:-${%(new)s:-}}"
dir="$(dirname "$(dirname "$_py_env")")"
if [ "${1:-}" = "--check" ]; then exec "$dir/bin/python3" -c "import yaml"; fi
"$MIGRATE_TEST_BASE_PY" -m venv --without-pip "$dir"
sp="$("$dir/bin/python3" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
echo "$MIGRATE_TEST_SITE" > "$sp/real.pth"
"""


def run(argv, env, cwd=None, check=True, stdin=None, timeout=300):
    r = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout, stdin=stdin)
    if check and r.returncode != 0:
        raise AssertionError(f"{argv} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
    return r


def make_venv(folder: pathlib.Path) -> None:
    subprocess.run([BASE_PY, "-m", "venv", "--without-pip", str(folder)], check=True, capture_output=True)
    sp = subprocess.run([str(folder / "bin" / "python3"), "-c",
                         "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                        check=True, capture_output=True, text=True).stdout.strip()
    pathlib.Path(sp, "real.pth").write_text(SITE + "\n")


def with_terminal(argv, env, cwd, answers="y", timeout=600):
    """argv with a terminal on stdin that answers every question with `answers`, or, given a list, the first questions
    with its items in order and every later one with y; (returncode, stdout+stderr)."""
    import pty
    master, slave = pty.openpty()
    first = list(answers) if isinstance(answers, list) else []
    rest = "y" if first else answers
    os.write(master, "".join(a + "\n" for a in first + [rest] * (40 - len(first))).encode())
    p = subprocess.Popen(argv, env=env, cwd=cwd, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    os.close(slave)
    stop = threading.Event()

    def drain():
        while not stop.is_set():
            try:
                if not os.read(master, 4096):
                    break
            except OSError:
                break
    t = threading.Thread(target=drain, daemon=True)
    t.start()
    try:
        out, _ = p.communicate(timeout=timeout)
    finally:
        stop.set()
        os.close(master)
    return p.returncode, out.decode(errors="replace")


class Instance:
    def __init__(self, base: pathlib.Path):
        self.base = base
        self.home = base / "home"
        self.pristine = base / "pristine"
        self.hub = self.home / OLD
        self.inst = self.home / f".{OLD}"
        self.cfg = self.inst / "config"
        self.ws = self.home / "workspace"
        self.origin = self.home / "git-origin" / f"{OLD}.git"
        self.bus = self.home / ".local" / "state" / f"{OLD}-bus"
        self.evals = self.home / ".local" / "state" / f"{OLD}-evals"
        self.venv = self.home / ".local" / "share" / names.old("share_dir") / "python"
        self.fenced = sys.platform == "darwin" and self._can_sandbox()
        self.sandboxed = self._can_sandbox()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("GIT_", "AGENT_HUB", "AGENTHUB", names.ENV_NEW, "NVM_", "CLAUDE", "CODEX"))
               and k not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME")}
        self.env = {**env, "HOME": str(self.home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                    "GIT_COMMITTER_EMAIL": "t@t", "MIGRATE_TEST_SITE": SITE, "MIGRATE_TEST_BASE_PY": BASE_PY,
                    names.env_names("LANG_UI")[1]: "en", "TMPDIR": str(base / "tmp")}

    @staticmethod
    def _can_sandbox() -> bool:
        import isolation
        return isolation.can_sandbox() is None

    def brunna(self, *args, cwd=None, check=True, env=None):
        return run([str(self.hub / "bin" / "brunna"), *args], {**self.env, **(env or {})}, cwd=cwd or self.home,
                   check=check)

    def git(self, cwd, *args):
        return run(["git", "-C", str(cwd), *args], self.env)

    # ---------- building ----------

    def build(self) -> None:
        (self.base / "tmp").mkdir(parents=True)
        self.home.mkdir()
        self._checkout()
        make_venv(self.venv)
        self.brunna("init", "--yes", "--no-launchd", "--owner", "Alex", "--timezone", "UTC", "--llm", "none",
                    "--workspace", str(self.ws), "--home", f"~/.{OLD}")
        self._old_settings()
        self._projects()
        self.brunna("config", "apply", env={names.env_names("UNITS_WRITE_ONLY")[1]: "1"})
        self.brunna("init", "--scheduler-only", env={names.env_names("UNITS_WRITE_ONLY")[1]: "1"})
        self._old_unit()
        self._letters()
        self._links_and_records()
        state = self.hub / ".state" / "scheduler-last-run.json"
        state.write_text(json.dumps({"brunna/todo": "2026-12-08T03:00:00+00:00"}) + "\n")
        shutil.copytree(self.home, self.pristine / "home", symlinks=True)

    def restore(self) -> None:
        shutil.rmtree(self.home, ignore_errors=True)
        shutil.copytree(self.pristine / "home", self.home, symlinks=True)
        shutil.rmtree(self.base / "tmp", ignore_errors=True)
        (self.base / "tmp").mkdir()

    def _checkout(self) -> None:
        h = self.hub
        for d in ("bin", "contracts", "templates", "modules", "launchd", "capabilities", "githooks", "locales",
                  "integrations", "docs"):
            if (ROOT / d).is_dir():
                shutil.copytree(ROOT / d, h / d, ignore=shutil.ignore_patterns("__pycache__"), symlinks=True)
        (h / "projects").mkdir()
        shutil.copy(names.resolve(ROOT / "projects", "project", "{}.yaml"), h / "projects")
        for f in (".gitignore", "brunna.example.json", "cliff.toml", "ruff.toml"):
            if (ROOT / f).exists():
                shutil.copy(ROOT / f, h / f)
        (h / "bin" / "setup-python").write_text(STUB_SETUP % {"old": names.env_names("PYTHON")[0],
                                                                "new": names.env_names("PYTHON")[1]})
        os.chmod(h / "bin" / "setup-python", 0o755)
        self.git(self.home, "init", "-q", "-b", "main", str(h))
        self.git(h, "config", "maintenance.auto", "false")   # no upkeep in the background while the folder is removed
        self.git(h, "add", "-A")
        self.git(h, "commit", "-q", "-m", "v0.7")
        self.origin.parent.mkdir(parents=True)
        self.git(self.home, "clone", "-q", "--bare", "--no-local", str(h), str(self.origin))
        self.git(h, "remote", "add", "origin", str(self.origin))
        self.git(h, "fetch", "-q", "origin")
        # a linked worktree of the hub, with its own platform folder
        wt = h / ".worktrees" / "side"
        self.git(h, "worktree", "add", "-q", "-b", "side", str(wt))
        (h / ".git" / "worktrees" / "side" / OLD).mkdir()
        (h / ".git" / "worktrees" / "side" / OLD / "note").write_text("x\n")

    def _old_settings(self) -> None:
        new_f, old_f = self.cfg / names.new("config_file"), self.cfg / names.old("config_file")
        doc = json.loads(new_f.read_text())
        doc["bus_dir"] = f"~/.local/state/{OLD}-bus"
        doc["evals_dir"] = f"~/.local/state/{OLD}-evals"
        old_f.write_text(json.dumps(doc, indent=2) + "\n")
        new_f.unlink()
        self.git(self.cfg, "add", "-A")
        self.git(self.cfg, "commit", "-q", "--no-verify", "-m", "the settings by their old name")
        newbus = self.home / ".local" / "state" / f"{NEW}-bus"
        if newbus.is_dir():
            os.rename(newbus, self.bus)
        self.bus.mkdir(parents=True, exist_ok=True)
        self.evals.mkdir(parents=True, exist_ok=True)
        (self.evals / "case.json").write_text("{}\n")

    def _project(self, name: str, enforce: dict | None, worktree: bool = False, spelling: str = OLD,
                 ws_folder: str | None = OLD) -> None:
        """spelling: the per-repo folder's and refs' spelling (NEW: a project already on the new names before the
        migration, as most are on a v0.7 instance); ws_folder: the workspace-level folder's (None: none)."""
        ws = self.ws / name
        ws.mkdir(parents=True)
        self.git(self.home, "init", "-q", "-b", "main", str(ws))
        (ws / "README").write_text(name + "\n")
        self.git(ws, "add", "README")
        self.git(ws, "commit", "-q", "-m", "first")
        sha = self.git(ws, "rev-parse", "HEAD").stdout.strip()
        g = ws / ".git"
        (g / spelling).mkdir()
        (g / spelling / "state.json").write_text("{}\n")
        (g / "refs" / spelling).mkdir(parents=True)
        (g / "refs" / spelling / "base").write_text(sha + "\n")
        if ws_folder:
            (ws / f".{ws_folder}" / "outbox").mkdir(parents=True)
            (ws / f".{ws_folder}" / "outbox" / "note.json").write_text("{}\n")
            with open(g / "info" / "exclude", "a") as f:
                f.write(f".{ws_folder}/\n")
        if worktree:
            wt = self.ws / f"{name}-wt"
            self.git(ws, "worktree", "add", "-q", "-b", "wt", str(wt))
            (g / "worktrees" / wt.name / OLD).mkdir()
            (g / "worktrees" / wt.name / OLD / "x").write_text("x\n")
            (wt / f".{OLD}").mkdir()
            (wt / f".{OLD}" / "y").write_text("y\n")
        doc = {"v": 1, "name": name, "paths": {"workspace": str(ws)}}
        if enforce:
            doc["enforce"] = enforce
        if name == "alpha":
            doc["services"] = [{"name": "web", "run": "sleep 1000", "keepalive": True},
                               {"name": "tick", "run": "true", "interval_s": 600}]
        import yaml
        (self.cfg / "projects" / f"{name}.yaml").write_text(yaml.safe_dump(doc, sort_keys=False))

    def _projects(self) -> None:
        self._project("alpha", None, worktree=True)
        self._project("beta", {"sandbox": True} if self.sandboxed else None)
        # already on the new names before the migration: nothing of it moves, and a rollback leaves it so
        self._project("delta", None, spelling=NEW, ws_folder=NEW)
        if self.fenced:
            # its live workspace folder is the new spelling's since the switch (policy.platform_dir)
            self._project("gamma", {"sandbox": True, "git": "platform"}, ws_folder=NEW)
        # a rules file importing from the instance: the owner's line, outside the platform's block
        (self.ws / "alpha" / "CLAUDE.local.md").write_text(f"@~/.{OLD}/config/AGENTS.local.md\n")
        (self.cfg / "AGENTS.local.md").write_text("facts\n")
        self.git(self.cfg, "add", "-A")
        self.git(self.cfg, "commit", "-q", "--no-verify", "-m", "projects")

    def _old_unit(self) -> None:
        """A scheduler unit of the old spelling, naming the old checkout (an instance from before the switch), in place
        of the current spelling's: the render writes that one first (never loaded until the start)."""
        for f in (self.home / "Library" / "LaunchAgents", self.home / ".config" / "systemd" / "user"):
            for x in f.glob(names.unit_label(names.CORE_UNITS[0]) + ".*") if f.is_dir() else []:
                x.unlink()
        label = names.unit_label(names.CORE_UNITS[0], names.old("unit"))
        if sys.platform == "darwin":
            import plistlib
            d = self.home / "Library" / "LaunchAgents"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{label}.plist").write_bytes(plistlib.dumps({
                "Label": label, "ProgramArguments": [str(self.venv / "bin" / "python3"),
                                                     str(self.hub / "bin" / "scheduler.py")], "StartInterval": 900}))
        else:
            d = self.home / ".config" / "systemd" / "user"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{label}.service").write_text(
                f"[Service]\nExecStart={self.venv}/bin/python3 {self.hub}/bin/scheduler.py\n")
            (d / f"{label}.timer").write_text("[Timer]\nOnUnitActiveSec=900\n")

    def _letters(self) -> None:
        self.brunna("send", "--to", "beta", "--type", "request", "--text", "a letter before the move",
                    cwd=self.ws / "alpha")
        self.brunna("send", "--to", "owner", "--type", "task", "--text", "an owner task before the move",
                    cwd=self.ws / "alpha")

    def _links_and_records(self) -> None:
        logs = self.hub / ".logs"
        logs.mkdir(exist_ok=True)
        if not os.path.lexists(logs / "hubbus.log"):
            os.symlink(self.bus / "hubbus.log", logs / "hubbus.log")
        status = self.hub / ".state" / "status"
        status.mkdir(parents=True, exist_ok=True)
        (self.inst / "data" / "reflect").mkdir(parents=True, exist_ok=True)
        os.symlink(self.inst / "data" / "reflect", status / "reflect")
        rec = self.home / ".claude" / "projects" / ("-" + str(self.hub).strip("/").replace("/", "-").replace(".", "-"))
        rec.mkdir(parents=True)
        (rec / "s.jsonl").write_text("{}\n")
        (self.home / ".claude.json").write_text(json.dumps({"projects": {str(self.hub): {"trusted": True}}}) + "\n")
        # the platform's mod installed from the hub's checkout as a folder marketplace (a user-level file)
        (self.home / ".claude" / "plugins").mkdir(parents=True)
        (self.home / ".claude" / "plugins" / "known_marketplaces.json").write_text(json.dumps(
            {"hub": {"source": {"source": "directory", "path": str(self.hub)}, "installLocation": str(self.hub)}},
            indent=2) + "\n")
        # a linked worktree of the hub reaching into the main checkout by links (as worktree-memory.sh makes them)
        (self.hub / ".agent-memory").mkdir()
        (self.hub / ".agent-memory" / "STATE.md").write_text("state\n")
        side = self.hub / ".worktrees" / "side"
        os.symlink(self.hub / ".agent-memory", side / ".agent-memory")
        (self.hub / "CLAUDE.local.md").write_text("local\n")
        os.symlink(self.hub / "CLAUDE.local.md", side / "CLAUDE.local.md")

    # ---------- running the command ----------

    def migrate(self, *flags, stop_at: str | None = None, answers: str | list = "y"):
        env = dict(self.env)
        if stop_at:
            env[names.env_names("MIGRATE_STOP_AT")[1]] = stop_at
        wrapper = self.hub / "bin" / "brunna"
        if not wrapper.exists():
            wrapper = self.home / NEW / "bin" / "brunna"
        return with_terminal([str(wrapper), "migrate-names", *flags], env, cwd=str(self.home), answers=answers)


def new_base() -> pathlib.Path:
    return pathlib.Path(tempfile.mkdtemp(prefix="migrate-")).resolve()
