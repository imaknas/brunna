#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""A branch call's whole chain, neutral (docs/design/delegated-branches.md D6): one cap-runner job, whose process this is.
The platform runs each step itself, in order: the base's tests before the task, the export and the agent's run, the
commit, the graded tests, the fix rounds, the review. No step is an agent calling an agent.

  delegate_chain.py run <folder>     the chain of the call kept in <folder>, from its first unfinished step; stdout is
                                     the result's JSON, stderr what it is doing. Exit 0: a commit stands on the call's
                                     branch (its tests or its review may still say no: the result does); 1: none, or
                                     only what a run that was cut off had written (partial in the result)

  refusal(project, name) → str|None  why this project's branch call can't run at all, asked before anything is queued
  create(project, id, …) → folder    the call kept in platform state (<state>/cap-runner/<project>/<id>.branch), where no
                                     project writes; Exists when the id has run
  agent_seconds(folder)              what its agent runs took, a cut one's included: what its minutes are settled with
  clean(folder)                      what a run that was killed left: the processes of the call and those working in its
                                     exports, then the exports
  prune(days)                        finished calls older than days: the branch, when it is still at the commit the
                                     platform made and nobody has it checked out, then the record

A restarted runner starts the same folder again; one process at a time has it (its lock). state.json holds the steps done
and what they gave; an agent run a restart cut runs again in a fresh export, its time counted once more. Each commit is
recorded (made) before the branch is put at it: a tip that is one of them is the platform's and is taken from there, any
other is someone's own and is never graded, returned or removed as the call's. A finished call's result is kept
(result.json), so one that ended while no runner ran is still handed over. The call's paths:, tier and review are read from the registry once, when it is taken: a letter that changes them meanwhile
changes the next call.
"""
from __future__ import annotations

import contextlib
import fcntl
import functools
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import delegate  # noqa: E402
import delegate_baseline  # noqa: E402
import delegate_fix  # noqa: E402
import delegate_review  # noqa: E402
import delegate_setup  # noqa: E402
import delegate_show  # noqa: E402
import delegate_tests  # noqa: E402
import hubconf  # noqa: E402
import i18n  # noqa: E402
import proc_tree  # noqa: E402

_ = i18n.domain(__file__)

DIR = hubconf.STATE / "cap-runner"
SUFFIX = ".branch"
POINT = "project-branch"
STEPS = ("prepare", "implement", "grade", "fix", "review")
RUN_MARGIN_S = 120        # past the declared timeout, for llm.py to end the run itself
KEEP_DAYS = 14            # a branch nobody merged, and its record (D5, Cleanup)
STOP = "stop"             # in the call's folder, written by the runner: why it is stopped (ASKED or LIMIT); a stop
ASKED, LIMIT = "asked", "limit"   # without it is a restart's, and is gone on from (W1)
LOCK_WAIT_S = 30
CHECKS_S = 1800           # the safety checks a merge voided, run again before the agent (checked)
MAX_STARTS = 4            # a chain that keeps being cut is given up
TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)(test_[^/]*|conftest\.py|[^/]*[._-](test|spec)\.[^/]+)$")


class Exists(Exception):
    """This id has already run."""


class Failed(Exception):
    """The call ends here, with the reason, for people: with no commit, or with a cut run's, marked (partial)."""


class Stopped(BaseException):
    """The chain was told to stop: by the runner (STOP says why), or the machine going down. Not an Exception: no step's own handling takes it for its failure."""


# ---------- what the runner asks ----------

