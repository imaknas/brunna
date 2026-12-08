#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""brunna migrate-names: an instance from before the rename moved to the new names, with everything stopped
(docs/design/rename-migrate.md). Owner-run, from a plain terminal.

  brunna migrate-names              the dry run: the plan, every place that still names an old path and what happens to
                                    it, and what refuses; changes nothing
  brunna migrate-names --apply      stop, move, re-render, start, verify (asks first whether the checkout and its origin
                                    move, and each change to your own files)
  brunna migrate-names --resume     go on from where an interrupted run stopped
  brunna migrate-names --rollback   put everything back where it was, from wherever it stopped
  brunna migrate-names --verify     the inventory again, at the new places: nothing but history may be left
  brunna migrate-names --finish     after a verified migration (a week, say): remove the links and the old venv

The steps (each journalled in migrate_paths.journal_path(), outside every folder that moves, with the old value of what
it changed): stop, repos, bus, evals, settings, instance, checkout, origin, venv (this process), then render, start,
verify (a fresh process on the new checkout and venv, which this one execs). bin/agenthub calls migrate_paths.boot
before it imports hubconf, so --resume and --rollback find the way to the instance and the checkout whatever a crash
left, and run on the right venv.

Units are stopped and started through Units: launchctl or systemctl when HOME is the account's, else (a test's HOME)
only recorded in the user state folder, never the account's units.
"""
from __future__ import annotations

import fcntl
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import migrate_paths as mp  # noqa: E402
import names  # noqa: E402
import names_inventory as inv  # noqa: E402
# every platform module the run needs, imported now: a step renames the running checkout away from under this process
# (an interrupted --rollback run again, the checkout's own step), after which nothing more can be imported from it
import crash_points  # noqa: E402
import owner_terminal  # noqa: E402
import project_git  # noqa: E402
import repo_names  # noqa: E402
import runtime_ports  # noqa: E402
import scheduler  # noqa: E402
import upgrade  # noqa: E402

_ = i18n.domain(__file__)

STEPS = ("stop", "repos", "bus", "evals", "settings", "instance", "checkout", "origin", "venv", "render", "start",
         "verify")
FIRST_PROCESS = STEPS[:STEPS.index("venv") + 1]
# what would put the instance, the checkout or the state elsewhere than the plan says (the venv's, PYTHON, is the
# migration's own pin)
PATH_OVERRIDES = ("ROOT", "HOME", "CONFIG", "STATE", "EVALS")
LOCK_WAIT_S = 600
DETACHED_WAIT_S = 900
TICK_WAIT_S = 1200
UNIT_CMD_TIMEOUT_S = 120   # one service manager command (a bootout waits for its job to end)
OK, REFUSED, FAILED, STOPPED = 0, 1, 2, 75


class Refuse(Exception):
    pass


def say(text: str) -> None:
    print(text, flush=True)


def ask(question: str) -> bool:
    """A yes from the owner at a terminal; no terminal is a no, and said."""
    if not sys.stdin.isatty():
        say(_("  (no terminal to ask in: taken as no) {question}", question=question))
        return False
    try:
        return input(_("{question} [y/N] ", question=question)).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def stop_point(point: str) -> None:
    """A test's interruption (MIGRATE_STOP_AT), honoured only under a HOME that isn't the account's."""
    if names.env("MIGRATE_STOP_AT") == point and not hubconf.home_is_the_accounts():
        say(f"migrate-names: stopped at {point} (test)")
        sys.stdout.flush()
        os._exit(STOPPED)


FAULT_VARS = ("MIGRATE_STOP_AT", "MIGRATE_CRASH_AT", "MIGRATE_CRASH_LOG")


def arm_crash_points() -> None:
    """A test's crash at every step that writes (crash_points): the journal's saves, the calls of the platform's own
    command and of the tools' (a commit, sync-local-setup, an MCP registration), and every file write, rename, removal
    and link."""
    g = globals()
    crash_points.arm([(g, "save", "save"), (g, "_hub", "hub"), (g, "_child", "child")])
    crash_points.arm_files()


# ---------- the journal ----------

def journal() -> dict:
    j = mp.read_journal()
    if j is None:
        raise Refuse(_("no migration has begun ({journal} isn't there)", journal=mp.journal_path()))
    return j


def save(j: dict) -> None:
    if RUN_FD is not None:
        j["run_fd"] = RUN_FD
    mp.write_atomic(mp.journal_path(), json.dumps(j, indent=1) + "\n", mode=0o600)


# ---------- one run at a time ----------

RUN_FD: int | None = None   # this process's fd of the run lock (taken, or handed across the exec)


def run_lock_path() -> pathlib.Path:
    return mp.user_state_dir() / "migrate-names.lock"


def take_run_lock(j: dict | None) -> int:
    """The run lock: an exclusive flock every writing mode holds for its whole run, two runs never at once. The fd the
    journal names is taken over when in this process it is that file (handed across the exec, as the scheduler's
    lock is); otherwise the file is opened and locked here, and a lock held elsewhere is a refusal."""
    global RUN_FD
    f = run_lock_path()
    fd = (j or {}).get("run_fd")
    if isinstance(fd, int):
        try:
            if os.fstat(fd).st_ino == os.stat(f).st_ino:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                RUN_FD = fd
                return fd
        except OSError:
            pass
    f.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(f, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise Refuse(_("another {cli} migrate-names runs now: wait for it to end", cli=names.current("cli"))) from None
    RUN_FD = fd
    return fd


def mark_done(j: dict, step: str) -> None:
    if step not in j["done"]:
        j["done"].append(step)
    j.pop("doing", None)
    j.pop("sub", None)
    save(j)


def begin(j: dict, step: str) -> None:
    j["doing"] = step
    save(j)
    # the maintenance mark held for as long as the run goes on: the watchdog says "left half-done" only once it ends
    write_mark()


def undoing(j: dict, what: str) -> None:
    """An undo of the rollback's, journalled before it acts: from then on the layout is no longer the forward run's,
    and the platform isn't started again on it until the rollback is through."""
    if what not in (j.setdefault("rollback_undone", [])):
        j["rollback_undone"].append(what)
    save(j)
    write_mark()


def layout_runs(j: dict) -> bool:
    """The units may run on the layout as it is: no step of the forward run left half-done (a folder moved but its
    settings not yet, say) and nothing undone by a rollback yet."""
    return j.get("doing") in (None, "stop") and not j.get("rollback_undone")


# ---------- units ----------

class Units:
    """The platform's units: listed from the unit folder; stopped and started through the service manager, or, under a
    HOME that isn't the account's, only recorded (never the account's real units)."""

    def __init__(self):
        self.sim = not hubconf.home_is_the_accounts()
        self.kind = "systemd" if sys.platform != "darwin" else "launchd"
        self.record = mp.user_state_dir() / "units-simulated.json"
        if self.sim and not self.record.exists():
            # as a service manager has them when the migration first looks: every unit file there then is loaded; one
            # written later (the write-only render's) isn't, until it is started
            labels = {label for label, _f in inv.unit_files(hubconf.STATE)}
            mp.write_atomic(self.record, json.dumps({x: "started" for x in sorted(labels)}, indent=1,
                                                    sort_keys=True) + "\n")

    def watchdog(self) -> set[str]:
        return {names.unit_label(names.CORE_UNITS[1], s) for s in names.all("unit")}

    def platform(self) -> list[str]:
        """The labels of the platform's unit files now in the unit folder (each label once)."""
        rec = inv.recorded_units(hubconf.STATE)
        return sorted({label for label, _f in inv.unit_files(hubconf.STATE) if inv.platform_label(label, rec)})

    def _sim(self, label: str, state: str) -> None:
        try:
            doc = json.loads(self.record.read_text())
        except (OSError, ValueError):
            doc = {}
        doc[label] = state
        mp.write_atomic(self.record, json.dumps(doc, indent=1, sort_keys=True) + "\n")

    def states(self) -> dict:
        try:
            return json.loads(self.record.read_text())
        except (OSError, ValueError):
            return {}

    def _run(self, *cmd: str) -> subprocess.CompletedProcess:
        """The service manager's command; one that can't be run or doesn't answer in time is returncode -1 with why."""
        try:
            return subprocess.run(list(cmd), capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"},
                                  timeout=UNIT_CMD_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as e:
            return subprocess.CompletedProcess(list(cmd), -1, "", str(e)[:200])

    def _files(self, label: str) -> list[str]:
        d = inv.unit_folder()
        return [f.name for f in (d / f"{label}.timer", d / f"{label}.service") if f.exists()]

    def stop(self, label: str) -> None:
        """Disabled and stopped. Raises Refuse when the service manager can't be run or doesn't answer in time: the
        unit may still be running, and nothing goes on as if it were stopped."""
        if self.sim:
            return self._sim(label, "stopped")
        if self.kind == "launchd":
            dom = f"gui/{os.getuid()}"
            cmds = [("launchctl", "disable", f"{dom}/{label}"), ("launchctl", "bootout", f"{dom}/{label}")]
        else:
            cmds = [c for name in self._files(label)
                    for c in (("systemctl", "--user", "disable", "--", name), ("systemctl", "--user", "stop", "--", name))]
        for cmd in cmds:
            if (r := self._run(*cmd)).returncode == -1:
                raise Refuse(_("{label}: the service manager didn't answer ({error}); nothing more is done until it "
                               "does", label=label, error=r.stderr or "-"))

    def start(self, label: str) -> str | None:
        """None when started, else what the manager said."""
        if self.sim:
            self._sim(label, "started")
            return None
        if self.kind == "launchd":
            dom = f"gui/{os.getuid()}"
            self._run("launchctl", "enable", f"{dom}/{label}")
            r = self._run("launchctl", "bootstrap", dom, str(inv.unit_folder() / f"{label}.plist"))
            return None if r.returncode in (0, 37) else (r.stderr.strip() or f"exit {r.returncode}")[:200]
        self._run("systemctl", "--user", "daemon-reload")
        files = self._files(label)
        name = next((f for f in files if f.endswith(".timer")), files[0] if files else f"{label}.service")
        r = self._run("systemctl", "--user", "enable", "--now", "--", name)
        return None if r.returncode == 0 else (r.stderr.strip() or f"exit {r.returncode}")[:200]

    def loaded(self, label: str) -> bool | None:
        """The manager has the unit loaded and enabled, not failed (what a start that worked leaves); None when the
        manager can't be run or doesn't answer in time (never read as "not loaded")."""
        if self.sim:
            return self.states().get(label) == "started"
        if self.kind == "launchd":
            rc = self._run("launchctl", "print", f"gui/{os.getuid()}/{label}").returncode
            return None if rc == -1 else rc == 0
        files = self._files(label)
        name = next((f for f in files if f.endswith(".timer")), files[0] if files else f"{label}.service")
        r = self._run("systemctl", "--user", "show", "-p", "ActiveState", "-p", "UnitFileState", "--", name)
        if r.returncode == -1:
            return None
        said = dict(x.split("=", 1) for x in r.stdout.splitlines() if "=" in x)
        return r.returncode == 0 and said.get("UnitFileState") == "enabled" and said.get("ActiveState") != "failed"

    def pids(self) -> set[int]:
        """The processes the service manager runs now for the platform's units (each unit's main process; under
        systemd, every one in its cgroup). None simulated, and none at all when the manager can't be run or doesn't
        answer for any unit: then nothing is spared, and the preflight counts every process as running."""
        if self.sim:
            return set()
        import re
        out: set[int] = set()
        for label in self.platform():
            if self.kind == "launchd":
                r = self._run("launchctl", "print", f"gui/{os.getuid()}/{label}")
                if r.returncode == -1:
                    return set()   # the manager can't say: nothing spared, the preflight counts every process
                out |= {int(m) for m in re.findall(r"^\s*pid = (\d+)\s*$", r.stdout, re.M)}
                continue
            for name in self._files(label):
                r = self._run("systemctl", "--user", "show", "-p", "MainPID", "-p", "ControlGroup", "--", name)
                if r.returncode == -1:
                    return set()
                said = dict(x.split("=", 1) for x in r.stdout.splitlines() if "=" in x)
                if said.get("MainPID", "0").isdigit() and int(said.get("MainPID", "0")) > 0:
                    out.add(int(said["MainPID"]))
                if (cg := said.get("ControlGroup")):
                    try:
                        out |= {int(x) for x in pathlib.Path("/sys/fs/cgroup", cg.lstrip("/"), "cgroup.procs")
                                .read_text().split()}
                    except (OSError, ValueError):
                        pass
        return out

    def remove(self, label: str) -> None:
        self.stop(label)
        for name in [f"{label}.plist", *self._files(label)]:
            (inv.unit_folder() / name).unlink(missing_ok=True)


# ---------- processes ----------

def other_spelling(label: str) -> bool:
    """A unit of the platform's under the unit spelling this release doesn't write (removed in step 4, never started)."""
    o = names.old("unit")
    return o != names.current("unit") and label.startswith((o + "-", o + "."))


def _ancestors() -> set[int]:
    out, pid = {os.getpid()}, os.getpid()
    table = _ps()
    while pid in table and table[pid][0] not in out and pid > 1:
        pid = table[pid][0]
        out.add(pid)
    return out


def _ps() -> dict[int, tuple[int, str]]:
    """pid -> (parent, command line) of every process. Raises Refuse when it can't be listed: a listing without this
    very process is no listing ("nothing runs" is decided from it)."""
    try:
        r = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refuse(_("the processes can't be listed: {error}", error=e)) from None
    out = {}
    for line in r.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            out[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) > 2 else "")
    if os.getpid() not in out:
        raise Refuse(_("the processes can't be listed: {error}", error=(r.stderr or "").strip()[:200] or "ps"))
    return out


def _open_files() -> list[tuple[int, str]] | None:
    """(pid, path) of every open file: lsof, else /proc. None when it can't be found out."""
    lsof = shutil.which("lsof") or shutil.which("lsof", path="/usr/sbin:/sbin")
    if lsof:
        try:
            r = subprocess.run([lsof, "-n", "-P", "-Fpn"], capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return None
        out, pid = [], 0
        for line in r.stdout.decode(errors="surrogateescape").split("\n"):
            if line[:1] == "p" and line[1:].isdigit():
                pid = int(line[1:])
            elif line[:1] == "n" and line[1:2] == "/":
                out.append((pid, line[1:]))
        return out
    proc = pathlib.Path("/proc")
    if not proc.is_dir():
        return None
    out = []
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            for fd in (d / "fd").iterdir():
                try:
                    out.append((int(d.name), os.readlink(fd)))
                except OSError:
                    pass
        except OSError:
            pass
    return out


def _under(path: str, roots: list[str]) -> bool:
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def watched_roots(plan: dict) -> list[str]:
    """The folders no process may work in: every one that moves (at its old and new place), the workspaces, and the
    platform's own (services_root, memory_copies, git_origin)."""
    out = []
    for _k, old, new in inv.moving(plan):
        out += [old, new, os.path.realpath(old)]
    out += [p["workspace"] for p in plan.get("projects") or []]
    for key in ("services_root", "memory_copies", "git_origin"):
        if (d := hubconf.p(key)):
            out.append(str(d))
    out.append(plan["checkout"]["old"])
    return sorted({r for r in out if r})


def still_running(plan: dict, spare=()) -> list[str]:
    """What still runs that the move would pull the floor from under: a process working in, running from or holding a
    file open in a watched folder; a run the scheduler recorded. Raises Refuse when it can't be found out.
    spare: processes left out with every one under them (the platform's units before the stop, which step 2 stops and
    waits for)."""
    mine = set(_ancestors())
    if spare:
        tree = _ps()
        kept = set(spare)
        while (more := {pid for pid, (pp, _c) in tree.items() if pp in kept and pid not in kept}):
            kept |= more
        mine |= kept
    roots = watched_roots(plan)
    out = []
    cwds = hubconf.process_cwds()
    if cwds is None:
        raise Refuse(_("which processes work where can't be found out on this machine (lsof or /proc)"))
    for pid, name, cwd in cwds:
        if pid not in mine and _under(cwd, roots):
            out.append(_("{name} (pid {pid}) works in {cwd}", name=name, pid=pid, cwd=cwd))
    old_py = (plan.get("venv") or {}).get("old")
    scripts = [str(pathlib.Path(plan["checkout"]["old"]) / "bin")] + \
              ([str(pathlib.Path(plan["checkout"]["new"]) / "bin")] if plan["checkout"].get("new") else [])
    for pid, (_pp, cmd) in _ps().items():
        if pid in mine:
            continue
        if (old_py and old_py + "/" in cmd) or any(s + "/" in cmd for s in scripts):
            out.append(_("pid {pid} runs {command}", pid=pid, command=cmd[:160]))
    files = _open_files()
    if files is None:
        raise Refuse(_("which files are open can't be found out on this machine (lsof or /proc)"))
    held = sorted({(pid, p) for pid, p in files if pid not in mine and _under(p, roots)})
    for pid, p in held[:20]:
        out.append(_("pid {pid} holds {path} open", pid=pid, path=p))
    for f in sorted((hubconf.STATE / "runs").glob("*.json")) if (hubconf.STATE / "runs").is_dir() else []:
        try:
            rec = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and scheduler.pid_alive(rec.get("pid")) and scheduler.still_ours(rec):
            out.append(_("the scheduler's run {name} (pid {pid})", name=f.stem, pid=rec.get("pid")))
    return list(dict.fromkeys(out))


def sessions_open() -> list[str]:
    try:
        live = runtime_ports.open_sessions()
    except runtime_ports.SessionsUnknown as e:
        raise Refuse(_("which sessions are open can't be found out: {error}", error=e)) from None
    return sorted(live)


# ---------- preflight ----------

def _git(cwd, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)


def preflight(plan: dict, hits: list[dict], fresh: bool) -> list[str]:
    """Why it refuses (empty: it may go). fresh: before anything moved (the dry run, --apply)."""
    why = []
    if (r := owner_terminal.refusal()):
        why.append(_("run it from a plain terminal, not from {where}", where=r))
    for key in PATH_OVERRIDES:
        for var in names.env_names(key):
            if os.environ.get(var):
                why.append(_("{var} is set ({value}): the migration moves the folders by their usual places; unset it",
                              var=var, value=os.environ[var]))
    if fresh:
        try:
            last = mp.read_journal()
        except (OSError, ValueError):
            last = None
        if last and last.get("status") == "rolled-back-except":
            # its leftovers are still journalled, with their copies: a new run would take the files over first
            why.append(_("the last migration was rolled back except for what it left: put that right, then {cli} "
                         "migrate-names --verify, until it says rolled back", cli=names.current("cli")))
        co = pathlib.Path(plan["checkout"]["old"])
        if _git(co, "status", "--porcelain", "--untracked-files=no").stdout.strip():
            why.append(_("the checkout {path} has uncommitted changes", path=co))
        branch = _git(co, "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
        if branch and branch != "main":
            why.append(_("the checkout is on {branch}: only main or a release is migrated", branch=branch))
        if not branch and _git(co, "describe", "--tags", "--exact-match").returncode != 0:
            why.append(_("the checkout is at neither main nor a release"))
        for key, old, new in inv.moving(plan):
            if os.path.lexists(new):
                why.append(_("{new} is there already ({old} would move there): put them together by hand",
                             new=new, old=old))
        if plan["settings"].get("new") and os.path.lexists(plan["settings"]["new"]):
            why.append(_("both {old} and {new} are there", old=plan["settings"]["old"], new=plan["settings"]["new"]))
        for h in inv.blocking(hits, after=False):
            if h.get("mcp"):
                continue   # an agent's MCP settings that can't be read: foreign_mcp below names it
            why.append(_("{where}: {what}", where=h["where"], what=h["what"]))
        # a file that can't be read can't be changed or checked: the migration would end unverified
        for h in hits:
            if h.get("unread") and h.get("cls") == "rebuilt":
                # one the platform writes whole: it could write it, but no check could say what it named before
                why.append(_("{where} can't be read ({what}): the platform writes it again, but nothing could check "
                             "it before or after; make it readable or move it aside first", where=h["where"],
                             what=h["what"]))
            elif h.get("unread"):
                why.append(_("{where} can't be read ({what}): the migration could neither change nor check it; make "
                             "it readable or move it aside first", where=h["where"], what=h["what"]))
        # a rollback turns every new path back in the user-level files and the projects' own files in the coding
        # agents' folders the migration changed (journalled by hash, never text): none may name one now
        news = [(new, old) for _k, old, new in inv.moving(plan)]
        # the files the platform doesn't own (the contract, 5): a link isn't written through, and a file that can't
        # be read, or isn't UTF-8 text and names an old path, couldn't be checked or turned back; refused by name. One
        # that isn't UTF-8 text and names none (a .DS_Store) isn't the migration's: passed over
        said = {str(h["where"]) for h in hits if h.get("unread")}
        unowned = unowned_files(plan)
        for f, kind in unowned:
            if kind == "rules":
                continue   # a rules file that is a link is the platform's own link (re-pointed, never written)
            if f.is_symlink() and f.is_dir():
                why.append(_("{folder} is a link to a folder: the migration doesn't write through links; make it a "
                             "folder of its own or move it aside first", folder=f))
            elif f.is_symlink():
                why.append(_("{file} is a link: the migration doesn't write through links; make it a file of its own "
                             "or move it aside first", file=f))
            elif str(f) in said:
                continue
            elif isinstance(got := inv._read_or_why(f), inv.Unread):
                why.append(_("{file} can't be read ({what}): the migration could neither change nor check it; make "
                             "it readable or move it aside first", file=f, what=got))
            elif (isinstance(got, inv.Undecoded) and inv.names_in_bytes(got, inv.needles(plan))) or \
                    (isinstance(got, str) and not inv.find(got, inv.needles(plan)) and inv.hidden_name(got, inv.needles(plan))):
                why.append(_("{file} isn't UTF-8 text and names an old path: the migration could neither change nor "
                             "check it; change it by hand or move it aside first", file=f))
        why += foreign_mcp(plan)
        why += foreign_wrapper()
        owned = [str(f) for f, kind in unowned if kind in ("user", "tool") and not f.is_symlink()]
        for f in owned:
            for h in inv._file_hits(pathlib.Path(f), "owner's", _needles(news)):
                if h.get("unread"):
                    continue   # one that can't be read is said above; one that isn't UTF-8 text is never written
                why.append(_("{file} names a new path already ({what}: {entries}); a rollback couldn't tell it from "
                             "the migration's. The platform doesn't clear these (an entry of a folder that is gone, "
                             "a worktree from an earlier rolled-back run, say); remove them by hand", file=f,
                             what=h["what"], entries=", ".join(new_paths_in(pathlib.Path(f), news)) or "-"))
        # the platform's hooks in the user's settings, current and trusted before the migration rewrites them: one that
        # isn't (or can't be checked) can't be told apart afterwards
        for w in runtime_ports.user_hooks_behind():
            why.append(_("your coding agents' user settings: {what}; put it right first: {cli} user-settings "
                         "--update --every-runtime brings it current, or says ✗ where only you can, by hand",
                         what=w, cli=names.current("cli")))
        why += checkout_entry_errors(plan)
        v = plan.get("venv") or {}
        if v.get("new") and v.get("old"):
            need = _size(v["old"])
            free = shutil.disk_usage(pathlib.Path(v["old"]).parent).free
            if free < need * 1.2:
                why.append(_("{free} MB free beside the venv; the new one needs about {need} MB",
                             free=free >> 20, need=need >> 20))
    try:
        if (s := sessions_open()):
            why.append(_("sessions are open: {sessions}; close them first", sessions=", ".join(s[:8])))
        # before anything moved, the platform's units still run: step 2 stops them and waits for every process, so
        # theirs (and what runs under them) aren't a reason to refuse here
        spare = Units().pids() if fresh and hubconf.home_is_the_accounts() else set()
        if (p := still_running(plan, spare)):
            why += p
    except Refuse as e:
        why.append(str(e))
    return why


def _size(folder: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


# ---------- step 2: stop ----------

def own_lock_fd(j: dict) -> int | None:
    """The fd the journal names, when in this process it is the scheduler's lock file (handed over across the exec);
    None when it is another process's number, which here may be any other file and is never closed or passed on."""
    fd = j.get("lock_fd")
    if not isinstance(fd, int):
        return None
    try:
        return fd if os.fstat(fd).st_ino == os.stat(hubconf.STATE / "scheduler.lock").st_ino else None
    except OSError:
        return None


def holds_lock(j: dict) -> bool:
    """This process holds the scheduler's lock through the fd the journal names."""
    fd = own_lock_fd(j)
    if fd is None:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def fresh_process(j: dict) -> bool:
    """This process started on the checkout and venv the moves left (steps 4 and 5 run only in one)."""
    plan = j["plan"]
    co = inv.here(plan, "checkout", "checkout" in j["done"])
    v = plan["venv"].get("new")
    return str(hubconf.MAIN) == str(co) and (not v or mp._running_on(v))


def take_lock(j: dict) -> int:
    """The scheduler's lock: the fd this process holds (inherited across the exec, or taken now), waiting up to
    LOCK_WAIT_S for a tick that runs."""
    f = hubconf.STATE / "scheduler.lock"
    fd = j.get("lock_fd")
    if isinstance(fd, int):
        try:
            if os.fstat(fd).st_ino == os.stat(f).st_ino:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
        except OSError:
            pass
    f.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(f, os.O_RDWR | os.O_CREAT, 0o644)
    end = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() > end:
                os.close(fd)
                raise Refuse(_("a scheduler tick still runs after {minutes} minutes", minutes=LOCK_WAIT_S // 60))
            time.sleep(2)
    j["lock_fd"] = fd
    save(j)
    return fd


def write_mark() -> None:
    mp.write_atomic(mp.mark_path(), json.dumps({"until": time.time() + mp.MARK_HOURS * 3600,
                                                "journal": str(mp.journal_path())}) + "\n")


def do_stop(j: dict) -> None:
    write_mark()
    # the scheduler's lock first: a tick that runs ends its job before its unit is stopped, and none starts after
    take_lock(j)
    units = Units()
    keep = units.watchdog()
    here = [label for label in units.platform() if label not in keep]
    if "units_off" not in j:
        # the first stop only: one the owner had stopped or disabled stays so, never started again. A later stop (a
        # --resume, a --rollback) sees labels the write-only render wrote, never loaded yet: those are the platform's
        said = {label: units.loaded(label) for label in here}
        if (unsure := [label for label, v in said.items() if v is None]):
            # read as "not loaded" these would be the owner's stopped ones: none stopped, none started again
            raise Refuse(_("the service manager didn't answer whether these run: {labels}; try again when it does",
                           labels=", ".join(unsure[:10])))
        j["units_off"] = [label for label, v in said.items() if not v]
    stopped = [label for label in here if not owner_off(j, label)]
    j["units"] = sorted(set(j.get("units") or []) | set(stopped))
    save(j)
    for label in stopped:
        units.stop(label)
    say(_("  {n} units stopped and disabled (the watchdog keeps running)", n=len(stopped)))
    end = time.monotonic() + DETACHED_WAIT_S
    while (left := still_running(j["plan"])):
        if time.monotonic() > end:
            raise Refuse(_("still running after {minutes} minutes:\n  {what}", minutes=DETACHED_WAIT_S // 60,
                           what="\n  ".join(left[:20])))
        time.sleep(5)


def owner_off(j: dict, label: str) -> bool:
    """The unit (in either spelling) wasn't running when the migration stopped the platform: it isn't started."""
    off = set(j.get("units_off") or [])
    return any(s in off for s in names.unit_spellings(label))


def undo_stop(j: dict) -> list[str]:
    """The units the stop stopped, started again; the lock released. What couldn't be started, said and returned."""
    units = Units()
    failed = []
    for label in j.get("units") or []:
        if (inv.unit_folder() / f"{label}.plist").exists() or units._files(label):
            if (why := units.start(label)) is not None:
                failed.append(f"{label}: {why}")
    for f in failed:
        say(_("  ✗ {what}", what=f))
    release(j)
    return failed


def release(j: dict) -> None:
    fd = own_lock_fd(j)
    j.pop("lock_fd", None)
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass
    mp.mark_path().unlink(missing_ok=True)
    save(j)


# ---------- step 3: move ----------

def _po_pn() -> tuple[str, str]:
    return names.old("repo_dir"), names.new("repo_dir")


def _merge_record(old: dict | None, new: dict | None) -> dict:
    """Two records of one repo's moves (an interrupted step run again), as one: what either moved."""
    old, new = old or {}, new or {}
    return {"folders": list(dict.fromkeys([*(old.get("folders") or []), *(new.get("folders") or [])])),
            "refs": {**(new.get("refs") or {}), **(old.get("refs") or {})},
            "exclude": old.get("exclude") or new.get("exclude")}


def _repo_move(j: dict, key: str, p: dict, src: str, dst: str, back: bool) -> None:
    """One project's per-repo folders and refs. Forward: what it will move is journalled before it moves (the plan's
    record), then what it did; back: exactly that record, nothing that was there before the migration."""
    ws = p["workspace"]
    fenced = bool(p.get("fenced"))
    moved = j.setdefault("repos_moved", {})
    only = moved.get(key) if back else None
    if back and not only:
        return
    try:
        if not back:
            plans = []
            if fenced:
                plans.append(repo_names.plan(p["common"], None, src, dst, ("git",)))
                plans.append(project_git.rename_platform_dirs(p["name"], ws, p["common"], src, dst, "workspace",
                                                               check=True, stale=True))
            else:
                plans.append(project_git.rename_platform_dirs(p["name"], ws, p["common"], src, dst, "git,workspace",
                                                               check=True))
            for got in plans:
                if got.get("refused"):
                    raise repo_names.Refused(got["refused"])
                moved[key] = _merge_record(moved.get(key), got.get("record"))
            save(j)
        results = []
        if fenced:
            # the git dir is the platform's to write (enforce.git: platform): its part is moved directly, without git
            # and without the project's code; the workspace's part as the project. Its live workspace folder is the
            # new spelling's (policy.platform_dir): an old one beside it holding more than caches is left, said
            results.append(repo_names.move(p["common"], None, src, dst, ("git",), only))
            results.append(project_git.rename_platform_dirs(p["name"], ws, p["common"], src, dst, "workspace",
                                                            only=only, stale=not back))
        else:
            results.append(project_git.rename_platform_dirs(p["name"], ws, p["common"], src, dst, "git,workspace",
                                                            only=only))
    except (project_git.Unavailable, repo_names.Refused) as e:
        raise Refuse(_("{project}: its platform folders couldn't be moved: {error}", project=p["name"], error=e)) from None
    if not back:
        for got in results:
            moved[key] = _merge_record(moved.get(key), got.get("record"))
            for k in got.get("kept") or []:
                j.setdefault("kept", [])
                if k not in j["kept"]:
                    j["kept"].append(k)
                say(_("  {project}: {folder} is left: the platform hasn't used it since the switch (the new "
                      "spelling's is the live one); look at it and delete it", project=p["name"], folder=k))
        save(j)


def do_repos(j: dict, back: bool = False) -> None:
    po, pn = _po_pn()
    src, dst = (pn, po) if back else (po, pn)
    plan = j["plan"]
    moved = j.setdefault("repos_moved", {})
    for p in plan["projects"]:
        _repo_move(j, f"project:{p['name']}", p, src, dst, back)
    for r in plan["platform_repos"]:
        key = f"repo:{r['common']}"
        common = _now(j, r["common"])
        top = _now(j, r["top"]) if r.get("top") else None
        only = moved.get(key) if back else None
        if back and not only:
            continue
        try:
            if not back:
                got = repo_names.plan(common, top, src, dst)
                if got["refused"]:
                    raise repo_names.Refused(got["refused"])
                moved[key] = _merge_record(moved.get(key), got["record"])
                save(j)
            got = repo_names.move(common, top, src, dst, only=only)
        except repo_names.Refused as e:
            raise Refuse(_("{repo}: its platform folders couldn't be moved: {error}", repo=r["name"], error=e)) from None
        if not back:
            moved[key] = _merge_record(moved.get(key), got["record"])
            save(j)


def _now(j: dict, path: str) -> pathlib.Path:
    """Where a path under a folder that moves is at this moment (the moves done so far)."""
    return pathlib.Path(mp.rewrite(path, mp.pairs({**j, "doing": None})))


def _settings_file(j: dict) -> pathlib.Path:
    s = j["plan"]["settings"]
    cur = pathlib.Path(s["new"]) if "settings" in j["done"] and s.get("new") else pathlib.Path(s["old"])
    return hubconf.config_dir() / cur.name


def _rewrite_settings(j: dict, pairs: list[tuple[str, str]]) -> None:
    f = _settings_file(j)
    text = inv.read_owned(f)
    new = mp.rewrite(text, pairs)
    if new != text:
        inv.write_owned(f, new, mode=os.stat(f).st_mode & 0o7777)
    hubconf._cfg = None


def _rename(old: str, new: str) -> None:
    if os.path.lexists(new) and not os.path.lexists(old):
        return   # done before an interruption
    if os.path.islink(old) and os.path.isdir(new):
        return
    os.rename(old, new)


def do_folder(j: dict, key: str) -> None:
    e = j["plan"][key]
    if not e.get("new") or e.get("inside"):
        return
    _rename(e["old"], e["new"])
    _rewrite_settings(j, [(e["old"], e["new"])])


def undo_folder(j: dict, key: str) -> None:
    e = j["plan"][key]
    if not e.get("new") or e.get("inside"):
        return
    if (why := folder_back_blocked(j, key)):
        raise Refuse(why)
    if os.path.isdir(e["new"]) and os.path.islink(e["old"]):
        os.unlink(e["old"])   # a link to the moved folder (folder_back_blocked): the folder takes its place
    if os.path.isdir(e["new"]) and not os.path.lexists(e["old"]):
        os.rename(e["new"], e["old"])
    f = _settings_file(j)
    if f.exists():
        text = inv.read_owned(f)
        if (new := mp.rewrite(text, [(e["new"], e["old"])])) != text:
            inv.write_owned(f, new, mode=os.stat(f).st_mode & 0o7777)
    hubconf._cfg = None
    save(j)


def folder_back_blocked(j: dict, key: str) -> str | None:
    """Why the folder the migration moved (the bus, the evals) can't go back: something made at its old path since (a
    bus made empty there by a unit started too early), which is never taken for it. A link to the moved folder gives
    way. None when it can go back, or has."""
    e = j["plan"].get(key) or {}
    if not e.get("new") or e.get("inside") or not os.path.isdir(e["new"]) or not os.path.lexists(e["old"]):
        return None
    if os.path.islink(e["old"]) and os.path.realpath(e["old"]) == os.path.realpath(e["new"]):
        return None
    return _("{old} is there again, and the folder the migration moved is at {new}. Move "
             "{old} aside (if it holds nothing of yours), then run {command} again", old=e["old"], new=e["new"],
             command=rollback_cmd(j))


def _child(argv, **kw) -> subprocess.CompletedProcess:
    """A tool's command the migration runs (a commit, sync-local-setup, an MCP registration): one step of its own."""
    return subprocess.run(argv, **kw)


def _commit_config(message: str, *paths: str) -> None:
    r = _child([str(BIN / "commit-hub-files.sh"), message, *paths], capture_output=True, text=True)
    if r.returncode != 0:
        raise Refuse(_("the config repo's commit failed: {error}", error=(r.stderr or r.stdout).strip()[-400:]))


def do_settings(j: dict) -> None:
    s = j["plan"]["settings"]
    cfg = hubconf.config_dir()
    old, new = cfg / pathlib.Path(s["old"]).name, cfg / names.new("config_file")
    pairs = mp.pairs({**j, "doing": None})
    if s.get("new"):
        # again after a stop anywhere in it: the new file is made from the old one as it is now (the step never
        # changes the old one, and the owner may have since: schedulectl set-model between a stop and --resume), the
        # old file goes if it is still there, and both names are committed (a deletion not committed yet included)
        if old.exists():
            text = inv.read_owned(old)
            if not new.exists():
                inv.write_owned(new, mp.rewrite(text, pairs), mode=os.stat(old).st_mode & 0o7777)
            stop_point("settings:written")
            old.unlink()
            stop_point("settings:removed")
        hubconf._cfg = None
        _commit_config(f"config: {old.name} becomes {new.name} (migrate-names)", old.name, new.name)
    elif not s.get("new"):
        _rewrite_settings(j, pairs)
        _commit_config("config: the settings name the new paths (migrate-names)", old.name)


def settings_follow(j: dict, key: str) -> None:
    """The settings' values under the folder that just moved, at its new place (committed in the render)."""
    e = j["plan"][key]
    _rewrite_settings(j, [(e["old"], e["new"])])


def rollback_pairs(j: dict) -> list[tuple[str, str]]:
    """The (old, new) pairs the rollback undoes: journalled when it begins, before its undos take steps out of done."""
    return [tuple(x) for x in j["rollback_pairs"]] if "rollback_pairs" in j else mp.pairs(j)


def undo_settings(j: dict) -> None:
    """The settings back under the old name, their paths the old ones: the text as it is now with the moved paths
    turned back (whatever changed since, a model set by schedulectl, a registry path, stays), never the copy taken
    before the migration."""
    s = j["plan"]["settings"]
    cfg = hubconf.config_dir()
    old_name = pathlib.Path(s["old"]).name
    old, new = cfg / old_name, cfg / names.new("config_file")
    back = [(n, o) for o, n in rollback_pairs(j)]
    if s.get("new") and new.exists():
        inv.write_owned(old, mp.rewrite(inv.read_owned(new), back), mode=os.stat(new).st_mode & 0o7777)
        new.unlink()
    elif old.exists():
        text = inv.read_owned(old)
        if (turned := mp.rewrite(text, back)) != text:
            inv.write_owned(old, turned, mode=os.stat(old).st_mode & 0o7777)
    else:
        return
    hubconf._cfg = None
    save(j)
    _commit_config(f"config: back to {old_name} (migrate-names --rollback)", old_name,
                   *([new.name] if s.get("new") else []))


def do_instance(j: dict) -> None:
    e = j["plan"]["instance"]
    if not e.get("new"):
        return
    _rename(e["old"], e["new"])
    stop_point("instance:renamed")
    if not os.path.lexists(e["old"]):
        os.symlink(e["new"], e["old"])
    j["sub"] = "linked"
    j["instance"] = e["new"]
    save(j)
    stop_point("instance:link")
    pointer = pathlib.Path(j["plan"]["checkout"]["old"]) / ".hub-home"
    if pointer.exists():
        text = pointer.read_text()
        if (new := mp.rewrite(text, [(e["old"], e["new"])])) != text:
            mp.write_atomic(pointer, new)
    settings_follow(j, "instance")


def undo_instance_paths(j: dict, checkout: str) -> None:
    e = j["plan"]["instance"]
    if not e.get("new"):
        return
    pointer = pathlib.Path(checkout) / ".hub-home"
    if pointer.exists():
        text = pointer.read_text()
        if (new := mp.rewrite(text, [(e["new"], e["old"])])) != text:
            mp.write_atomic(pointer, new)
    if os.path.islink(e["old"]):
        os.unlink(e["old"])
    if os.path.isdir(e["new"]) and not os.path.lexists(e["old"]):
        os.rename(e["new"], e["old"])
    j["instance"] = e["old"]


def _worktrees(common: pathlib.Path) -> list[pathlib.Path]:
    return [t for _a, t in repo_names.worktree_tops(common)]


def _point_worktrees(checkout: str, frm: str, to: str) -> None:
    """Each linked worktree's two pointers (its admin dir's gitdir, its top's .git file) naming frm as to. What git
    worktree repair does, written here too: a git that still reaches the old path through its link (Linux's) leaves
    them."""
    for admin, _top in repo_names.worktree_tops(pathlib.Path(checkout) / ".git"):
        gd = admin / "gitdir"
        text = gd.read_text()
        if (moved := mp.rewrite(text, [(frm, to)])) != text:
            mp.write_atomic(gd, moved)
        dotgit = pathlib.Path(moved.strip())
        try:
            text = dotgit.read_text()
        except OSError:
            continue   # a worktree whose folder is gone: git prunes it
        if text.startswith("gitdir:") and (new := mp.rewrite(text, [(frm, to)])) != text:
            mp.write_atomic(dotgit, new)


def do_checkout(j: dict) -> None:
    e = j["plan"]["checkout"]
    if not e.get("new") or not j["answers"].get("checkout"):
        return
    old, new = e["old"], e["new"]
    tops = [str(t) for t in _worktrees(pathlib.Path(old) / ".git")]
    _rename(old, new)
    stop_point("checkout:renamed")
    if not os.path.lexists(old):
        os.symlink(new, old)
    j["sub"] = "linked"
    save(j)
    moved = [mp.rewrite(t, [(old, new)]) for t in tops]
    if moved:
        r = _git(new, "worktree", "repair", *moved)
        if r.returncode != 0:
            say(_("  git worktree repair: {error}", error=r.stderr.strip()[:300]))
    _point_worktrees(new, old, new)
    errs: list[dict] = []
    for o, n in [(old, new), *zip(tops, moved)]:
        if o != n:   # a worktree outside the checkout keeps its path
            rec = j.setdefault("records_moved", [])   # journalled before: undoing records never moved is a no-op
            if [o, n] not in rec:
                rec.append([o, n])
                save(j)
            runtime_ports.folder_moved(o, n, errors=errs)
    for e in errs:
        say(_("  {tool}: its records of the checkout's folder weren't moved: {error}", tool=e["runtime"],
              error=e["error"][:300]))
    settings_follow(j, "checkout")


def undo_checkout_paths(j: dict) -> None:
    e = j["plan"]["checkout"]
    if not e.get("new") or not j["answers"].get("checkout"):
        return
    old, new = e["old"], e["new"]
    if os.path.islink(old):
        os.unlink(old)
    if os.path.isdir(new) and not os.path.lexists(old):
        os.rename(new, old)
    tops = [str(t) for t in _worktrees(pathlib.Path(old) / ".git")]
    back = [mp.rewrite(t, [(new, old)]) for t in tops]
    if back:
        _git(old, "worktree", "repair", *back)
    _point_worktrees(old, new, old)


def do_origin(j: dict) -> None:
    e = j["plan"]["origin"]
    if not e.get("new") or not j["answers"].get("origin"):
        return
    _rename(e["old"], e["new"])
    if not os.path.lexists(e["old"]):
        os.symlink(e["new"], e["old"])
    co = inv.here(j["plan"], "checkout", "checkout" in j["done"])
    _git(co, "remote", "set-url", "origin", e.get("url_new") or e["new"])
    settings_follow(j, "origin")


def undo_origin_paths(j: dict, checkout: str) -> None:
    e = j["plan"]["origin"]
    if not e.get("new") or not j["answers"].get("origin"):
        return
    if os.path.islink(e["old"]):
        os.unlink(e["old"])
    if os.path.isdir(e["new"]) and not os.path.lexists(e["old"]):
        os.rename(e["new"], e["old"])
    _git(checkout, "remote", "set-url", "origin", e["url"])


def _building(new: str) -> str:
    return new.rstrip("/") + ".building"


def do_venv(j: dict) -> None:
    e = j["plan"]["venv"]
    if not e.get("new"):
        return
    if os.path.exists(os.path.join(e["new"], mp.VENV_PY)):
        return
    tmp = _building(e["new"])
    shutil.rmtree(tmp, ignore_errors=True)
    co = inv.here(j["plan"], "checkout", "checkout" in j["done"])
    env = names.env_set(names.env_unset(dict(os.environ), "PYTHON"), "PYTHON", os.path.join(tmp, mp.VENV_PY))
    setup = str(co / "bin" / "setup-python")
    r = subprocess.run([setup], env=env, capture_output=True, text=True)
    if r.returncode == 0:
        r = subprocess.run([setup, "--check"], env=env, capture_output=True, text=True)
    if r.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise Refuse(_("building the new venv failed: {error}", error=(r.stderr or r.stdout).strip()[-400:]))
    j["sub"] = "built"
    save(j)
    stop_point("venv:built")
    os.rename(tmp, e["new"])


def undo_venv(j: dict) -> None:
    e = j["plan"]["venv"]
    if not e.get("new"):
        return
    shutil.rmtree(_building(e["new"]), ignore_errors=True)
    if os.path.isdir(e["new"]) and os.path.isdir(e["old"]):
        shutil.rmtree(e["new"], ignore_errors=True)


def exec_fresh(j: dict, flag: str, checkout: pathlib.Path, pin_old: bool) -> None:
    """Steps 4 and 5 (or the rollback's re-render) from a fresh process on checkout: hubconf's paths and sys.executable
    are read at start. The scheduler lock's fd goes along."""
    fd = own_lock_fd(j)
    if fd is not None:
        os.set_inheritable(fd, True)
    else:
        j.pop("lock_fd", None)
    if RUN_FD is not None:
        os.set_inheritable(RUN_FD, True)
    save(j)
    pairs = rollback_pairs(j) if pin_old else mp.pairs(j)
    env = names.env_strip(os.environ)
    env = mp.moved_env(env, [(n, o) for o, n in pairs]) if pin_old else mp.moved_env(env, pairs)
    for k in FAULT_VARS:
        if (v := names.env(k)):
            names.env_set(env, k, v)
    env[names.env_names("MIGRATE_EXEC")[1]] = "1"
    if pin_old and (py := os.path.join(j["plan"]["venv"]["old"], mp.VENV_PY)) and os.path.exists(py):
        names.env_set(env, "PYTHON", py)
    os.chdir(pathlib.Path.home())
    sys.stdout.flush()
    entry = str(checkout / "bin" / "brunna")
    os.execve(entry, [entry, "migrate-names", flag], env)


# ---------- step 4: render ----------

def _hub(*args: str, write_only: bool = True, pass_fds=()) -> subprocess.CompletedProcess:
    # never the pin --rollback runs under (the renderers write the platform's variables into what they render)
    env = names.env_unset(dict(os.environ), "PYTHON")
    # the child records its writes' intents as this process does (the contract, 2): only when the migration runs it
    names.env_set(env, mp.INTENTS_ENV, "1")
    if write_only:
        names.env_set(env, "UNITS_WRITE_ONLY", "1")
    return subprocess.run([*hubconf.launch(BIN / "agenthub"), *args], env=env, capture_output=True, text=True,
                          pass_fds=pass_fds)


def link_folders(plan: dict) -> list[pathlib.Path]:
    """The folders whose links the platform made (the inventory reads the same): the checkout's top and state folders,
    each project's workspace, the linked worktrees of both, and the coding agents' folders in each of those tops
    (worktree-memory.sh links a worktree's settings file there to the main checkout's)."""
    co = pathlib.Path(hubconf.MAIN)
    folders = [co, co / ".logs", co / ".state", co / ".state" / "status"]
    worktrees = _worktrees(co / ".git")
    for p in plan["projects"]:
        folders.append(pathlib.Path(p["workspace"]))
        if p.get("common"):
            worktrees += _worktrees(pathlib.Path(p["common"]))
    for t in dict.fromkeys(worktrees):
        folders += [t, *(t / f for f in runtime_ports.tool_folders())]
    return list(dict.fromkeys(folders))


def repoint_links(j: dict, pairs: list[tuple[str, str]]) -> list[str]:
    """Every link in link_folders whose target names a moved folder, pointed at the new place (back: at the old one).
    Each is journalled (its path and the target it had the first time) before it is changed."""
    out = []
    links = j.setdefault("links", {})
    for d in link_folders(j["plan"]):
        if not d.is_dir() or d.is_symlink():
            continue
        for e in sorted(d.iterdir()):
            if not e.is_symlink():
                continue
            target = os.readlink(e)
            if (new := mp.rewrite(target, pairs)) != target:
                if str(e) not in links:
                    links[str(e)] = target
                    save(j)
                tmp = e.with_name(f".{e.name}.{os.getpid()}.link")
                os.symlink(new, tmp)
                os.replace(tmp, e)
                out.append(str(e))
    return out


def _git_configs(j: dict, pairs, back: bool = False) -> None:
    """The platform-owned repos' .git/config with the old paths (the config repo's hooks path included); back: the
    rollback's, each repo at its old place again."""
    for r in j["plan"]["platform_repos"]:
        f = inv.relocate(j["plan"], r["common"], not back) / "config"
        f = f if f.is_file() else None
        if f is None:
            continue
        text = inv.read_owned(f)
        if (new := mp.rewrite(text, pairs)) != text:
            inv.write_owned(f, new, mode=os.stat(f).st_mode & 0o7777)
    # the config repo's hooks path: the value it had before (or none) journalled before it is set; back, that value
    cfg = hubconf.config_dir()
    if not (cfg / ".git").is_dir():
        return
    rw = j.setdefault("rewrites", {})
    if back:
        if "hooks_path" in rw:
            was = rw["hooks_path"]
            # kept in the journal: a render run again after this (its init sets the path) restores it again
            _git(cfg, "config", "--local",
                 *(["core.hooksPath", was] if was is not None else ["--unset", "core.hooksPath"]))
        return
    journal_hooks_path(j)
    _git(cfg, "config", "core.hooksPath", str(hubconf.MAIN / "githooks" / "config"))


def journal_hooks_path(j: dict) -> None:
    """The config repo's core.hooksPath as it was before the render (init sets it too), or that it had none: once."""
    cfg = hubconf.config_dir()
    rw = j.setdefault("rewrites", {})
    if (cfg / ".git").is_dir() and "hooks_path" not in rw:
        r = _git(cfg, "config", "--local", "--get", "core.hooksPath")
        rw["hooks_path"] = r.stdout.strip() if r.returncode == 0 else None
        save(j)


# ---------- files the platform doesn't own: the contract (docs/design/rename-migrate.md) ----------

def _copy_of(f) -> pathlib.Path:
    return mp.files_dir() / f"{mp.file_key(f)}.copy"


def _intents(f) -> set[str]:
    """The hashes the migration's writes (or its child's) were about to give f since the journal last took its hash
    (mp.record_intents)."""
    try:
        return set((mp.files_dir() / f"{mp.file_key(f)}.next").read_text().split())
    except OSError:
        return set()


def _clear_intents(f) -> None:
    """Once the journal holds the hash they led to (saved first: a stop between leaves them, never a loss)."""
    (mp.files_dir() / f"{mp.file_key(f)}.next").unlink(missing_ok=True)


def _mark_changed(j: dict, rec: dict) -> None:
    """Changed by someone else, for good (the contract, 2-3): saved before anything else writes the file."""
    if not rec.get("changed"):
        rec["changed"] = True
        save(j)


def own(j: dict, f: pathlib.Path, kind: str, pairs=()) -> dict:
    """f journalled before the migration first writes it, or runs a step that may (the contract, 1-2): its bytes copied
    once into the private folder (0600) and their hash and mode kept; never its text in the journal. Again later: found
    at a hash no step of the migration gave it, it is marked changed by someone else, for good. pairs: the moves this
    step applies to it. A link is refused. Saved."""
    f = pathlib.Path(f)
    if f.is_symlink():
        raise Refuse(_("{file} is a link: the migration doesn't write through links; make it a file or move it aside, "
                       "then run it again", file=f))
    files = j.setdefault("files", {})
    rec = files.get(str(f))
    if rec is None:
        d = mp.files_dir()
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        try:
            data = f.read_bytes()
            mode = os.stat(f).st_mode & 0o7777
        except FileNotFoundError:
            data = mode = None
        # its copy; or, not there yet, a marker (its writes record their intents all the same)
        dst = _copy_of(f) if data is not None else _copy_of(f).with_suffix(".none")
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data or b"")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(dst, 0o600)
        sha = _sha_bytes(data) if data is not None else None
        rec = files[str(f)] = {"kind": kind, "orig": sha, "last": sha, "mode": mode, "pairs": []}
        _clear_intents(f)   # none of an earlier migration's (the copies folder starts empty: cmd_apply)
    else:
        now = _sha_file(f)
        if now not in (rec["orig"], rec["last"], *_intents(f)):
            rec["changed"] = True
        elif now != rec["last"]:
            rec["last"] = now   # its own write, found by the intent recorded before it
    rec["pairs"] = [list(x) for x in dict.fromkeys([*map(tuple, rec["pairs"]), *map(tuple, pairs)])]
    save(j)
    if not rec.get("changed") and _sha_file(f) == rec["last"]:
        _clear_intents(f)
    return rec


def wrote(j: dict, f) -> None:
    """f as the migration's step left it (the contract, 2): its hash taken when the step's own write gave it (the hash
    the journal had, or one an intent recorded before the write), else it is marked changed by someone else; never an
    unknown hash taken for the migration's own. Saved, then the intents cleared."""
    rec = j["files"][str(f)]
    now = _sha_file(pathlib.Path(f))
    if now == rec["last"] or now in _intents(f):
        rec["last"] = now
    else:
        rec["changed"] = True
    save(j)
    _clear_intents(f)


def changed_unless_same(j: dict, f, before: str | None) -> None:
    """After a tool's own command that may write f and records no intent (the contract, 2: `claude mcp`): f at another
    hash than before it ran is marked changed. Saved."""
    rec = j["files"][str(f)]
    if _sha_file(pathlib.Path(f)) != before:
        rec["changed"] = True
    save(j)


def put_back(j: dict, f: str, at: pathlib.Path) -> tuple[str | None, str | None]:
    """One journalled file at its place now, back (the contract, 3): (a note, what was left). Whatever is left is marked
    changed by someone else (saved): a later write that records an intent never makes it the migration's again."""
    rec = j["files"][f]
    copy = _copy_of(f)

    def left(why: str) -> tuple[None, str]:
        _mark_changed(j, rec)
        return None, why
    for _try in range(3):
        if at.is_symlink():
            return left(_("{file} is a link now: not put back; look at it by hand", file=at))
        now = _sha_file(at)
        if now == rec["orig"]:
            return None, None   # as it was (put back already, or never written)
        if now is None and rec["kind"] == "wrapper" and copy.is_file():
            # the old command's wrapper, its place empty again (the render back skipped someone else's file there): from
            # its copy, in its mode
            mode = rec.get("mode")
            inv.write_owned(at, copy.read_bytes(), mode=mode if mode is not None else 0o755)
            continue
        if now is None:
            return left(_("{file} is gone: not put back", file=at))
        if not rec.get("changed") and (now == rec["last"] or now in _intents(f)):
            if rec["orig"] is not None and not copy.is_file():
                return left(_("{file}: its private copy is gone; not put back", file=at))
            data = copy.read_bytes() if rec["orig"] is not None else None
            if _sha_file(at) != now:
                continue   # changed while this looked: looked at again
            if data is None:   # made by the migration
                at.unlink()
                return None, None
            mode = rec.get("mode")
            inv.write_owned(at, data, mode=mode if mode is not None else os.stat(at).st_mode & 0o7777)
            if _sha_file(at) != rec["orig"]:
                return left(_("{file}: not as it was before the migration; look at it by hand", file=at))
            return None, None
        if rec["kind"] == "wrapper":
            return left(_("{file} changed since the migration: not put back; look at it by hand", file=at))
        break
    else:
        return left(_("{file}: not put back, it kept changing; run {cli} migrate-names --verify after changing it by "
                      "hand", file=at, cli=names.current("cli")))
    back = [(n, o) for o, n in rec["pairs"]]
    # changed by someone else, for good, before this writes it: the turned-back write records an intent like any of
    # the migration's, and a rollback stopped after it would otherwise take the file for the migration's own and
    # write the copy over the owner's change
    _mark_changed(j, rec)
    if rec["kind"] == "owner":
        # an owner's file may have named a new path before the migration (the preflight refuses that only in the
        # user-level and tool files): what was the owner's then can only be told from the copy. Either way, one that
        # names no new path now needs nothing (the owner put it right by hand)
        ndl = _needles(back)
        for _try in range(3):
            try:
                text = inv.read_owned(at)
            except (OSError, UnicodeDecodeError) as e:
                return None, _("{file}: not turned back, it can't be read ({error}); change it by hand", file=at,
                               error=getattr(e, "strerror", None) or type(e).__name__)
            if not copy.is_file():
                if not any(rx.search(text) for _o, rx in ndl):
                    return None, None
                return None, _("{file}: its private copy is gone; not put back", file=at)
            if any(rx.search(copy.read_bytes().decode("utf-8", "replace")) for _o, rx in ndl):
                if not any(rx.search(text) for _o, rx in ndl):
                    return None, None
                return None, _("{file} changed since the migration and named a new path before it: its paths aren't "
                               "turned back blindly; change it by hand", file=at)
            if (new := mp.rewrite(text, back)) == text:
                break
            try:
                if inv.read_owned(at) != text:
                    continue   # changed while this made it: made again
            except (OSError, UnicodeDecodeError):
                continue
            inv.write_owned(at, new, mode=os.stat(at).st_mode & 0o7777)
            break
        else:
            return None, _("{file}: not turned back, it kept changing; run {cli} migrate-names --verify after changing "
                           "it by hand", file=at, cli=names.current("cli"))
    elif (why := rewrite_user_file(at, back)):
        # a user-level or tool file goes through the same guarded rewrite as forward: a key or table it would make
        # twice (an entry the coding agent made since under the old path), a file that kept changing, is left
        return None, why
    if rec.get("spelling"):
        return _("{file} changed since the migration (by you or an app): its paths were turned back in place; the "
                 "variables' new spelling stays (the platform reads both)", file=at), None
    return _("{file} changed since the migration (by you or an app): its paths were turned back in place",
             file=at), None


def put_back_all(j: dict, kinds: tuple[str, ...], where) -> list[str]:
    """Every journalled file of these kinds back; each note said and kept (j["notes"]); returns what was left (kept in
    the journal, with its copy, for the look again)."""
    left = []
    for f in [f for f, rec in (j.get("files") or {}).items() if rec["kind"] in kinds]:
        note, why = put_back(j, f, where(f))
        if why:
            j["files"][f]["why"] = why
            say(_("  ✗ {what}", what=why))
            left.append(why)
        else:
            if note:
                say(_("  note: {what}", what=note))
                j.setdefault("notes", []).append(note)
            j["files"].pop(f)
        save(j)
    return left


def drop_copies() -> None:
    """The private copies, once nothing is left to put back (the contract, 7)."""
    shutil.rmtree(mp.files_dir(), ignore_errors=True)


def mcp_form(words: list[str], checkout: str) -> str | None:
    """Which of the platform's own registrations words are (the command init --register-mcp gives: the CLI's wrapper
    under either name, or the checkout's script, then mcp), else None. Exact paths, never a guess at secrets."""
    home = pathlib.Path.home() / ".local" / "bin"
    if words[-1:] != ["mcp"]:
        return None
    head = words[:-1]
    for n in names.all("cli"):
        if head == [str(home / n)]:
            return f"wrapper:{n}"
    co = pathlib.Path(checkout)
    if head == [str(co / "bin" / "py"), str(co / "bin" / "agenthub")]:
        return "script"
    return None


def mcp_cli_words(form: str, checkout: str) -> list[str]:
    """The CLI part of the platform's own registration in that form (mcp_form's inverse)."""
    if form.startswith("wrapper:"):
        return [str(pathlib.Path.home() / ".local" / "bin" / form.split(":", 1)[1])]
    co = pathlib.Path(checkout)
    return [str(co / "bin" / "py"), str(co / "bin" / "agenthub")]


def own_mcp_form(r: dict, checkout: str, new: str | None = None) -> str | None:
    """A user-scope registration's form (mcp_form) when it is exactly the platform's own: plain words, no variable, no
    folder, no key the move would lose, matched under the checkout's path (or its new one); else None."""
    if r.get("scope") != "user" or r.get("env") or r.get("env_values") or r.get("cwd") or r.get("other_keys") \
            or not r.get("plain", True):
        return None
    words = list(r.get("words") or [])
    return mcp_form(words, checkout) or (mcp_form(words, new) if new else None)


def mcp_folders(plan: dict) -> list[str]:
    """The folders whose own MCP registrations a coding agent may load there: the checkout, each workspace, the linked
    worktrees of both, and every folder above them up to and including HOME (Claude Code reads a .mcp.json in each)."""
    home = pathlib.Path.home()
    out = []
    tops = [pathlib.Path(plan["checkout"]["old"]), *_worktrees(pathlib.Path(plan["checkout"]["old"]) / ".git")]
    for p in plan.get("projects") or []:
        tops.append(pathlib.Path(p["workspace"]))
        if p.get("common"):
            tops += _worktrees(pathlib.Path(p["common"]))
    for f in tops:
        out.append(str(f))
        if f.is_relative_to(home):
            out += [str(a) for a in f.parents if a.is_relative_to(home)]
    return list(dict.fromkeys(out))


def foreign_mcp(plan: dict) -> list[str]:
    """Each MCP registration under the old name, in any scope (the user's, a folder's, a project's .mcp.json), that isn't
    exactly the platform's own: user scope, its command and arguments only, plain, in one of mcp_form's forms; no
    variables, no folder, no other key the tool would need kept (the contract, 5). Named by tool and server, never by
    its words: the preflight refuses on them."""
    try:
        regs = runtime_ports.mcp_registrations_everywhere(mcp_folders(plan))
    except Exception as e:   # noqa: BLE001
        return [_("the coding agents' MCP registrations can't be read ({why}): the migration couldn't tell the platform's "
                  "own from another; put it right first", why=str(e)[:300] or type(e).__name__)]
    out = []
    for rt, (got, bad) in regs.items():
        # a file it can't read may hold one (the user's own, if it is the user's settings): refused, each by its file
        out += [mcp_unread(rt, b["why"][:300]) for b in bad]
        for r in got:
            if r.get("name") != names.old("cli"):
                continue
            if r.get("scope") == "profile":
                out.append(_("{tool}: an MCP server is registered as {name} in the profile {profile}: the migration "
                             "moves only the platform's own, in the user's settings; remove it first", tool=rt,
                             name=r["name"], profile=r.get("profile") or "-"))
            elif r.get("scope") != "user":
                out.append(_("{tool}: an MCP server is registered as {name} for the folder {folder}: the migration moves "
                             "only the platform's own, in the user's settings; remove it first", tool=rt,
                             name=r["name"], folder=r.get("folder") or "-"))
            elif own_mcp_form(r, plan["checkout"]["old"]) is None:
                out.append(_("{tool}: the MCP server registered as {name} isn't the platform's own registration (its "
                             "command, environment or folder differ); remove it first, then register the platform's "
                             "own with {cli} init --register-mcp", tool=rt, name=r["name"], cli=names.current("cli")))
    return out


def old_wrappers() -> list[pathlib.Path]:
    """The old command's wrappers the forward render removes: in the user's ~/.local/bin, install-cli's own only
    (upgrade.own_wrapper); in the platform's own folder for services (hubconf.cli_folder), the file there."""
    out = []
    w = pathlib.Path.home() / ".local" / "bin" / names.old("cli")
    if upgrade.own_wrapper(w) is not None:
        out.append(w)
    w = hubconf.cli_folder() / names.old("cli")
    if w not in out and w.is_file() and not w.is_symlink():
        out.append(w)
    return out


def foreign_wrapper() -> list[str]:
    """A file at the old command's place in ~/.local/bin that isn't install-cli's wrapper: the preflight refuses on it
    (the contract, 6)."""
    w = pathlib.Path.home() / ".local" / "bin" / names.old("cli")
    if os.path.lexists(w) and upgrade.own_wrapper(w) is None:
        return [_("{file} isn't the platform's wrapper (another program, or a link): the migration would remove it; "
                  "move it aside first", file=w)]
    return []


def unowned_files(plan: dict) -> list[tuple[pathlib.Path, str]]:
    """The files the platform doesn't own that the migration may write, each with its kind (the contract): the
    user-level ones, the projects' own tool files, the owner's config files and rules files (the platform's links to a
    rules file are links it re-points, not files)."""
    out = [(pathlib.Path(f), "user") for f in runtime_ports.settings_files()]
    out += [(f, "tool") for f, rendered in inv.tool_files(plan) if not rendered]
    cfg = hubconf.config_dir()
    for f in sorted(cfg.rglob("*")) if cfg.is_dir() else []:
        if ".git" in f.relative_to(cfg).parts or f.name in names.all("config_file") or not (f.is_file() or f.is_symlink()):
            continue
        out.append((f, "owner"))
    main = pathlib.Path(hubconf.MAIN)
    dirs = [main, *_worktrees(main / ".git")]
    for p in plan.get("projects") or []:
        dirs += [pathlib.Path(p["workspace"])]
        if p.get("common"):
            dirs += [t for t in _worktrees(pathlib.Path(p["common"])) if t.is_dir()]
    for d in dict.fromkeys(dirs):
        out += [(d / n, "rules") for n in runtime_ports.rules_file_names() if (d / n).is_file() and not (d / n).is_symlink()]
    return out


def owners_class(j: dict, pairs, back: bool) -> tuple[list[str], list[str]]:
    """The files the platform doesn't own (the contract): forward, each change shown (a user-level or tool file by line
    only) and made on its own yes, each file copied privately before it is first written; back, each put back from
    its copy, or turned back in place when changed since (a note). Returns (what was left, the config files changed)."""
    import difflib
    left, done_ = [], j.setdefault("owners", {})
    plan = j["plan"]
    co = plan["checkout"]
    src, dst = (names.new("cli"), names.old("cli")) if back else (names.old("cli"), names.new("cli"))
    if back:
        # the user-level and tool files, each from its copy or turned back; then the MCP server under the old name where
        # it isn't (a file turned back in place still has it under the new one), and the platform's own render of the
        # hooks from the old checkout
        left += put_back_all(j, ("user", "tool"), lambda f: pathlib.Path(mp.rewrite(f, pairs)))
        moved = done_.get("mcp") if isinstance(done_.get("mcp"), list) else []
        found, unread = mcp_moves(src)
        for rt in sorted(set(unread) & set(moved)):
            why = mcp_unread(rt, unread[rt])   # never taken for nothing registered: left
            say(_("  ✗ {what}", what=why))
            left.append(why)
        if (moves := sorted(set(found) & set(moved) - set(unread))):
            def one_done(rt: str):
                moved.remove(rt)
                save(j)
            for why in mcp_register_again(moves, src, dst, one_done, done_.get("mcp_form") or {}, co["old"]):
                say(_("  ✗ {what}", what=why))
                left.append(why)
        if done_.get("user_settings") or runtime_ports.user_hooks_behind():
            user_update(left)
        save(j)
        return left, []
    pending: list[dict] = []
    if co.get("new") and j["answers"].get("checkout"):
        o, n = co["old"], co["new"]
        tops = [str(t) for t in _worktrees(pathlib.Path(hubconf.MAIN) / ".git")]
        errs: list[dict] = []
        pending = runtime_ports.folder_moved(o, n, user_files=True, apply=False, errors=errs)
        for t in tops:
            pending += runtime_ports.folder_moved(mp.rewrite(t, [(n, o)]), t, user_files=True, apply=False,
                                                  errors=errs)
        for why in entry_errors(errs):
            say(_("  ✗ {what}", what=why))
            left.append(why)
        if pending:
            say(_("  your coding agents' entries for the checkout's folders ({n}):", n=len(pending)))
            for r in pending:
                say(f"    {r.get('runtime')}: {r.get('file', '')}  {r['from']} -> {r['to']}")
            if ask(_("move them?")):
                files = sorted({r["file"] for r in pending if r.get("file")})
                # the files holding them, in the same save: a --resume after the move finds none pending (below)
                done_["entry_files"] = sorted(set(done_.get("entry_files") or []) | set(files))
                done_["folder_entries"] = True
                for f in files:
                    own(j, pathlib.Path(f), "user", [(o, n)])
                errs = []
                runtime_ports.folder_moved(o, n, user_files=True, errors=errs)
                for t in tops:
                    runtime_ports.folder_moved(mp.rewrite(t, [(n, o)]), t, user_files=True, errors=errs)
                for why in entry_errors(errs):
                    say(_("  ✗ {what}", what=why))
                    left.append(why)
                for f in files:
                    wrote(j, f)
                save(j)
            else:
                left.append(_("your coding agents' entries for the checkout"))
    # the user-level files: hooks through user-settings --update; any other old path by file and line. A file that holds
    # the per-folder entries is the step above's for the checkout's path (its own question, which may have been no):
    # here it is rewritten without that pair (journalled: a --resume finds none pending)
    owned = set(done_.setdefault("entry_files", [])) | {r["file"] for r in pending if r.get("file")}
    co_pair = (co["old"], co.get("new"))

    def pairs_for(f: str):
        return [x for x in pairs if x != co_pair] if f in owned else pairs
    hits = [h for f in runtime_ports.settings_files()
            for h in inv._file_hits(pathlib.Path(f), "owner's", _needles(pairs_for(f)))]
    # a forward run stopped inside the update: the owner's yes is in the journal, and the update runs again though no
    # old path may be left in the files to find (Codex's trust, written last)
    resuming = done_.get("user_settings") == "begun"
    if hits or resuming:
        if hits:
            say(_("  the platform's entries in your coding agents' user settings name the old paths:"))
            for h in hits:
                say(f"    {h['where']}: {h['what']}")
        if resuming or ask(_("update them?")):
            hit_files = list(dict.fromkeys(h["where"] for h in hits))
            # --update may write any of them (Codex's trust in config.toml, which names no path): each copied first
            files = list(dict.fromkeys([*hit_files, *runtime_ports.settings_files()]))
            for f in files:
                own(j, pathlib.Path(f), "user", pairs_for(f))
            done_["user_settings"] = "begun"
            save(j)
            bad = user_update(left)
            for f in hit_files:
                if (why := rewrite_user_file(pathlib.Path(f), pairs_for(f))):
                    say(_("  ✗ {what}", what=why))
                    left.append(why)
                    bad = True
            for f in files:
                wrote(j, f)
            if not bad:   # one left "begun" is done again by a --resume
                done_["user_settings"] = "done"
            save(j)
        else:
            left.append(_("your coding agents' user settings"))
    # the MCP server registered under the old name (the platform's own registration: the preflight refused any other),
    # registered again under the new one with init --register-mcp's command. The runtimes moved and which form each had
    # are journalled before the act (never its words); the files the tool's command may write are copied first, and
    # one it changes is marked changed (that command records no intent)
    moved = done_.get("mcp") if isinstance(done_.get("mcp"), list) else []
    found, unread = mcp_moves(src)
    for rt in sorted(unread):
        why = mcp_unread(rt, unread[rt])   # the preflight refused it; one unreadable since is left, never moved
        say(_("  ✗ {what}", what=why))
        left.append(why)
    if (moves := found):
        say(_("  the MCP server is registered as {old} in {tools}; registered again as {new}:", old=src,
              tools=", ".join(moves), new=dst))
        if ask(_("register it again?")):
            forms = done_.setdefault("mcp_form", {})
            regs = runtime_ports.mcp_registrations_everywhere()
            for rt in list(moves):
                got, bad = regs.get(rt) or ([], [])
                if (ub := [b for b in bad if b.get("scope") == "user"]):
                    why = mcp_unread(rt, "; ".join(b["why"][:300] for b in ub))
                    say(_("  ✗ {what}", what=why))
                    left.append(why)
                    moves.remove(rt)
                    continue
                rec = next((r for r in got if r.get("name") == src and r.get("scope") == "user"), None)
                # the same record checked whole, as the preflight did (a variable, a folder, a key it would lose), and
                # its form under either checkout path: the per-folder entries' step may have rewritten it already
                form = rec and own_mcp_form(rec, co["old"], co.get("new"))
                if not form:   # the preflight refused any other; one changed since is never moved on a guess
                    why = _("{tool}: the MCP server registered as {name} isn't the platform's own registration (its "
                            "command, environment or folder differ); remove it first, then register the platform's "
                            "own with {cli} init --register-mcp", tool=rt, name=src, cli=names.current("cli"))
                    say(_("  ✗ {what}", what=why))
                    left.append(why)
                    moves.remove(rt)
                    continue
                forms[rt] = form
            done_["mcp"] = sorted(set(moved) | set(moves))
            user_files = [pathlib.Path(f) for f in runtime_ports.settings_files()]
            for f in user_files:
                own(j, f, "user")
            before = {f: _sha_file(f) for f in user_files}
            save(j)
            for why in mcp_register_again(moves, src, dst):
                say(_("  ✗ {what}", what=why))
                left.append(why)
            # the tool's command records no intent: a file it changed is one the rollback turns back in place (the
            # contract, 2), never one whose new hash is taken for the migration's own
            for f in user_files:
                changed_unless_same(j, f, before[f])
        else:
            left.append(_("the MCP server registered as {name}", name=src))
    left += project_tool_files(j, pairs)
    # the owner's own files: config (services.tsv, the registry, notes), rules files' lines outside the platform's block
    cfg = hubconf.config_dir()
    changed_cfg = []
    for f, kind in unowned_files(plan):
        if kind not in ("owner", "rules") or f.is_symlink():
            continue
        text = inv._read_text(f)
        if text is None:
            continue
        spelled = f.is_relative_to(cfg)
        new = _env_spelling(mp.rewrite(text, pairs), False) if spelled else mp.rewrite(text, pairs)
        if new == text:
            continue
        say("".join(difflib.unified_diff(text.splitlines(True), new.splitlines(True), str(f), str(f), n=0)))
        if ask(_("change {file} so?", file=f)):
            rec = own(j, f, "owner", pairs)
            if spelled:
                rec["spelling"] = True
            inv.write_owned(f, new, mode=os.stat(f).st_mode & 0o7777)
            wrote(j, f)
            save(j)
            if spelled:
                changed_cfg.append(str(f.relative_to(cfg)))
        else:
            left.append(str(f))
    if changed_cfg:
        _commit_config("config: the owner's files name the new paths (migrate-names)", *changed_cfg)
    save(j)
    return left, changed_cfg


def project_tool_files(j: dict, pairs) -> list[str]:
    """The projects' own files in the coding agents' folders (a settings.json the platform doesn't render; names_inventory
    .tool_files): named by file and line only (they may hold a key), changed on one yes, each copied privately first
    (the contract). Returns what was left."""
    left: list[str] = []
    ndl = _needles(pairs)
    hits = [(f, h) for f, rendered in inv.tool_files(j["plan"]) if not rendered
            for h in inv._file_hits(f, "owner's", ndl)]
    if not hits:
        return left
    say(_("  your projects' own files in the coding agents' folders name the old paths:"))
    for f, h in hits:
        say(f"    {f}: {h['what']}")
    files = list(dict.fromkeys(f for f, _h in hits))
    if not ask(_("change them?")):
        return [str(f) for f in files]
    for f in files:
        if f.is_symlink() or not f.is_file():
            why = _("{file}: not a file of its own (a link); change it by hand", file=f)
            say(_("  ✗ {what}", what=why))
            left.append(why)
            continue
        own(j, f, "tool", pairs)
        if (why := rewrite_user_file(f, pairs)):
            say(_("  ✗ {what}", what=why))
            left.append(why)
        wrote(j, f)
        save(j)   # each as it is done
    return left


def entry_errors(errs: list[dict]) -> list[str]:
    """A coding agent's per-folder entries that couldn't be read or moved (an unusual settings file), said once each."""
    return list(dict.fromkeys(_("{tool}: its entries for the checkout's folder can't be moved: {error}",
                                tool=e["runtime"], error=e["error"][:300]) for e in errs))


def checkout_entry_errors(plan: dict) -> list[str]:
    """What would keep the per-folder entries of the checkout from moving (read only): the preflight refuses on it, and
    --verify fails on it while it lasts."""
    co = plan.get("checkout") or {}
    if not co.get("new"):
        return []
    errs: list[dict] = []
    runtime_ports.folder_moved(co["old"], co["new"], user_files=True, apply=False, errors=errs)
    return entry_errors(errs)


def undo_owner_files(j: dict) -> list[str]:
    """The owner's files the migration changed (config, rules files), back where the forward render found them, before
    the moves are undone (the contract, 3). The config files among them are journalled for the rollback's commit.
    Returns what was left."""
    pairs = rollback_pairs(j)
    cfg = hubconf.config_dir()
    at = {f: pathlib.Path(mp.rewrite(f, pairs)) for f, rec in (j.get("files") or {}).items() if rec["kind"] == "owner"}
    j["rollback_cfg"] = sorted({str(p.relative_to(cfg)) for p in at.values() if p.is_relative_to(cfg)}
                               | set(j.get("rollback_cfg") or []))
    return put_back_all(j, ("owner",), lambda f: at[f])


def _duplicate(path: pathlib.Path, text: str) -> str | None:
    """Why text can't be that file's (a key or table twice, which a JSON reader takes the last of and TOML refuses),
    else None. A file of another kind isn't parsed."""
    if path.suffix == ".json":
        def pairs_hook(items):
            seen = set()
            for k, _v in items:
                if k in seen:
                    raise ValueError(_("{key} twice", key=k))
                seen.add(k)
            return dict(items)
        try:
            json.loads(text, object_pairs_hook=pairs_hook)
        except ValueError as e:
            return str(e)
    elif path.suffix == ".toml":
        import tomllib
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            return str(e)
    return None


def rewrite_user_file(f: pathlib.Path, pairs) -> str | None:
    """f's old paths as the new ones, written only when the result is still a file of its kind (no key or table made
    twice) and f didn't change while it was being made (the coding agent's app writes these files as it runs). What
    was left, said; None when written or nothing to do."""
    for _try in range(3):
        try:
            text = inv.read_owned(f)
        except (OSError, UnicodeDecodeError) as e:
            return _("{file}: not rewritten, it can't be read ({error}); change it by hand", file=f,
                     error=getattr(e, "strerror", None) or type(e).__name__)
        new = mp.rewrite(text, pairs)
        if new == text:
            return None
        if _duplicate(f, new):   # its why may quote a key of the user's: the file only is named
            return _("{file}: not rewritten, it would no longer read; change it by hand", file=f)
        try:
            if inv.read_owned(f) != text:
                continue
        except (OSError, UnicodeDecodeError):
            continue
        inv.write_owned(f, new, mode=os.stat(f).st_mode & 0o7777)
        return None
    return _("{file}: not rewritten, it kept changing; run {cli} migrate-names --verify after changing it by hand",
             file=f, cli=names.current("cli"))


def user_update(left: list[str]) -> bool:
    """user-settings --update --every-runtime, then the hooks checked: every runtime's, wherever the owner installed
    them, current and trusted. What isn't, said and put in left; True when anything is."""
    # every runtime's, wherever the owner installed its hooks (the migration rewrote them all, runtime.installed or not)
    r = _hub("user-settings", "--update", "--every-runtime", write_only=False)
    out = []
    if r.returncode != 0:
        out.append(_("{cli} user-settings --update: {error}", cli=names.current("cli"),
                     error=(r.stderr or r.stdout).strip()[-300:]))
    out += [_("your coding agents' user settings: {what}", what=w) for w in runtime_ports.user_hooks_behind()]
    for why in out:
        say(_("  ✗ {what}", what=why))
        left.append(why)
    return bool(out)


def _sha_file(f: pathlib.Path) -> str | None:
    """f's content's sha256; None when it isn't there or can't be read."""
    try:
        return _sha_bytes(f.read_bytes())
    except OSError:
        return None


def _sha_bytes(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def mcp_moves(name: str) -> tuple[list[str], dict[str, str]]:
    """(the runtimes with an MCP server registered under name in the user's own settings, {runtime: why} for each
    whose user settings can't be read): one that can't be read is never taken for one with nothing registered (the
    migration's reader, runtime_ports.mcp_registrations_everywhere)."""
    regs = runtime_ports.mcp_registrations_everywhere()
    # user scope only: the tool's add and remove act there, and a local or project one is the owner's, never moved
    found = sorted(rt for rt, (got, _bad) in regs.items()
                   if any(r.get("name") == name and r.get("scope") == "user" for r in got))
    unread = {rt: "; ".join(b["why"][:300] for b in bad if b.get("scope") == "user")
              for rt, (_got, bad) in regs.items() if any(b.get("scope") == "user" for b in bad)}
    return found, unread


def mcp_unread(tool: str, why: str) -> str:
    return _("{tool}: its MCP registrations can't be read ({why}): the migration couldn't tell the platform's own "
             "from another; put it right first", tool=tool, why=why)


def _agenthub():
    import importlib.machinery
    import importlib.util
    spec = importlib.util.spec_from_loader("agenthub_cli", importlib.machinery.SourceFileLoader("agenthub_cli",
                                                                                                str(BIN / "agenthub")))
    ah = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ah)
    return ah


def mcp_register_again(runtimes: list[str], src: str, dst: str, one_done=lambda rt: None,
                       forms: dict | None = None, checkout: str | None = None) -> list[str]:
    """Each runtime's registration as dst made, then the one as src removed, with the tool's own commands (the ones
    init --register-mcp and uninstall run); one_done(runtime) once both are. Again after a stop between the two: a
    registration as dst already there isn't made again, and one as src already gone isn't removed. forms: per runtime,
    the form of the platform's own registration to make (the rollback's: the one the owner had, mcp_form, with the
    old checkout), else this release's command. What couldn't be done, said."""
    ah = _agenthub()
    presets = ah.agent_presets()
    out = []
    (dsts, unread_d), (srcs, unread_s) = mcp_moves(dst), mcp_moves(src)
    has_dst, has_src, unread = set(dsts), set(srcs), {**unread_d, **unread_s}
    for rt in runtimes:
        if rt in unread:   # what is registered couldn't be told: nothing made or removed on a guess
            out.append(mcp_unread(rt, unread[rt]))
            continue
        info = presets.get(rt) or {}
        if not (info.get("mcp_register") and info.get("mcp_unregister")) or not ah.agent_found(info):
            out.append(_("{tool}: its command to register an MCP server isn't there", tool=rt))
            continue
        reg = info["mcp_register"]
        add = ah.mcp_argv(reg, dst)
        if (form := (forms or {}).get(rt)) and "{cli}" in reg and checkout:
            # back: the platform's own registration in the form the owner had, not this release's command
            i = reg.index("{cli}")
            add = ah.mcp_argv(reg[:i], dst) + mcp_cli_words(form, checkout) + ah.mcp_argv(reg[i + 1:], dst)
        steps = [add] if rt not in has_dst else []
        steps += [ah.mcp_argv(info["mcp_unregister"], src)] if rt in has_src else []
        for argv in steps:
            r = _child(argv, env=ah.agent_env(info), capture_output=True, text=True)
            if r.returncode != 0:
                # its output said only (it may quote the registration's arguments); the journal has the tool and code
                say("  " + _("{tool}: {error}", tool=rt, error=(r.stderr or r.stdout).strip()[:300]))
                out.append(_("{tool}: its MCP command ended with exit {code}", tool=rt, code=r.returncode))
                break
        else:
            one_done(rt)
    return out


def apparmor_gap(py: str) -> str | None:
    """Linux, where AppArmor restricts user namespaces: the platform's profile (under either name) attached to another
    interpreter than py's realpath, which the sandbox would then be refused for. The owner's command to put it right;
    None when nothing needs doing (no restriction, no profile installed: doctor says that, or the same interpreter)."""
    if not sys.platform.startswith("linux"):
        return None
    import re
    import landlock_mounts as lm
    try:
        if lm.SYSCTL.read_text().strip() != "1":
            return None
    except OSError:
        return None
    attached = []
    for product in names.all("product"):
        try:
            text = (lm.APPARMOR_DIR / f"{product}-userns").read_text()
        except OSError:
            continue
        attached += re.findall(r'^profile \S+ "([^"]+)"', text, re.M)
    real = os.path.realpath(py)
    if not attached or real in attached:
        return None
    return _("the platform's AppArmor profile is for {was}, the new venv's interpreter is {now}; run once: {command}",
             was=", ".join(attached), now=real, command=lm.apparmor_command())


def _in_blocks(text: str, fn) -> str:
    """text with fn applied to each line inside the platform's block (either marker's spelling), the rest as it is."""
    begins = {names.block(x)[0] for x in names.all("marker")}
    ends = {names.block(x)[1] for x in names.all("marker")}
    out, inside = [], False
    for line in text.splitlines(keepends=True):
        if line.strip() in begins:
            inside = True
        out.append(fn(line) if inside else line)
        if line.strip() in ends:
            inside = False
    return "".join(out)

def _env_spelling(text: str, back: bool) -> str:
    """The platform's variables in an owner's file in the new spelling (or back)."""
    import re
    olds = sorted({names.env_old(x)[:-len(x)] for x in ("ROOT", "PROJECT")})
    if back:
        return text
    return re.sub(r"\b(?:" + "|".join(map(re.escape, olds)) + r")(?=[A-Z][A-Z_]*)", names.ENV_NEW, text)


def new_paths_in(f: pathlib.Path, news) -> list[str]:
    """The paths in f under a new path (an entry's folder, a hook's script): the paths only, never the rest of a line."""
    import re
    try:
        text = inv.read_owned(f)
    except (OSError, UnicodeDecodeError):
        return []
    out = []
    for new, _old in news:
        for m in re.finditer(re.escape(new) + r"(?![\w.-])[^\s\"',\]}]*", text):
            out.append(m.group(0))
    return list(dict.fromkeys(out))[:8]


def _needles(pairs):
    import re
    home = str(pathlib.Path.home())
    out = []
    for old, _new in pairs:
        forms = {old} | ({"~" + old[len(home):]} if old.startswith(home + "/") else set())
        out.append((old, re.compile("(?:" + "|".join(map(re.escape, sorted(forms, key=len, reverse=True)))
                                    + r")(?![\w.-])")))
    return out


def do_render(j: dict, back: bool = False) -> None:
    fd = take_lock(j)
    pairs = mp.pairs(j)
    if back:
        # the rollback has taken the moves out of done by now: the pairs it journalled when it began
        pairs = [(n, o) for o, n in rollback_pairs(j)]
    # the old command's wrapper (the new one is written by install-cli), and the units of the other spelling: in the
    # user's folder only install-cli's own (the preflight refuses anything else there, the contract, 6)
    if not back:
        for w in old_wrappers():
            own(j, w, "wrapper")
            w.unlink()
    units = Units()
    if not back:
        journal_hooks_path(j)
        for label in units.platform():
            if other_spelling(label):
                units.remove(label)
    _render(fd, [("init", "--scheduler-only"), ("config", "apply"), ("install-cli",)])
    if back:
        # after install-cli, which would rewrite an old-name wrapper there in its own words: the copy wins, byte for
        # byte and in its own mode (the contract, 6), over a wrapper of the platform's only (the platform's own folder
        # holds nothing else)
        for f in [f for f, rec in (j.get("files") or {}).items() if rec["kind"] == "wrapper"]:
            w = pathlib.Path(mp.rewrite(f, pairs))   # where it is now the moves are undone
            if w.parent != hubconf.cli_folder() and os.path.lexists(w) and upgrade.own_wrapper(w) is None:
                continue   # someone else's file there now: the look again names it (put_back)
            if _copy_of(f).is_file():
                inv.write_owned(w, _copy_of(f).read_bytes(), mode=j["files"][f].get("mode") or 0o755)
                j["files"].pop(f)
                save(j)
    if not back:
        _rewrite_settings(j, pairs)
        _commit_config("config: the settings name the new paths (migrate-names)", _settings_file(j).name)
    _git_configs(j, pairs, back)
    for link in repoint_links(j, pairs):
        say(_("  link re-pointed: {link}", link=link))
    sync_failed, failed_projects = [], []
    for p in j["plan"]["projects"]:
        ws = p["workspace"]
        if p.get("sandboxed"):
            # its repo is never the owner's to run git in (AGENTS.md): the rendered settings came with config apply,
            # and its own next session runs sync-local-setup inside its sandbox; the platform's block of its rules
            # files is rewritten here as text, no git
            _rewrite_rules_blocks(pathlib.Path(ws), pairs)
            continue
        if (why := sync_setup(p)):
            # back: what it renders (the project's tool settings, its rules block) may still name the new paths. Only
            # the project and the exit code are journalled (its output may hold anything)
            sync_failed.append(why)
            failed_projects.append(p["name"])
    left, changed_cfg = owners_class(j, pairs, back)
    # back: with what the rollback's first part left (the owner's files it was told no for), and the projects whose
    # setup couldn't be rendered again
    j["left"] = list(dict.fromkeys([*(j.get("rollback_left") or []), *left, *sync_failed])) if back else left
    if back:
        j["sync_failed"], j["sync_failed_projects"] = sync_failed, failed_projects
    if changed_cfg:
        # the owner's config changed (a registry run: line, services.tsv): what is rendered from it again, before start
        say(_("  your config changed: rendered again"))
        _render(fd, [("config", "apply")])


def sync_setup(p: dict) -> str | None:
    """sync-local-setup for a project that isn't sandboxed; what failed (the project and exit code only), else None."""
    ws = p["workspace"]
    r = _child([str(BIN / "sync-local-setup.sh"), ws], cwd=ws, capture_output=True, text=True)
    if r.returncode == 0:
        return None
    say("  " + _("sync-local-setup {project}: {error}", project=p["name"], error=(r.stderr or r.stdout).strip()[-300:]))
    return _("sync-local-setup {project}: exit {code}", project=p["name"], code=r.returncode)


def _render(fd: int, steps) -> None:
    # the registry's index names the config folder it was built from (.shared/registry: rebuilt)
    r = subprocess.run([*hubconf.launch(BIN / "registry.py"), "check", "--rebuild"], capture_output=True, text=True)
    if r.returncode != 0:
        raise Refuse(_("registry: {error}", error=(r.stderr or r.stdout).strip()[-600:]))
    for args in steps:
        r = _hub(*args, pass_fds=(fd,))
        if r.returncode != 0 and args != ("install-cli",):   # install-cli says 1 for a folder not on PATH
            raise Refuse(_("{cli} {args} failed: {error}", cli=names.current("cli"), args=" ".join(args),
                           error=(r.stderr or r.stdout).strip()[-600:]))
        if r.returncode != 0:
            say(_("  {cli} {args}: {error}", cli=names.current("cli"), args=" ".join(args),
                  error=(r.stderr or r.stdout).strip()[-600:]))


def _rewrite_rules_blocks(ws: pathlib.Path, pairs) -> None:
    """The old paths inside the platform's block of a project's rules files, as text (the lines outside it are the
    owner's: owners_class)."""
    rp = runtime_ports
    for n in rp.rules_file_names():
        f = ws / n
        if not f.is_file() or f.is_symlink():
            continue
        try:
            text = inv.read_owned(f)
        except (OSError, UnicodeDecodeError):
            continue   # refused by the preflight (unread); one made unreadable since is --verify's to name
        new = _in_blocks(text, lambda block: mp.rewrite(block, pairs))
        if new != text:
            inv.write_owned(f, new, mode=os.stat(f).st_mode & 0o7777)


# ---------- step 5: start and verify ----------

def do_start(j: dict) -> None:
    units = Units()
    keep = units.watchdog()
    started, failed = [], []
    for label in units.platform():
        if label in keep or owner_off(j, label):
            continue
        if (why := units.start(label)) is None:
            started.append(label)
        else:
            failed.append(f"{label}: {why}")
    for label in sorted(keep & set(units.platform())):
        units.stop(label)
        if (why := units.start(label)) is not None:
            failed.append(f"{label}: {why}")
    j["started"] = started
    j["start_failed"] = failed
    save(j)
    t0 = time.time()
    release(j)
    say(_("  {n} units started", n=len(started)))
    for f in failed:
        say(_("  ✗ {what}", what=f))
    if units.sim:
        return
    tick = hubconf.STATE / "scheduler-tick.json"
    end = time.monotonic() + TICK_WAIT_S
    while time.monotonic() < end:
        try:
            if tick.stat().st_mtime > t0 and not json.loads(tick.read_text()).get("running"):
                return
        except (OSError, ValueError):
            pass
        time.sleep(10)
    say(_("  no scheduler tick came in {minutes} minutes; doctor says why", minutes=TICK_WAIT_S // 60))


def bus_count(db: pathlib.Path) -> int | None:
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return con.execute("SELECT count(*) FROM events").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return None


def verify(j: dict | None) -> int:
    if j and "start" not in j["done"]:
        raise Refuse(_("the migration isn't through yet ({done} done): {cli} migrate-names --resume",
                       done=", ".join(j["done"]) or "-", cli=names.current("cli")))
    plan = j["plan"] if j else inv.layout()
    after = bool(j)
    hits = inv.scan(plan, after=after)
    bad = inv.blocking(hits, after=True) if after else [h for h in hits if h["cls"] != "history"]
    if j and plan["venv"].get("new"):
        old_py = plan["venv"]["old"]
        for _l, f in inv.unit_files(hubconf.STATE):
            text = inv._read_text(f) or ""
            if old_py + "/" in text:
                bad.append(inv.hit("rewritten", f, _("names the old venv's interpreter")))
    if j:
        bad += [inv.hit("unknown", where, what) for where, what in units_not_running(j)]
    if j and plan["venv"].get("new") and (gap := apparmor_gap(os.path.join(plan["venv"]["new"], mp.VENV_PY))):
        bad.append(inv.hit("unknown", "AppArmor", gap))
    if j and (j.get("answers") or {}).get("checkout") and "rollback" not in j:
        for e in checkout_entry_errors(plan):
            bad.append(inv.hit("unknown", "checkout", e))
    if j:
        # the platform's hooks in the user's settings: current, and trusted where the tool asks for it
        for why in runtime_ports.user_hooks_behind():
            bad.append(inv.hit("unknown", _("user settings"), why))
    if j and j.get("bus_events") is not None:
        n = bus_count(hubconf.bus_db())
        if n is None or n < j["bus_events"]:
            bad.append(inv.hit("unknown", hubconf.bus_db(),
                               _("the bus has {n} events; it had {was} before", n=n, was=j["bus_events"])))
    for h in bad:
        say(f"  ✗ [{h['cls']}] {h['where']}: {h['what']}")
    if bad:
        if j:
            j["status"] = "verify-failed"
            save(j)
        say(_("✗ {n} {n:place|places} still use the old names; put them right and run {cli} migrate-names --verify "
              "again, or --rollback", n=len(bad), cli=names.current("cli")))
        return FAILED
    kept = {}
    if j:   # a move the owner declined stays declined: layout() reads it from the stamp once the journal is gone
        for key in ("checkout", "origin"):
            if not (j.get("answers") or {}).get(key) and (old := (j["plan"].get(key) or {}).get("old")):
                kept[key] = old
    inv.write_stamp(upgrade.describe(), "migrate-names", kept)
    if j:
        j["status"] = "verified"
        mark_done(j, "verify")
    say(_("✓ nothing is found by the old names any more (the links stay until {cli} migrate-names --finish)",
          cli=names.current("cli")))
    return OK


# ---------- the dry run ----------

CLASS_TEXT = {
    "moved": _("moved"), "rewritten": _("rewritten by the platform"), "rebuilt": _("rebuilt"),
    "owner's": _("yours: shown and asked"), "foreign": _("not the platform's: left, for you to look at"),
    "history": _("kept"), "unknown": _("refuses"),
}


def units_not_running(j: dict) -> list[tuple[str, str]]:
    """(where, why) of each unit of the platform's that isn't running as it should: one stopped for the migration that
    isn't there again (in either spelling), one there that the service manager doesn't run (the watchdog included,
    save the ones the owner had stopped), one whose start failed. The same for --verify, a rollback's end and its
    look again."""
    units = Units()
    there = set(units.platform())
    out = []
    for label in j.get("units") or []:
        if not any(s in there for s in names.unit_spellings(label)):
            out.append((str(inv.unit_folder() / label), _("a unit stopped for the migration isn't there again")))
    for label in sorted(there):
        if other_spelling(label) or owner_off(j, label):
            continue
        if (on := units.loaded(label)) is None:
            out.append((label, _("the service manager didn't answer whether it runs")))
            continue
        if on:
            continue
        why = next((f for f in j.get("start_failed") or [] if f.startswith(label + ":")), "")
        out.append((label, _("the service manager doesn't run it: {why}", why=why or "-")))
    for f in j.get("start_failed") or []:
        if f.split(":", 1)[0] not in there:
            out.append((f.split(":", 1)[0], _("the service manager doesn't run it: {why}", why=f)))
    return out


def show_plan(plan: dict, hits: list[dict]) -> None:
    say(_("The folders that move:"))
    for key, old, new in inv.moving(plan):
        say(f"  {key}: {old} -> {new}")
    if plan["settings"].get("new"):
        say(f"  settings: {plan['settings']['old']} -> {plan['settings']['new']}")
    for key in ("checkout", "origin", "instance", "bus", "evals"):
        e = plan.get(key) or {}
        if e.get("old") and not e.get("new"):
            say(_("  {key}: {path} keeps its name", key=key, path=e["old"]))
    by: dict[str, list[dict]] = {}
    for h in hits:
        by.setdefault(h["cls"], []).append(h)
    for cls in inv.CLASSES:
        if by.get(cls):
            say(f"\n{cls} ({CLASS_TEXT[cls]}):")
            for h in by[cls]:
                say(f"  {h['where']}: {h['what']}")
    if (gap := apparmor_gap(sys.executable)):
        say("\n" + gap)
    if (s := inv.secrets_note(plan)):
        say("\n" + _("Secret files are never read, so a path in one can't be found; look at these yourself:"))
        for name in s:
            say(f"  {name}")


# ---------- the commands ----------

def run_steps(j: dict) -> int:
    """From the first step not done, as far as this process goes."""
    table = {
        "stop": do_stop, "repos": do_repos,
        "bus": lambda j: do_folder(j, "bus"), "evals": lambda j: do_folder(j, "evals"),
        "settings": do_settings, "instance": do_instance, "checkout": do_checkout, "origin": do_origin,
        "venv": do_venv, "render": do_render, "start": do_start,
    }
    for step in STEPS:
        if step in j["done"]:
            continue
        if step == "render" and not fresh_process(j):
            # steps 4 and 5 from a fresh process on the new checkout and venv
            co = inv.here(j["plan"], "checkout", "checkout" in j["done"])
            exec_fresh(j, "--resume", co, pin_old=False)
        if step == "verify":
            say(_("Verifying:"))
            return verify(j)
        say(_("{step}:", step=step))
        begin(j, step)
        if step == "stop" and not j["done"]:
            try:
                do_stop(j)
            except Refuse as e:
                # nothing has moved: the stop itself is rolled back, and the platform runs as before. A unit that
                # doesn't start again keeps the migration open (running, the stop not done): --rollback starts it
                if (failed := undo_stop(j)):
                    raise Refuse("\n".join([str(e), _("these units didn't start again: {units}; {cli} migrate-names "
                                                       "--rollback starts them", units="; ".join(failed),
                                                       cli=names.current("cli"))])) from None
                j["status"] = "rolled-back"
                save(j)
                raise
            mark_done(j, step)
            stop_point(step)
            continue
        try:
            table[step](j)
        except Refuse as e:
            raise stopped_refusal(j, step, e) from None
        mark_done(j, step)
        stop_point(step)
    return OK


def resume_cmd(j: dict) -> str:
    """The command that goes on with the migration, by its full path (as the watchdog's resume_cli): the checkout that
    holds it now, new or old, else this one's. A stop between the checkout's rename and its link leaves the bare name
    on PATH pointing at a folder that isn't there."""
    co = (j.get("plan") or {}).get("checkout") or {}
    for d in (co.get("new"), co.get("old"), str(hubconf.MAIN)):
        if d and (pathlib.Path(d) / "bin" / names.current("cli")).is_file() and not pathlib.Path(d).is_symlink():
            return str(pathlib.Path(d) / "bin" / names.current("cli"))
    return str(pathlib.Path(hubconf.MAIN) / "bin" / names.current("cli"))


def stopped_refusal(j: dict, step: str, e: Refuse) -> Refuse:
    """A step refused after the stop: what refused, then that the platform stays stopped and how to go on or back."""
    cli = resume_cmd(j)
    return Refuse("\n".join([str(e), _("The platform stays stopped (step {step} not done). Put that right, then run "
                                       "{resume}, or {rollback} to go back.", step=step,
                                       resume=f"{cli} migrate-names --resume", rollback=f"{cli} migrate-names --rollback")]))


def cmd_apply() -> int:
    take_run_lock(None)
    if mp.migration_open():
        raise Refuse(_("a migration has begun already: {cli} migrate-names --resume, or --rollback",
                       cli=names.current("cli")))
    plan = inv.layout()
    if inv.stamp() and not inv.moving(plan) and not plan["settings"].get("new"):
        say(_("this instance is migrated already"))
        return OK
    hits = inv.scan(plan)
    if (why := preflight(plan, hits, fresh=True)):
        raise Refuse("\n  ".join([_("refused:"), *why]))
    if not inv.moving(plan) and not plan["settings"].get("new") and not [h for h in hits if h["cls"] != "history"]:
        return verify(None)
    show_plan(plan, hits)
    answers = {"checkout": False, "origin": False}
    if plan["checkout"].get("new"):
        answers["checkout"] = ask(_("move the checkout {old} to {new}?", old=plan["checkout"]["old"],
                                    new=plan["checkout"]["new"]))
    if plan["origin"].get("new"):
        answers["origin"] = ask(_("rename its origin {old} to {new}?", old=plan["origin"]["old"],
                                  new=plan["origin"]["new"]))
    if not answers["checkout"]:
        plan["checkout"]["new"] = None
    if not answers["origin"]:
        plan["origin"]["new"] = None
    if not ask(_("stop everything now and migrate (a few minutes)?")):
        return REFUSED
    j = {"status": "running", "plan": plan, "answers": answers, "done": [], "instance": plan["instance"]["old"],
         "bus_events": bus_count(hubconf.bus_db()), "started_at": time.time()}
    # the copies folder starts empty: nothing of an earlier, closed run's (a copy or an intent) is taken for this one's
    drop_copies()
    save(j)
    os.chdir(pathlib.Path.home())
    return run_steps(j)


def cmd_resume() -> int:
    j = journal()
    if j.get("status") in ("finished", "rolled-back", "rolled-back-except"):
        raise Refuse(_("the migration is {status}; nothing to resume", status=j["status"]))
    if j.get("rollback"):
        raise Refuse(_("a rollback has begun: {cli} migrate-names --rollback", cli=names.current("cli")))
    if "rollback_pairs" in j:   # what an abandoned rollback left
        abandon_rollback(j)
    if j.get("status") == "verify-failed" or "start" in j["done"]:
        return verify(j)
    if "stop" in j["done"] and not holds_lock(j):
        # an interrupted run's process is gone, and its lock with it: stop again before going on
        if (s := sessions_open()):
            raise Refuse(_("sessions are open: {sessions}; close them first", sessions=", ".join(s[:8])))
        say(_("stop (again):"))
        try:
            do_stop(j)
        except Refuse as e:
            raise stopped_refusal(j, "stop", e) from None
    return run_steps(j)


def rollback_state(j: dict) -> str:
    parts = []
    if j.get("rollback_undone"):
        parts.append(_("the rollback has undone {what}", what=", ".join(j["rollback_undone"])))
    if j.get("doing") not in (None, "stop"):
        parts.append(_("the migration's step {step} was left half done", step=j["doing"]))
    return "; ".join(parts)


def abandon_rollback(j: dict) -> None:
    """A rollback given up before it undid anything: its state goes with it (a --resume, or a later --rollback, works from
    what the forward run has done then)."""
    j.pop("rollback", None)
    j.pop("rollback_pairs", None)
    j.pop("rollback_undone", None)
    save(j)


def cmd_rollback() -> int:
    j = journal()
    if j.get("status") == "finished" or j.get("finishing"):
        raise Refuse(_("the migration is finished (the links and the old venv are gone): it can't be rolled back"))
    if j.get("status") == "rolled-back":
        say(_("rolled back already"))
        return OK
    if j.get("status") == "rolled-back-except":
        return recheck_left(j)
    plan = j["plan"]
    if j.get("rollback") != "paths-undone":
        stopping = "stop" in j["done"] or j.get("doing") == "stop"
        # refused before anything is journalled: a refusal here leaves --resume open
        if stopping and (s := sessions_open()):
            raise Refuse(_("sessions are open: {sessions}; close them first", sessions=", ".join(s[:8])))
        if j.get("rollback") != "begun":
            # the moves to undo, from what the forward run has done by now (never a list an abandoned rollback left)
            j["rollback_pairs"] = mp.pairs(j)
        j["rollback"] = "begun"
        save(j)
        if stopping:
            say(_("stop (again):"))
            try:
                do_stop(j)
            except Refuse as e:
                if not layout_runs(j):
                    # half undone, or a step of the forward run half done: a unit started now would make what the
                    # moves left behind (a fresh bus at a path the settings name already) and the next rollback would
                    # take it for the real one. The platform stays stopped. A rollback that has undone something
                    # stays begun; one that hasn't is given up, so --resume stays open as well.
                    if j.get("rollback_undone"):
                        how = _("End what still runs, then run {command} again; it goes on from there",
                                command=rollback_cmd(j))
                    else:
                        abandon_rollback(j)
                        how = _("End what still runs, then run {command} again, or --resume", command=rollback_cmd(j))
                    raise Refuse("\n".join([str(e), _("the platform stays stopped: {state}. {how}",
                                                       state=rollback_state(j), how=how)])) from None
                # the platform runs on as the migration left it (the links keep the old paths working); the rollback
                # can be run again once what still runs has ended
                undo_stop(j)
                abandon_rollback(j)
                raise
        # the folders' old places free before anything is undone: a refusal here changes nothing (the settings would
        # otherwise already name an old place something else holds)
        for key in ("evals", "bus"):
            if key in j["done"] or j.get("doing") == key:
                if (why := folder_back_blocked(j, key)):
                    if j.get("rollback_undone"):
                        why = "\n".join([why, _("The platform stays stopped: {state}", state=rollback_state(j))])
                    elif not layout_runs(j):
                        # a step of the forward run half done: no unit is started on it (as for a refused stop); given
                        # up, so --resume stays open too
                        abandon_rollback(j)
                        why = "\n".join([why, _("The platform stays stopped: {state}. Nothing is undone: --resume "
                                                 "would go on with the migration instead", state=rollback_state(j))])
                    else:
                        # nothing undone, on a layout the units run on: started again (the stop above stopped them)
                        # and given up, so --resume stays open too
                        if stopping:
                            undo_stop(j)
                        abandon_rollback(j)
                        why = "\n".join([why, _("Nothing is undone, and the platform runs again as the migration left "
                                                 "it: --resume would go on with the migration instead")])
                    raise Refuse(why)
        # what needs the platform's code, at the places as they are now
        if "render" in j["done"] or j.get("doing") == "render":
            undoing(j, "owner_files")
            j["rollback_left"] = undo_owner_files(j)
            save(j)
        for step in ("settings", "evals", "bus", "repos"):
            if step in j["done"] or j.get("doing") == step:
                say(_("undo {step}:", step=step))
                undoing(j, step)
                {"settings": undo_settings, "evals": lambda j: undo_folder(j, "evals"),
                 "bus": lambda j: undo_folder(j, "bus"), "repos": lambda j: do_repos(j, back=True)}[step](j)
                j["done"] = [s for s in j["done"] if s != step]
                save(j)
        if j.get("rollback_cfg"):
            _commit_config("config: the owner's files back as they were (migrate-names --rollback)",
                           *j["rollback_cfg"])
        # the moves themselves: plain renames, then the old checkout's code takes over
        say(_("undo the moves:"))
        undoing(j, "moves")
        undo_venv(j)
        old_co = plan["checkout"]["old"]
        undo_origin_paths(j, inv.here(plan, "checkout", "checkout" in j["done"]))
        undo_checkout_paths(j)
        undo_instance_paths(j, old_co)
        j["done"] = [s for s in j["done"] if s not in ("venv", "origin", "checkout", "instance", "render", "start",
                                                        "verify")]
        j["rollback"] = "paths-undone"
        j.pop("doing", None)
        save(j)
        exec_fresh(j, "--rollback", pathlib.Path(old_co), pin_old=True)
    # on the old checkout and venv: render back, start. First the bus, which nothing has written since the stop: one
    # with fewer events than the migration began with is not the platform's (made empty where the settings pointed
    # while the real one sat at the other path), and success is never claimed over it.
    write_mark()
    if j.get("bus_events") is not None:
        db = hubconf.bus_db()
        n = bus_count(db) if db.exists() else None
        if n is None or n < j["bus_events"]:
            raise Refuse(_("the bus at {path} has {n} events; it had {was} when the migration began. The platform "
                           "stays stopped: find the real bus (the plan's bus path, old or new: {paths}), put it at "
                           "{path}, then run {command} again",
                           path=db, n="-" if n is None else n, was=j["bus_events"],
                           paths=", ".join(x for x in (plan["bus"].get("old"), plan["bus"].get("new")) if x),
                           command=rollback_cmd(j)))
    say(_("render (back):"))
    j["done"] = [s for s in j["done"] if s != "render"]
    try:
        do_render(j, back=True)
    except Refuse as e:
        raise Refuse("\n".join([str(e), _("The platform stays stopped. Put that right, then run {command} again",
                                          command=rollback_cmd(j))])) from None
    if plan["checkout"].get("new") and j["answers"].get("checkout"):
        # the coding agents' records of the folders the forward run moved, and only those
        errs: list[dict] = []
        for o, n in j.get("records_moved") or []:
            runtime_ports.folder_moved(n, o, errors=errs)
        for e in errs:
            say(f"  {records_left(e)}")
            j["left"] = [*(j.get("left") or []), records_left(e)]
        j["records_left"] = bool(errs)   # --verify moves them again
        # a folder made under the new checkout after the migration (a new worktree) was never journalled: its records
        # stay under its new path, which no folder has now
        say(_("  your coding agents' records of folders made under {new} after the migration (a new worktree's "
              "sessions) stay under that path: not lost, but no folder opens them now",
              new=plan["checkout"]["new"]))
    # the instance is back on the old names: a stamp the verify wrote would tell later releases it isn't
    hubconf.migrated_stamp().unlink(missing_ok=True)
    say(_("start:"))
    do_start(j)
    # what was said and passed over, with the same look --verify and --rollback take again: each kind on the list is
    # one that look finds, so a look with nothing changed finds it still
    # the first pass's own reasons only where the look can't find them again (a project whose setup couldn't be
    # rendered): a file it left and the look then put back is no longer left
    j["left"] = list(dict.fromkeys([*(j.get("sync_failed") or []), *leftovers(j)]))
    # never "rolled back" over what was left: said, and kept as the status --rollback and --verify report
    j["status"] = "rolled-back-except" if j.get("left") else "rolled-back"
    j["done"] = []
    save(j)
    say_notes(j)
    if j.get("left"):
        return say_left(j)
    drop_copies()
    say(_("✓ rolled back: everything is where it was"))
    return OK


def say_notes(j: dict) -> None:
    """The notes (the contract, 4): files changed since the migration, their paths turned back in place. Said; they
    don't keep the rollback from being done."""
    if j.get("notes"):
        say(_("notes (files changed since the migration, turned back in place; look at them if you like):"))
        for what in j["notes"]:
            say(f"  - {what}")


def say_left(j: dict) -> int:
    say(_("rolled back, except (change these by hand):"))
    for what in j.get("left") or []:
        say(f"  - {what}")
    return FAILED


def leftovers(j: dict) -> list[str]:
    """What a rollback left, looked for again on the instance as it is: a user-level file or an owner's file still
    naming a new path, the MCP server still under the new name where the migration moved it, the platform's hooks in
    the user's settings not current, a unit of the platform's not running."""
    news = [(n, o) for o, n in (j.get("rollback_pairs") or [])]
    ndl = _needles(news)
    out = []
    # the user-level files: the preflight refused a migration while any of them named a new path, so any one is left;
    # save the coding agent's per-folder entries for folders under the new checkout, made after the migration (a
    # session opened there): those stay under that path, as the rollback says, a note (the contract, 4)
    co = (j.get("plan") or {}).get("checkout") or {}
    made = None
    for f in runtime_ports.settings_files():
        hits = inv._file_hits(pathlib.Path(f), "owner's", ndl)
        if hits and made is None:
            made = {r["from"] for r in runtime_ports.folder_moved(co["new"], co["old"], user_files=True, apply=False,
                                                                 errors=[]) if r.get("file") and r.get("from")} \
                if co.get("new") and co.get("old") else set()
        if hits and not any(h.get("unread") for h in hits) and made and only_entries(pathlib.Path(f), made, ndl):
            note = _("{file}: your coding agents' entries for folders under {new} made after the migration stay under "
                     "that path", file=f, new=co["new"])
            if note not in (j.get("notes") or []):
                j.setdefault("notes", []).append(note)
            continue
        for h in hits:
            out.append(_("{file} names a new path ({what})", file=f, what=h["what"]))
    # the files the rollback couldn't put back, still journalled with their copies: put back again, by the same rule
    # (put_back) where they are now, back at the old paths; what is still left stays on the list (a file that is gone
    # until it is there again)
    cfg = hubconf.config_dir()
    out += commit_recheck_cfg(j)   # what a look stopped before its commit wrote
    for f in list(j.get("files") or {}):
        at = pathlib.Path(mp.rewrite(f, news))
        rel = str(at.relative_to(cfg)) if j["files"][f]["kind"] == "owner" and at.is_relative_to(cfg) else None
        if rel and rel not in j.setdefault("recheck_cfg", []):
            # journalled before it may be written: a stop between the write and the commit still commits it next time
            j["recheck_cfg"].append(rel)
            save(j)
            before = _sha_file(at)
        else:
            rel = None
        note, why = put_back(j, f, at)
        if rel and _sha_file(at) == before:
            j["recheck_cfg"].remove(rel)   # not written: nothing to commit
            save(j)
        if why:
            j["files"][f]["why"] = why
            out.append(why)
            save(j)
            continue
        if note:
            j.setdefault("notes", []).append(note)
        j["files"].pop(f)
        save(j)
    out += commit_recheck_cfg(j)
    moved = (j.get("owners") or {}).get("mcp")
    if isinstance(moved, list) and moved:
        found, unread = mcp_moves(names.new("cli"))
        if (still := sorted(set(found) & set(moved) - set(unread))):
            out.append(_("the MCP server registered as {name} in {tools}", name=names.new("cli"), tools=", ".join(still)))
        out += [mcp_unread(rt, unread[rt]) for rt in sorted(set(unread) & set(moved))]
    out += [_("your coding agents' user settings: {what}", what=w) for w in runtime_ports.user_hooks_behind()]
    if j.get("records_left"):
        # the coding agents' records the rollback couldn't move back: moved again (a record already back is left
        # alone), and what still fails is still left
        errs: list[dict] = []
        for o, n in j.get("records_moved") or []:
            runtime_ports.folder_moved(n, o, errors=errs)
        out += [records_left(e) for e in errs]
        j["records_left"] = bool(errs)
    # what the platform renders and writes (links, repos' configs, rules blocks, units, wrappers, the projects' tool
    # settings and hooks), looked at where the rollback put it back, as --verify looks at it after the forward run
    for h in inv.scan(j["plan"], back=ndl):
        out.append(_("{file} names a new path ({what})", file=h["where"], what=h["what"]))
    out += [f"{where}: {what}" for where, what in units_not_running(j)]
    return list(dict.fromkeys(out))


def commit_recheck_cfg(j: dict) -> list[str]:
    """The owner's config files the look again wrote (journalled in recheck_cfg before each write), as the rollback's
    are: committed, and what is rendered from it rendered again (the contract, 4); then the list cleared. What failed,
    said (the list kept for the next look)."""
    if not j.get("recheck_cfg"):
        return []
    _commit_config("config: the owner's files back as they were (migrate-names --rollback)", *j["recheck_cfg"])
    r = _hub("config", "apply", write_only=False)
    if r.returncode != 0:
        return [_("{cli} {args}: {error}", cli=names.current("cli"), args="config apply",
                  error=(r.stderr or r.stdout).strip()[-300:])]
    j["recheck_cfg"] = []
    save(j)
    return []


def only_entries(f: pathlib.Path, keys: set[str], ndl) -> bool:
    """f names a new path only as these entry keys (each a JSON string, as the tool writes it)."""
    try:
        text = inv.read_owned(f)
    except (OSError, UnicodeDecodeError):
        return False
    for k in keys:
        for spelled in (json.dumps(k), json.dumps(k, ensure_ascii=False)):
            text = text.replace(spelled + ":", "")
    return not inv.find(text, ndl)


def records_left(e: dict) -> str:
    return _("{tool}: its records of the checkout's folder weren't moved back: {error}", tool=e["runtime"],
             error=e["error"][:300])


def recheck_left(j: dict) -> int:
    """--verify and --rollback after a rollback that left something: looked for again; nothing left moves the status to
    rolled-back."""
    said = len(j.get("notes") or [])
    # the projects whose setup the rollback couldn't render again (the look can't find that): rendered again, and the
    # ones that still fail kept
    still, failed = [], []
    for p in j["plan"].get("projects") or []:
        if p["name"] in (j.get("sync_failed_projects") or []) and (why := sync_setup(p)):
            still.append(why)
            failed.append(p["name"])
    j["sync_failed"], j["sync_failed_projects"] = still, failed
    j["left"] = list(dict.fromkeys([*still, *leftovers(j)]))
    if (new := (j.get("notes") or [])[said:]):
        say_notes({"notes": new})
    if not j["left"]:
        j["status"] = "rolled-back"
        save(j)
        drop_copies()
        say(_("✓ rolled back: nothing is left"))
        return OK
    save(j)
    return say_left(j)


def rollback_cmd(j: dict) -> str:
    """The command that runs the rollback again from where it stopped: the old checkout's own, by its path (it works
    before the checkout is back too, through the link the move left; the bare name may not be on PATH then)."""
    return str(pathlib.Path(j["plan"]["checkout"]["old"]) / "bin" / names.current("cli")) + " migrate-names --rollback"


def cmd_finish() -> int:
    j = journal()
    if not j.get("finishing"):
        if j.get("status") != "verified" or "start" not in j["done"]:
            raise Refuse(_("finish only after a verified migration ({cli} migrate-names --verify)",
                           cli=names.current("cli")))
        if verify(j) != OK:
            return FAILED
    plan = j["plan"]
    started = j.get("started_at") or 0
    mine = _ancestors()
    for pid, (_pp, cmd) in _ps().items():
        if pid not in mine and any(o + "/" in cmd for o, _n in mp.pairs(j)) and _started_before(pid, started):
            raise Refuse(_("pid {pid} started before the migration and names an old path: {command}", pid=pid,
                           command=cmd[:160]))
    # journalled before the links and the old venv go: past this point there is no going back, only --finish again
    j["finishing"] = True
    save(j)
    for key, old, _new in inv.moving(plan):
        if key != "venv" and os.path.islink(old):
            os.unlink(old)
            say(_("  link removed: {path}", path=old))
    v = plan["venv"]
    if v.get("new") and os.path.isdir(v["old"]) and not os.path.islink(v["old"]):
        shutil.rmtree(v["old"])
        say(_("  old venv removed: {path}", path=v["old"]))
    # what named a link by its path (a sandbox's deny of every entry under git_origin) is rendered again
    r = _hub("config", "apply", write_only=False)
    if r.returncode != 0:
        say(_("  {cli} {args}: {error}", cli=names.current("cli"), args="config apply",
              error=(r.stderr or r.stdout).strip()[-600:]))
    rc = verify(j)
    if rc == OK:
        j["status"] = "finished"
        save(j)
        drop_copies()
    return rc


def _started_before(pid: int, t: float) -> bool:
    """The process started before t (ps's elapsed time, [[dd-]hh:]mm:ss, which both systems' ps print)."""
    r = subprocess.run(["ps", "-o", "etime=", "-p", str(pid)], capture_output=True, text=True)
    text = r.stdout.strip()
    try:
        days, _sep, rest = text.rpartition("-")
        secs = 0
        for part in rest.split(":"):
            secs = secs * 60 + int(part)
        secs += int(days or 0) * 86400
    except ValueError:
        return True   # can't be told: as if it did
    return time.time() - secs < t


def cmd_dry_run() -> int:
    try:
        j = mp.read_journal()
    except ValueError as e:
        raise Refuse(_("the journal {journal} can't be read: {error}", journal=mp.journal_path(), error=e)) from None
    if j and mp.migration_open():
        say(_("a migration has begun ({status}; done: {done}): {cli} migrate-names --resume, or --rollback",
              status=j.get("status"), done=", ".join(j.get("done") or []) or "-", cli=names.current("cli")))
        return OK
    plan = inv.layout()
    hits = inv.scan(plan)
    show_plan(plan, hits)
    why = preflight(plan, hits, fresh=True)
    if why:
        say("\n" + _("It would refuse now:"))
        for w in why:
            say(f"  {w}")
        return REFUSED
    say("\n" + _("Nothing refuses: {cli} migrate-names --apply does it, with every session closed",
                 cli=names.current("cli")))
    return OK


def terminal_check() -> None:
    if (r := owner_terminal.refusal()):
        raise Refuse(_("run it from a plain terminal, not from {where}", where=r))


def main(argv: list[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        print(_(__doc__))
        return 0
    arm_crash_points()
    mp.record_intents()   # each write of a file with a private copy records its hash first (the contract, 2)
    flags = {a for a in argv if a.startswith("--")}
    known = {"--apply", "--resume", "--rollback", "--finish", "--verify"}
    if flags - known or len(flags) > 1 or len(argv) != len(flags):
        print(_(__doc__), file=sys.stderr)
        return 2
    try:
        if "--apply" in flags:
            return cmd_apply()
        if flags & {"--resume", "--rollback", "--finish", "--verify"}:
            terminal_check()
            try:
                held = mp.read_journal()
            except ValueError:
                held = None
            take_run_lock(held)
        if "--resume" in flags:
            return cmd_resume()
        if "--rollback" in flags:
            return cmd_rollback()
        if "--finish" in flags:
            return cmd_finish()
        if "--verify" in flags:
            j = mp.read_journal()
            if j and j.get("status") == "rolled-back-except":
                return recheck_left(j)
            if j and j.get("status") in ("rolled-back", "finished"):
                j = None   # nothing open: the instance as it is now
            return verify(j)
        return cmd_dry_run()
    except Refuse as e:
        print(f"{names.current('cli')} migrate-names: {e}", file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