def refusal(project: str, name: str) -> str | None:
    """Why this branch call can't run here, whatever its brief: the project is sandboxed, or the runtime the owner's pin
    gives it doesn't run in an export, or its review has no model it may use (said before the agent's run, not after)."""
    import llm
    import registry
    import runtime_ports
    doc = hubconf.projects().get(project) or {}
    if registry.sandbox_enforced(doc):
        return _("{project} is sandboxed: branch calls run only for projects that aren't", project=project)
    spec = llm.points()["points"][POINT]
    rt = llm.call_runtime(POINT, spec, f"{project}/{name}") or runtime_ports.default_name()
    if (why := llm.unknown_runtime(rt)):
        return why
    if (why := runtime_ports.works_in_refusal(rt, POINT, spec)):
        return why
    review = ((doc.get("agents") or {}).get(name) or {}).get("review")
    if review != registry.NO_REVIEW and (why := llm.project_call_refusal(project, review)):
        return _("its review can't run: {why}", why=why)
    return None


def checked(runtime: str, say=lambda text: None) -> str | None:
    """None once a branch call may run on this runtime's binary, else why not. A merge of the platform's own code voids the passes
    its safety checks left (the adapter's branch_refusal): they are run again here (update-runtimes.py --branch, once however many
    calls ask, and not one that failed on this very code), instead of refusing the call after its base's tests."""
    import conformance
    import runtime_ports
    mod = runtime_ports._module(runtime)
    if not callable(getattr(mod, "branch_refusal", None)):
        return None

    def refused() -> str | None:
        try:
            return mod.branch_refusal(mod.binary())   # asked again each time: the nightly job may have put a new one in its place
        except runtime_ports.Unsupported:   # no checked copy: the run says so
            return None
    if refused() is None:
        return None
    say(_("the platform's code changed: {runtime}'s safety checks first", runtime=runtime))
    most = sum(2 * c.timeout_s for c in conformance.checks(runtime) if c.name in conformance.branch_checks(runtime))
    p = subprocess.Popen([*hubconf.launch(hubconf.ROOT / "bin" / "update-runtimes.py"), "--branch", "--runtime", runtime],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        p.wait(timeout=max(most, CHECKS_S))
    except subprocess.TimeoutExpired:
        pass
    finally:   # its time is up, or the call was stopped: nothing of the checks goes on
        if p.poll() is None:
            proc_tree.stop(p, grace=2)
            p.wait()
    return refused()


def folder_of(project: str, job_id: str) -> pathlib.Path:
    return DIR / project / f"{job_id}{SUFFIX}"


def load(folder) -> dict | None:
    try:
        got = json.loads((pathlib.Path(folder) / "state.json").read_text())
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def create(project: str, job_id: str, name: str, brief: str, base: str, decl: dict, ledger: str = "") -> pathlib.Path:
    folder = folder_of(project, job_id)
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        raise Exists(job_id) from None
    s = {"v": 1, "project": project, "id": job_id, "call": name, "brief": brief, "ref": base, "ledger": ledger,
         "decl": {k: decl.get(k) for k in ("tier", "paths", "review", "timeout", "tests")}, "at": time.time(), "starts": 0,
         "done": [], "made": [], "began": None, "ended": None, "exports": [], "agent_s": 0, "agent_at": None}
    hubconf.write_atomic(folder / "state.json", json.dumps(s, ensure_ascii=False))
    return folder


def end(folder, how: str) -> None:
    """The call is over without its own process saying so (refused, lost)."""
    s = load(folder)
    if s is not None and not s.get("ended"):
        s["ended"] = {"at": time.time(), "how": how}
        hubconf.write_atomic(pathlib.Path(folder) / "state.json", json.dumps(s, ensure_ascii=False))


def _cut_s(s: dict) -> float:
    """The time of an agent run that was under way when its process went, at most what it may take."""
    import registry
    at = s.get("agent_at")
    return min(max(0.0, time.time() - at), registry.agent_timeout_s(s["decl"]) + RUN_MARGIN_S) if at else 0.0


def agent_seconds(folder) -> float:
    s = load(folder) or {}
    return float(s.get("agent_s") or 0) + (_cut_s(s) if s else 0.0)


def cut(folder) -> None:
    """After clean: the agent run it ended is counted up to now, not for as long as the call waits for its turn."""
    s = load(folder)
    if s and s.get("agent_at"):
        s["agent_s"], s["agent_at"] = float(s.get("agent_s") or 0) + _cut_s(s), None
        hubconf.write_atomic(pathlib.Path(folder) / "state.json", json.dumps(s, ensure_ascii=False))


def ask_stop(folder, why: str) -> None:
    (pathlib.Path(folder) / STOP).write_text(why)


def stop_asked(folder) -> str | None:
    """Why the runner stops this call, or None. The project's own wish outlives a restart; a limit is counted anew."""
    try:
        return ASKED if (pathlib.Path(folder) / STOP).read_text() == ASKED else LIMIT
    except OSError:
        return None


def ran_s(folder) -> float:
    """How long ago the call first started: its limit counts from there, whatever restarts it had."""
    at = (load(folder) or {}).get("began")
    return max(0.0, time.time() - at) if at else 0.0


def result_kept(folder) -> dict | None:
    try:
        got = json.loads((pathlib.Path(folder) / "result.json").read_text())
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def clean(folder) -> None:
    """What a killed run left: its processes (each names the call's folder: the chain, its agent's and its review's
    llm.py) with what they started, then the exports and what still works in them. Only folders delegate_copy
    made are removed."""
    proc_tree.kill([p for p in proc_tree.naming(str(folder)) if p != os.getpid()])
    for p in (load(folder) or {}).get("exports") or []:
        if hubconf.is_delegate_copy(p) and os.path.isdir(os.path.dirname(p)):
            proc_tree.sweep(pathlib.Path(p).parent, below=True)
            delegate.remove(p)


def prune(days: int = KEEP_DAYS) -> list[str]:
    """Finished calls older than days (D5, Cleanup); the ids removed. A branch someone built on, moved or has checked out
    is theirs and stays; its record goes."""
    import project_git
    gone, cutoff = [], time.time() - days * 86400
    for f in sorted(DIR.glob(f"*/*{SUFFIX}")):
        s = load(f)
        ended = (s or {}).get("ended")
        if not ended or ended["at"] > cutoff:
            continue
        if delegate_show.holds(f):   # its session is still to be put away (delegate_show.py's sweep)
            continue
        repo = hubconf.workspace(s["project"])
        if s.get("made") and repo and pathlib.Path(repo).is_dir():
            try:   # only where the platform itself left it
                for m in reversed(s["made"]):
                    if project_git.data(s["project"], repo, "branch-drop", repo, f"refs/heads/{_branch(s)}",
                                        m["commit"]).get("dropped"):
                        break
            except project_git.Unavailable:
                continue   # its repo can't be asked now: the next round
        shutil.rmtree(f, ignore_errors=True)
        gone.append(s["id"])
    delegate_setup.tidy()
    return gone


def unfinished_from(project: str, commit: str) -> str | None:
    """What a call that starts at commit is graded and reviewed against when commit is what a cut run of the project's had
    written: that call's own base (or what that one went back to); None for any other commit."""
    for f in (DIR / project).glob(f"*{SUFFIX}"):
        s = load(f) or {}
        if s.get("partial") and s.get("base") and any(m.get("commit") == commit for m in s.get("made") or []):
            return s.get("against") or s["base"]
    return None


def _branch(s: dict) -> str:
    return f"agent/{s['call']}/{s['id']}"


# ---------- the chain ----------

class Chain:
    def __init__(self, folder: pathlib.Path):
        self.folder = pathlib.Path(folder)
        self.s = load(folder)
        if self.s is None:
            raise Failed(_("the call's record can't be read"))
        self.project, self.call = self.s["project"], self.s["call"]
        self.repo = hubconf.workspace(self.project)
        self.logs = self.folder / "logs"
        self.base_tree: dict | None = None
        self.setup: delegate_setup.Setup | None = None
        self.setup_fd: int | None = None

    def lend(self) -> None:
        """The project's packages this call's runs are lent: worked out once and kept in the record, so a restart, the
        grading and the fix rounds all use the ones the call began with. A folder gone meanwhile is made again from the
        same commit of main."""
        got = self.s.get("setup")
        if got is not None:
            self.setup = delegate_setup.Setup(**got) if got else None
            if self.setup is None or self.setup.name is None:
                return
            if (fd := delegate_setup.hold(self.project, self.setup.name)) is not None:
                self.setup_fd = fd
                return
        self.setup = delegate_setup.prepare(self.project, self.repo, self.say, *((got["commit"], got["command"]) if got else ()))
        if self.setup is not None and self.setup.name is not None:
            self.setup_fd = delegate_setup.hold(self.project, self.setup.name)
            if self.setup_fd is None:
                self.setup = self.setup._replace(name=None, why=_("they were removed while this call began"))
        self.s["setup"] = self.setup._asdict() if self.setup else {}
        self.save()

    def save(self) -> None:
        hubconf.write_atomic(self.folder / "state.json", json.dumps(self.s, ensure_ascii=False))

    def say(self, text: str) -> None:
        print(f"{time.strftime('%H:%M:%S')} {text}", file=sys.stderr, flush=True)

    def note_export(self, path) -> None:
        """Every export a step makes, written down before anything runs in it, so a run that is killed can be cleaned."""
        self.s["exports"] = [p for p in self.s["exports"] if os.path.isdir(os.path.dirname(p))] + [str(path)]
        self.save()

    def against(self) -> str:
        """The commit the result is graded and reviewed against: the call's base, or, when that is what a cut run had written, the
        base of that call: nobody has tested or reviewed what lies between."""
        return self.s.get("against") or self.s["base"]

    def since(self, x, got) -> tuple[list[str], list[str]]:
        """(the files that differ from against() once got is committed on x, those of them that are agents' instructions)."""
        import runtime_ports
        rules = {r.casefold() for r in runtime_ports.rules_file_names()}
        if self.base_tree is None:   # the first commit: x is the base
            self.base_tree = self.tree(self.s["against"]) if self.s.get("against") else x.tree
        files = delegate_tests.changed(self.base_tree, delegate_fix._tree_after(x.tree, got))
        return files, [f for f in files if f.rsplit("/", 1)[-1].casefold() in rules]

    def note_commit(self, commit: str, x, got) -> None:
        """A commit the platform made, recorded before the branch is at it, with what it holds from against() on."""
        files, instructions = self.since(x, got)
        self.s["made"].append({"commit": commit, "files": files, "refused": got.refused, "ignored": got.ignored,
                               "instructions_changed": instructions})
        self.save()

    def adopt(self, tip: str, graded: dict, why: str) -> None:
        """The call's result is the fix round at tip, which the platform made and was stopped before it could record."""
        s, first = self.s, self.s["first"]
        rounds = s["made"][1:[m["commit"] for m in s["made"]].index(tip) + 1]
        last = rounds[-1]
        s["commit"], s["graded"] = tip, graded
        s["final"] = {"commit": tip, "files": last["files"], "instructions_changed": last["instructions_changed"],
                      "refused": first["refused"] + [{**r, "round": n} for n, m in enumerate(rounds, 1)
                                                     for r in m["refused"]],
                      "ignored": sorted({*first["ignored"], *(p for m in rounds for p in m["ignored"])}),
                      "rounds": [{"round": n, "commit": m["commit"], "summary": None, "why": why if m is last else None,
                                  "passed": bool(m is last and graded.get("tested") and graded.get("passed"))}
                                 for n, m in enumerate(rounds, 1)]}

    def ours(self, tip: str | None) -> bool:
        return any(m["commit"] == tip for m in self.s["made"])

    def stopped(self, why: str) -> dict:
        """The result of a call stopped on the way: a fix round's commit the branch already moved to is said, not graded."""
        if self.s["made"] and "fix" not in self.s["done"]:
            tip = self.tip()
            if not self.s.get("commit"):   # None: made, and the branch not at it yet
                self.s["commit"] = tip if self.ours(tip) else None
            elif tip != self.s["commit"] and self.ours(tip):
                self.adopt(tip, {"tested": False, "why": why, "passed": False, "tiers": [], "harness_changed": []}, why)
        return self.result(why)

    def cut(self) -> None:
        """What an earlier start left: its agent run counted, its processes and exports gone."""
        if (cut := _cut_s(self.s)):
            self.s["agent_s"] += cut
            self.s["agent_at"] = None
        self.save()
        clean(self.folder)

    def run(self) -> dict:
        self.s["starts"] += 1
        self.s["began"] = self.s.get("began") or time.time()
        self.cut()
        if self.repo is None:
            raise Failed(_("{project} has no workspace folder here", project=self.project))
        for step in STEPS:
            if step not in self.s["done"]:
                if step not in ("prepare", "review") and self.setup_fd is None:   # after the call's refusals
                    self.lend()
                getattr(self, step)()
                self.s["done"].append(step)
                self.save()
        return self.result()

    # ---- the steps

    def pinned(self) -> str:
        """The runtime the owner's pin gives this call now."""
        import llm
        import runtime_ports
        return llm.call_runtime(POINT, llm.points()["points"][POINT], f"{self.project}/{self.call}") \
            or runtime_ports.default_name()

    def prepare(self) -> None:
        if (why := refusal(self.project, self.call)):
            raise Failed(why)
        self.s["base"] = delegate.base(self.project, self.repo, self.s["ref"])["commit"]
        self.s["against"] = unfinished_from(self.project, self.s["base"])

    def tip(self) -> str | None:
        """The commit the call's branch is at, or None when there is no such branch."""
        try:
            return delegate.base(self.project, self.repo, f"refs/heads/{_branch(self.s)}")["commit"]
        except delegate.Refused:
            return None

    def agent(self, x: delegate.Export, prompt: str, _round: int) -> str:
        """One agent run in x (llm.py branch): its text, or RunFailed. What it left running is stopped before x is read."""
        import registry
        if self.pinned() != self.s["runtime"]:   # the run would go to another than the result names
            raise delegate_fix.RunFailed(_("the runtime this call is pinned to changed while it ran"))
        if (why := checked(self.s["runtime"], self.say)):   # a merge since the call began voids them again
            raise delegate_fix.RunFailed(why)
        try:
            delegate_setup.ready(self.project, self.setup, x)
        except OSError as e:   # the agent works without them; the tests are still the platform's to run
            self.s["agent_setup"] = str(e.strerror or e)
        request = self.folder / "request.json"
        request.write_text(json.dumps({"prompt": prompt}, ensure_ascii=False))
        limit = registry.agent_timeout_s(self.s["decl"])
        keep = delegate_show.keep_at(self.folder)
        self.logs.mkdir(mode=0o700, exist_ok=True)
        began = self.s["agent_at"] = time.time()
        self.save()
        p = subprocess.Popen([*hubconf.launch(hubconf.ROOT / "bin" / "llm.py"), "branch", self.project, self.call,
                              "--tier", str(self.s["decl"]["tier"]), "--request", str(request), "--cwd", str(x.path), "--timeout", str(limit)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env={**os.environ, "HUB_DELEGATE_EXPORT": str(x.path),
                                  "HUB_DELEGATE_LOG": str(self.logs / f"agent-{len(list(self.logs.glob('agent-*'))) + 1}.jsonl"),
                                  **({"HUB_DELEGATE_KEEP": str(keep)} if keep else {})}, cwd=self.folder,
                             start_new_session=True)
        try:
            out, err = p.communicate(timeout=limit + RUN_MARGIN_S)
        except subprocess.TimeoutExpired:
            raise delegate_fix.RunFailed(_("the agent's run went over {minutes} minutes", minutes=limit // 60)) from None
        finally:
            if p.poll() is None:
                proc_tree.stop(p, grace=2)
                p.wait()
            proc_tree.sweep(x.path.parent, below=True)
            delegate_setup.drop(x.tmp)   # before the export and its temp folder are read back
            self.s["agent_s"] += time.time() - began
            self.s["agent_at"] = None
            self.save()
        got = delegate_review.last_json(out)
        self.s["model"] = (got or {}).get("llm_model") or self.s.get("model")
        if got is None or got.get("is_error"):
            raise delegate_fix.RunFailed(str((got or {}).get("llm_error") or err.strip()[-300:]
                                             or _("the agent's run gave no answer")), cut=bool((got or {}).get("llm_cut")))
        return str(got.get("result") or "")

    def implement(self) -> None:
        s = self.s
        if s["made"] and (tip := self.tip()):   # cut between the commit and its record
            if not self.ours(tip):
                raise Failed(_("{branch} is at a commit that isn't the platform's: left as it is", branch=_branch(s)))
            s["commit"] = tip
            if s.get("partial"):   # what stands is a cut run's: never graded as if it were done
                raise Failed(s["partial"])
            return
        s["made"], s["runtime"], s["partial"], s["first"] = [], self.pinned(), None, None
        if (why := checked(s["runtime"], self.say)):   # before the base's tests, which take far longer
            raise Failed(why)
        if self.tested():
            self.say(_("the base's tests, before the task"))
        base = delegate_baseline.baseline(self.project, self.repo, s["base"], s["runtime"], setup=self.setup, skip=not self.tested())
        x = delegate.make(self.project, self.repo, s["base"])
        try:
            self.say(_("the agent works in an export of {base} ({runtime})", base=s["base"][:12], runtime=s["runtime"]))
            text = delegate_baseline.preamble(self.project, s["decl"]["paths"], base,
                                              self.conventional()) + "\nThe task:\n\n" + s["brief"]
            try:
                summary = self.agent(x, text, 0)
            except delegate_fix.RunFailed as e:
                raise Failed(self.keep_unfinished(x, str(e)) if e.cut else str(e)) from None
            got = delegate.read_back(x, s["decl"]["paths"], delegate.ignored_by(self.project, self.repo, s["base"]))
            files, instructions = self.since(x, got)
            s["first"] = {"summary": summary, "refused": got.refused, "ignored": got.ignored,
                          "files": files, "instructions_changed": instructions}
            self.save()   # before the commit: a cut right after it finds the branch and this
            s["commit"] = delegate.commit(self.project, self.repo, x, got, self.call, s["id"], s["runtime"], summary,
                                          self.conventional())["commit"]
            self.say(_("committed on {branch}", branch=_branch(s)))
        finally:
            delegate.remove(x.path)

    def keep_unfinished(self, x: delegate.Export, why: str) -> str:
        """What a run that failed (its time, its plan's quota…) had written, committed on the call's branch and marked so; nothing
        more is run on it. Why the call failed, with why it couldn't be kept when it couldn't."""
        s = self.s
        try:
            got = delegate.read_back(x, s["decl"]["paths"], delegate.ignored_by(self.project, self.repo, s["base"]))
            if not got.taken and not got.removed:
                return why
            files, instructions = self.since(x, got)
            s["first"] = {"summary": None, "refused": got.refused, "ignored": got.ignored,
                          "files": files, "instructions_changed": instructions}
            s["partial"] = why
            self.save()   # before the commit: a restart right after it finds the branch and knows what it is
            s["commit"] = delegate.commit(self.project, self.repo, x, got, self.call, s["id"], s["runtime"], None,
                                          self.conventional(), unfinished=True)["commit"]
            self.say(_("cut off: what it had written is on {branch}, not finished, tested or reviewed", branch=_branch(s)))
        except Exception as e:   # the run's own failure is what is said first
            return _("{why}; what it had written couldn't be kept: {error}", why=why, error=e)
        return why

    def conventional(self) -> bool:
        return (hubconf.projects().get(self.project) or {}).get("commits") == "conventional"

    def tested(self) -> bool:
        """Whether the platform runs the project's tests for this call: its declaration's, as it was when the call was taken."""
        return self.s["decl"].get("tests") is not False

    def graded(self, commit: str, logs: pathlib.Path) -> dict:
        if not self.tested():
            why, held = _("the call is declared without tests (tests: false)"), []
            try:
                held = delegate_tests.harness_changed(self.project, self.repo, self.against(), commit)
            except Exception as e:   # the commit stands; that the list is missing is said
                why += "; " + _("which test files the project's declaration names changed couldn't be told: {error}", error=e)
            return {"tested": False, "why": why, "passed": False, "tiers": [], "harness_changed": held, "skipped": True}
        try:
            return delegate_tests.grade(self.project, self.repo, self.against(), commit, logs, setup=self.setup)
        except Exception as e:   # the commit stands, not graded
            return {"tested": False, "why": str(e), "passed": False, "tiers": [], "harness_changed": []}

    def grade(self) -> None:
        if self.tested():
            self.say(_("the project's tests, against the base's"))
        self.s["graded"] = self.graded(self.s["commit"], self.logs / "first")

    def tree(self, commit: str) -> dict:
        """The commit's tree as an export has it (delegate_fix compares by it)."""
        x = delegate.make(self.project, self.repo, commit)
        delegate.remove(x.path)
        return x.tree

    def fix(self) -> None:
        s, first = self.s, self.s["first"]
        s["final"] = {"commit": s["commit"], "refused": first["refused"], "ignored": first["ignored"], "rounds": [],
                      "files": first["files"], "instructions_changed": first["instructions_changed"]}
        if not s["graded"].get("tested") or s["graded"].get("passed") or not delegate_fix.rounds():
            return
        tip = self.tip()
        if tip != s["commit"]:
            if self.ours(tip):   # a round committed and was cut before it was recorded: graded as it stands
                self.say(_("the project's tests, against the base's"))
                self.adopt(tip, self.graded(tip, self.logs / "fix-resumed"),
                           _("the platform's runner restarted during this round: its commit was graded afterwards"))
            else:
                self.say(_("{branch} was moved or removed meanwhile: no fix round", branch=_branch(s)))
            return
        self.say(_("tests fail that the base passes: a fix round"))
        self.base_tree = self.tree(self.against())
        call = delegate_fix.Call(self.project, self.repo, self.against(), self.call, s["id"], s["runtime"],
                                 s["decl"]["paths"], self.conventional())
        got = delegate_fix.fix(call, {**first, "commit": s["commit"]}, s["graded"], s["brief"], self.agent, self.logs,
                               grade=functools.partial(delegate_tests.grade, setup=self.setup),
                               base_tree=self.base_tree,
                               ignored=delegate.ignored_by(self.project, self.repo, s["base"]))
        s["graded"] = got.pop("graded")
        s["commit"] = got["commit"]
        s["final"] = got

    def lists(self) -> dict:
        return {"tests_changed": [f for f in self.s["final"]["files"] if TEST_FILE.search(f)],
                "harness_changed": self.s["graded"].get("harness_changed") or [],
                "instructions_changed": self.s["final"]["instructions_changed"]}

    def review(self) -> None:
        import registry
        if self.s["decl"]["review"] == registry.NO_REVIEW:
            self.s["review"] = {"done": False, "findings": [], "why": _("the project declares review: none for this call")}
            return
        self.say(_("the review"))
        self.s["review"] = delegate_review.review(
            self.project, self.repo, self.against(), self.s["commit"], self.s["decl"]["review"], self.s["brief"],
            self.s["graded"], self.lists(), self.s["runtime"], self.folder, dict(os.environ),
            keep=lambda so_far: self.s.update(review=so_far))   # a stop in a later round leaves what it had found

    # ---- what comes back (D3)

    def result(self, why: str | None = None) -> dict:
        """The result as far as the chain came; why: what ended it early."""
        s = self.s
        if why and s.get("commit") and s.get("partial") and s["partial"] not in why:   # stopped as it was being kept
            why = f"{s['partial']}; {why}"
        final = s.get("final") or {**(s.get("first") or {}), "rounds": []}
        out = {"type": "result", "is_error": not s.get("commit") or bool(why), "run": s["id"],
               "branch": _branch(s) if s.get("commit") else None, "commit": s.get("commit"), "base": s.get("base"),
               "files": final.get("files") or [], "refused": final.get("refused") or [],
               "ignored": delegate.shown(final.get("ignored") or []), "partial": bool(s.get("commit") and s.get("partial"))}
        if s.get("final") and s.get("graded"):
            out.update(self.lists())
        elif out["partial"]:
            out.update(tests_changed=[f for f in out["files"] if TEST_FILE.search(f)], instructions_changed=final["instructions_changed"])
        if s.get("against"):
            out["against"] = s["against"]
        out.update(summary=(s.get("first") or {}).get("summary"),
                   tests=s.get("graded") or {"tested": False, "why": why, "passed": False, "tiers": []},
                   rounds=final["rounds"],
                   review=s.get("review") or {"done": False, "findings": [], "why": why},
                   setup=({"ready": bool(s["setup"]["name"]), "why": s["setup"]["why"] or s.get("agent_setup")} if s.get("setup") else None),
                   runtime=s.get("runtime"), model=s.get("model"), agent_minutes=round(s["agent_s"] / 60, 1),
                   logs=str(self.logs))
        if why:
            out["llm_error"] = why
        return out


def _hold(folder: pathlib.Path):
    """The call's lock, held while this process lives; None when another copy still has it after LOCK_WAIT_S."""
    f = open(folder / "lock", "w")
    end = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if time.monotonic() > end:
                f.close()
                return None
            time.sleep(0.5)


def _give(folder: pathlib.Path, out: dict) -> int:
    end(folder, out.get("llm_error") or "done")
    print(json.dumps(out, ensure_ascii=False), flush=True)
    return 0 if out.get("commit") and not out.get("partial") else 1


def run(folder) -> int:
    folder = pathlib.Path(folder)
    lock = _hold(folder)
    if lock is None:
        print(_("another process still runs this call"), file=sys.stderr, flush=True)
        return 1
    if (kept := result_kept(folder)):   # it had finished, and nobody was there to hand it over
        return _give(folder, kept)
    chain = Chain(folder)

    def stop(_sig, _frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        for pid in proc_tree.descendants(os.getpid()):   # the agent or a test run, whatever its group
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
        raise Stopped
    delegate.on_make, delegate.on_commit = chain.note_export, chain.note_commit
    asked = _("the project stopped the call; what it had finished stands")

    def work() -> dict:
        try:
            if stop_asked(folder) == ASKED:   # before this start: nothing more is run, what stands is said
                chain.cut()
                return chain.stopped(asked)
            return chain.run()
        except (Failed, delegate.Refused) as e:
            return chain.result(str(e))
        except Exception as e:   # said in the result: the caller reads it there
            return chain.stopped(_("the chain failed: {error!r}", error=e))
    try:   # the handler lives only in here, so a signal at any moment of it is caught
        signal.signal(signal.SIGTERM, stop)
        out = work()
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    except Stopped:
        if (why := stop_asked(folder)) is None:   # a restart: left unfinished, for the next runner to go on with
            return 128 + signal.SIGTERM
        out = chain.stopped(asked if why == ASKED else
                            _("the platform stopped the call at its limit; what it had finished stands"))
    chain.save()
    hubconf.write_atomic(folder / "result.json", json.dumps(out, ensure_ascii=False))
    code = _give(folder, out)
    clean(folder)
    lock.close()
    return code


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "run":
        sys.exit("usage: delegate_chain.py run <folder>")
    sys.exit(run(sys.argv[2]))
