#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""brunna test: the platform's test runner (docs/design/test-waiting.md B4). Run in a checkout of a registered
project's repo (its main checkout or a linked worktree), as whoever runs it: a session runs it as itself, a platform
job as the project (isolation.wrap). It never touches the branch: no rebase, no lock.

  brunna test [--tier T]... [--when commit|merge|nightly|deploy] [--force] [--rev R | --index]

  1. Exports what it tests into a run folder of the main checkout (.brunna/test/, excluded): by default the
     worktree's content (HEAD plus uncommitted and untracked, through a temporary index), --index what is staged,
     --rev a commit. The exported tree's id is what results are keyed on.
  2. The project's test declaration: project v2 (bin/tiers.py; a v1 entry is upgraded as it is read). The hub's own
     entry is read from the exported tree, validated in a child whose AGENT_HUB_ROOT is the export, so the merge that
     changes brunna's tiers is tested by the tiers it brings.
  3. Which tiers: --tier names them; otherwise tiers.affected() for the moment (default merge), against the merge
     base with main (nightly, deploy and --rev without a merge moment: every tier of the moment).
  4. Per tier: its key (tiers.key); a recorded pass in the repo's store is a hit (--force runs anyway). Otherwise a
     fresh environment (uv sync --frozen / npm ci from the repo's own tool caches, policy.cache_env), a fixed tier
     environment (the platform's PATH and the system's admin tools, a fresh HOME in the run folder, a TMPDIR no other
     project can write (tier_tmp), the cache variables, AGENTHUB_TIER_CACHE (a folder of the tier's own that
     outlives runs, for scheduling data such as test durations: not part of the key, it must not change results),
     TIER_TREE and TEST_CALLER (the tested tree's id and who called, for what the tier records beside its result:
     bin/run-tests' flaky log; not part of the key either), declared env: and config:
     inputs; nothing else from the caller), worker slots from the machine's budget, the command in its own process
     group (stopped with TERM, a grace period, then KILL), its complete output in the worktree's git dir
     (brunna/test-output/), the result recorded.
  5. Every tier's outcome, hits included, goes into the repo's run log (tiers.RunLog, beside the store) with its
     seconds and the time since this invocation started, and who called: merge-branch says so in
     AGENTHUB_TEST_CALLER; otherwise --index is the commit gate, --when nightly/deploy those callers, the rest a
     session's own run. The waiting report (bin/test-waiting-report.py, test-waiting.md B7) reads it.
  Exit 0 when every selected tier passed (or was a hit), 1 when one failed, 2 when the tests could not be set up.

Worker slots (B5): one lock file per slot in hubconf.test_slots() (beside .state: sandboxed callers lock them too), opened read-only without following links and
without blocking; held by an advisory lock the kernel drops when the process ends. After SLOT_WAIT seconds a run
starts with the slots it holds, or with one worker and none.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import pathlib
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

# the relay's pipes from the runner that started this one outside the project's sandbox (tiers.RELAY_VAR,
# docs/design/git-broker.md "Open point E") are this process's alone: taken out of the environment and made
# uninheritable before anything else runs, so no tier, install or input command gets them
_RELAY = os.environ.pop("TIER_RELAY_FDS", None)
for _fd in (_RELAY or "").split(","):
    with contextlib.suppress(ValueError, OSError):
        os.set_inheritable(int(_fd), False)
if _RELAY and sys.platform.startswith("linux"):
    # a tier shares this process's sandbox and uid: on Linux it could reopen the verdict pipe through /proc/<pid>/fd
    # and write a pass for a tree it commits later. Not dumpable, this process's /proc entries are root's and ptrace's
    # read checks refuse it (PR_SET_DUMPABLE = 4); a child execs dumpable again, so nothing else changes
    import ctypes
    if ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0) != 0:
        sys.exit("test-runner: the relay's pipes can't be kept from the tiers here (prctl); nothing was run")

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import names  # noqa: E402
import i18n  # noqa: E402
import isolation  # noqa: E402
import policy  # noqa: E402
import tiers  # noqa: E402

_ = i18n.domain(__file__)

RUNNER_VERSION = 2   # 2: TMPDIR is no longer the system's (a tree that passed there has not passed here)
TIMEOUT = 1800
GRACE = 10
SLOT_WAIT = 60
KEEP_OUTPUTS = 50
INDEX_CAP = 256 << 20   # --index-stdin: the in-flight index the git broker hands over (its own cap)


CALLERS = ("merge-branch",)   # the callers that name themselves in AGENTHUB_TEST_CALLER


def caller(a) -> str:
    named = names.env("TEST_CALLER", "")
    if named in CALLERS:
        return named
    if a.index:
        return "commit-gate"
    return a.when if a.when in ("nightly", "deploy") else "session"


class SetupError(Exception):
    pass


def real_git() -> str:
    """git as found on PATH, past the platform's wrapper: the runner's own git writes only its run folder and reads in
    place, so it never goes through the git broker (a commit gate the broker runs would otherwise call back into it while
    its commit holds the index's lock; git-broker.md, step 3)."""
    import shutil
    wrapper = os.path.realpath(BIN / "git-wrapper")
    path = os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep)
                           if d and os.path.realpath(d) != wrapper and pathlib.Path(d).name != "git-wrapper")
    return shutil.which("git", path=path or "/usr/bin:/bin") or "git"


def git(cwd, *args, env=None) -> str:
    r = subprocess.run([real_git(), "-C", str(cwd), *args], capture_output=True, text=True,
                       env={**os.environ, **(env or {})})
    if r.returncode != 0:
        raise SetupError(_("git {args}: {output}", args=" ".join(args), output=(r.stderr or r.stdout).strip()))
    return r.stdout.strip()


def repo_dirs(cwd: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    out = git(cwd, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir")
    top, git_dir, common = (pathlib.Path(x).resolve() for x in out.splitlines())
    return top, git_dir, common


def runs_dir(main: pathlib.Path, common: pathlib.Path) -> pathlib.Path:
    """Where runs export and keep their HOME: an excluded folder of the main checkout, which every caller can
    write (a session of the repo; the project's sandbox, whose workspace it is). Not under .git: tests that make git
    repos or check paths in their temporary folders treat a path through a .git folder as git's own (the step 2.3
    rehearsal, 11-01); not the system's temporary folder, which sandbox profiles let everything write, so the tests
    that catch writes outside a folder could not."""
    top = names.resolve(main, "product", ".{}")   # .brunna; a checkout that has .agent-hub keeps it
    d = top / "test"
    d.mkdir(parents=True, exist_ok=True)
    exclude = common / "info" / "exclude"
    if names.env("GIT_SOCKET"):   # a sandbox that writes no git dir: the broker adds it (git-broker.md step 5, 5c)
        subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve().parent / "broker_op.py"), "exclude-add",
                        f"/{top.name}/"], cwd=str(main), capture_output=True)
        return d
    try:
        have = exclude.read_text() if exclude.is_file() else ""
        if f"/{top.name}/" not in have.splitlines():
            exclude.parent.mkdir(parents=True, exist_ok=True)
            with open(exclude, "a") as f:
                f.write(("" if have.endswith("\n") or not have else "\n") + f"/{top.name}/\n")
    except OSError:
        pass
    return d


def project_of(main: pathlib.Path) -> tuple[str, dict]:
    projects = hubconf.projects()
    for name, doc in projects.items():
        ws = hubconf.workspace(name)
        if ws and ws.resolve() == main and "v" in doc:
            return name, doc
    if main == hubconf.MAIN.resolve():
        return hubconf.hub_project(), projects.get(hubconf.hub_project()) or {}
    raise SetupError(_("this repo ({path}) is not a registered project's", path=main))


def roots(doc: dict) -> list[pathlib.Path]:
    """A project's own folders, resolved: its workspace, its runtime folder and what the owner let it write."""
    import registry
    d = registry.dirs(doc)
    extra = [hubconf.path(w) for w in doc.get("allow_write") or []]
    return [pathlib.Path(os.path.realpath(p)) for p in (d.get("workspace"), d.get("runtime"), *extra) if p]


def claimant(path: pathlib.Path) -> tuple[str, dict] | None:
    """The sandboxed project whose folders hold this path (the deepest root when they nest), by path alone: never what
    git in it says, since a sandboxed project writes its repo's pointers (commondir, a worktree's .git file).
    By identity (gitdirs.holder: the nearest root, as named, then as it resolves; another case or Unicode form of a
    root is the root). same_project passes top and common as gitdirs.dirs gives them, already resolved, a project with a switch record winning a tie (docs/design/git-broker.md, "Switch state", r5)."""
    import gitdirs
    docs, keyed, prefer = {}, {}, set()
    for name, doc in hubconf.projects().items():
        if (doc.get("enforce") or {}).get("sandbox") is not True:
            continue
        docs[name] = doc
        for i, r in enumerate(roots({**doc, "name": name})):
            keyed[(name, i)] = r
            if isinstance(doc.get("switch"), dict):
                prefer.add((name, i))
    got = gitdirs.holder(path, keyed, prefer=prefer)
    return (got[0], docs[got[0]]) if got else None


def same_project(claimed, found: tuple[str, dict], top: pathlib.Path, common: pathlib.Path) -> tuple[str, dict]:
    """The project the run is, once git has named the repo: a sandboxed project's run happens only inside its own
    folders, and its repo is its own (git's common dir inside them), or nothing runs."""
    name, doc = found
    for p in (top, common):
        if (c := claimant(p)) and c[0] != (claimed or found)[0]:
            if claimed is None and (doc.get("enforce") or {}).get("sandbox") is not True:
                raise SetupError(_("{project} isn't sandboxed, but this checkout ({path}) is inside {other}'s folders, "
                                   "which {other}'s sandbox writes: its tests would run on what {other} can put there; "
                                   "move the checkout out of them; nothing was run", project=name, path=p,
                                   other=c[0]))
            raise SetupError(_("this checkout's repo ({path}) is {other}'s, not {project}'s; nothing was run",
                               path=common, other=c[0], project=(claimed or found)[0]))
    if claimed:
        own = roots({**claimed[1], "name": claimed[0]})
        real = pathlib.Path(os.path.realpath(common))
        if name != claimed[0] and (doc.get("enforce") or {}).get("sandbox") is not True:
            raise SetupError(_("{project} isn't sandboxed, but this checkout ({path}) is inside {other}'s folders, "
                               "which {other}'s sandbox writes: its tests would run on what {other} can put there; "
                               "move the checkout out of them; nothing was run", project=name, path=top,
                               other=claimed[0]))
        if name != claimed[0] or not any(real == r or r in real.parents for r in own):
            raise SetupError(_("this checkout is in {project}'s folders, but its repo ({path}) is not {project}'s; "
                               "nothing was run", project=claimed[0], path=common))
        return claimed
    if (doc.get("enforce") or {}).get("sandbox") is True:
        raise SetupError(_("{project} is sandboxed, and this checkout ({path}) is outside its folders, where its "
                           "sandbox can't reach (a tool's own worktree folder, say): test or commit from a worktree "
                           "inside the project; nothing was run", project=name, path=top))
    return name, doc


def refused(name, why) -> str:
    return _("{cli} test: {project} is sandboxed, so its test commands run only inside its sandbox, and that can't "
             "be done here ({why}); nothing was run", cli=names.current("cli"), project=name, why=why)


def run_wrapped(name: str, argv: list[str], env: dict, stdin: bytes | None = None,
                relay: tiers.Store | None = None, keys: set[str] = frozenset(), moment: str = "merge") -> int:
    """The same run through sandboxed-run, in the fixed environment run_as_project gave: its output as it comes, its
    exit code. The runner itself exits 0, 1 or 2; anything else is the sandbox not starting (sandboxed-run's refusal,
    78; sandbox-exec unable to apply a profile inside another sandbox, 71, measured), reported as the runner's own
    refusal with exit 2, not as a service's.
    relay: the platform's store for this project, when this process can keep it (platform_store): the inner run is
    handed keys (its only hits) on one pipe and says what it did on another (tiers.RELAY_VAR); its results go into
    relay here, however the run ends. A pass is believed only from a run that said hello and claimed no hit it wasn't
    handed (git-broker.md, "Open point E")."""
    sys.stdout.flush()
    pass_fds, raw, threads = (), [b""], []
    if relay is not None:
        kr, kw = os.pipe()
        vr, vw = os.pipe()
        env = {**env, tiers.RELAY_VAR: f"{kr},{vw}"}
        pass_fds = (kr, vw)
        import isolation   # named, or sandboxed-run closes them before the exec
        argv = isolation.keep_fds(argv, pass_fds)
    stopped = False
    try:
        p = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE if stdin is not None else None,
                             stderr=subprocess.PIPE, pass_fds=pass_fds)
    except OSError:
        if relay is not None:
            for fd in (kr, kw, vr, vw):
                os.close(fd)
        raise
    if relay is not None:
        os.close(kr)
        os.close(vw)

        def give():
            with contextlib.suppress(OSError):
                data = json.dumps(sorted(keys)).encode()
                while data:
                    data = data[os.write(kw, data):]
            os.close(kw)

        def take():
            with contextlib.suppress(OSError):
                raw[0] = tiers.read_capped(vr)
            os.close(vr)
        threads = [threading.Thread(target=f, daemon=True) for f in (give, take)]
        for t in threads:
            t.start()
    try:
        _out, err = p.communicate(input=stdin)
    except Stopped:   # TERM: the broker stops the whole group; the inner run stops its tiers itself, then this records
        stopped = True
        signal.signal(signal.SIGTERM, signal.SIG_IGN)   # a second one must not lose what the inner run said
        try:
            p.wait(GRACE)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        err = b""
    rc = p.returncode
    if relay is not None:
        for t in threads:
            t.join(30)
        hello, results, problems, forged = tiers.verdicts(raw[0], name, moment, set(keys))
        if forged or not hello:   # a run whose word the outer can't take: only its failures count
            results = [r for r in results if not r["ok"]]
        for r in results:
            try:
                relay.record(r["key"], name, r["tier"], r["ok"], moment, r["output"])
            except OSError as e:
                print(_("{cli} test: {project}'s result for {tier} could not be kept: {error}", cli=names.current("cli"),
                        project=name, tier=r["tier"], error=e), file=sys.stderr)
        for why in problems:
            print(_("{cli} test: {project}'s run: {problem}; not taken", cli=names.current("cli"), project=name,
                    problem=why), file=sys.stderr)
        if rc == 0 and (forged or not hello):
            sys.stderr.write(err.decode("utf-8", errors="replace"))
            print(_("{cli} test: {project}'s run didn't report what it ran to the platform; nothing passed",
                    cli=names.current("cli"), project=name), file=sys.stderr)
            return 2
    err = err.decode("utf-8", errors="replace")
    if stopped:
        sys.stderr.write(err)
        return 1
    if rc < 0:   # killed by a signal: the run stopped, the sandbox had started (review 2 nit)
        sys.stderr.write(err)
        print(_("{cli} test: the run of {project}'s tests was stopped by signal {signal}; nothing passed",
                cli=names.current("cli"), project=name, signal=-rc), file=sys.stderr)
        return 1
    if rc not in (0, 1, 2):
        why = err.strip().splitlines()[-1:] or [f"exit {rc}"]
        print(refused(name, why[0].removeprefix("sandboxed-run: ").split("; not run")[0]), file=sys.stderr)
        return 2
    sys.stderr.write(err)
    return rc


def platform_store(name: str) -> tiers.Store | None:
    """The platform's store for a sandboxed project, when this process keeps it: outside every sandbox (the platform's
    state opens). None in a sandbox that wraps the run anyway (a session's on Linux, whose adapter can't tell its own
    sandbox): that run is the project's own, as a confined one is. Outside one, a store it can't write is a setup
    error, never a fall back to the repo's."""
    if isolation.reads_blocked():
        return None
    path = hubconf.test_results(name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not os.access(path.parent, os.W_OK):
            raise PermissionError(f"{path.parent} isn't writable")
    except OSError as e:   # never the repo's store instead: that would be the project's word again
        raise SetupError(_("the platform's store of {project}'s test passes can't be kept ({error}); nothing was run",
                           project=name, error=e))
    return tiers.Store(path=path)


def relay_in(name: str):
    """In a run inside the project's sandbox that a runner outside it started: the pipes it handed over, read and
    opened (tiers.RelayStore, its local store set later). None when there are none. A relay that can't be read is a
    setup error: never a run that falls back to the repo's store while the outer runner waits for its word."""
    if not _RELAY:
        return None
    try:
        kfd, vfd = (int(x) for x in _RELAY.split(","))
        raw = tiers.read_capped(kfd)
        os.close(kfd)
        keys = json.loads(raw) if len(raw) <= tiers.RELAY_CAP else None
        if not isinstance(keys, list):
            raise ValueError("keys")
        return tiers.RelayStore({k for k in keys if isinstance(k, str)}, os.fdopen(vfd, "w", encoding="utf-8"), None)
    except (ValueError, OSError) as e:
        raise SetupError(_("the platform's relay for {project}'s results can't be read ({error}); nothing was run",
                           project=name, error=e))


is_control = policy.is_control   # a tracked path at or under one of the control names, at any depth


def export(top: pathlib.Path, source: str, rev: str | None, run: pathlib.Path, skip: list[str] = (),
           index: bytes | None = None) -> str:
    """Writes the tested content to run/tree; returns its tree id (always the whole tree's: what a pass is recorded
    for). skip: control-file names left out of the files written (a sandboxed project's run folder is in its own
    workspace, where its sandbox may create none of them at any depth; they hold settings and hooks, not test input).
    index: with source "index", the staged content to test instead of the repo's index (the commit gate through the git
    broker hands the in-flight index's bytes, git-broker.md step 3). Every object it writes goes into the run's own
    object folder, the repo's objects its alternate: nothing is written into the repo (in a project whose git goes
    through the platform its git dirs aren't writable here)."""
    objects = run / "objects"
    objects.mkdir()
    env = {"GIT_OBJECT_DIRECTORY": str(objects),
           "GIT_ALTERNATE_OBJECT_DIRECTORIES": git(top, "rev-parse", "--path-format=absolute", "--git-path", "objects")}
    idx = {**env, "GIT_INDEX_FILE": str(run / "index")}
    if source == "rev":
        tree = git(top, "rev-parse", f"{rev}^{{tree}}", env=env)
    elif source == "index":
        # a copy, never the index itself: write-tree would rewrite it (its cache-tree), and under a commit git holds
        # its lock. The index is git's (GIT_INDEX_FILE, which git sets for a hook: -a and pathspec commits) unless
        # given
        if index is None:
            named = os.environ.get("GIT_INDEX_FILE") or git(top, "rev-parse", "--path-format=absolute", "--git-path",
                                                             "index")
            try:
                index = pathlib.Path(named).read_bytes()
            except FileNotFoundError:   # no index yet: nothing staged; git reads a missing index file as empty
                index = None
        if index is not None:
            (run / "staged-index").write_bytes(index)
        tree = git(top, "write-tree", env={**env, "GIT_INDEX_FILE": str(run / "staged-index")})
    else:
        git(top, "read-tree", "HEAD", env=idx)
        git(top, "add", "-A", env=idx)
        tree = git(top, "write-tree", env=idx)
    git(top, "read-tree", tree, env=idx)
    if skip:
        left = [p for p in git(top, "ls-files", "-z", env=idx).split("\0") if p and is_control(p, list(skip))]
        if left:
            subprocess.run([real_git(), "-C", str(top), "rm", "--cached", "-q", "--pathspec-from-file=-",
                            "--pathspec-file-nul"], input="\0".join(left), text=True, check=True,
                           env={**os.environ, **idx}, capture_output=True)
            print(_("{n} {n:file|files} the sandbox may not create left out of the tested copy ({names})", n=len(left),
                    names=", ".join(sorted({c for c in skip if any(is_control(p, [c]) for p in left)}))))
    git(top, "checkout-index", "-a", f"--prefix={run / 'tree'}/", env=idx)
    return tree


def sandbox_controls(doc: dict) -> list[str]:
    """The control-file names to leave out for a sandboxed project (none otherwise: the hub's own tests read
    its committed skills)."""
    if not (doc.get("enforce") or {}).get("sandbox"):
        return []
    import policy
    return [c["name"] for c in policy.protect()]


def declaration(name: str, doc: dict, tree: pathlib.Path, run: pathlib.Path) -> dict:
    if name not in names.all("project"):
        return tiers.upgrade(doc)
    # the tree's own platform entry, found by type, not by name: the commit that renames it (agent-hub → brunna,
    # docs/design/rename-brunna.md) is tested by a runner that still calls the platform by its old name
    entry = tree / "projects" / f"{name}.yaml"
    for cand in sorted((tree / "projects").glob("*.yaml")):
        if cand.stem in names.all("project") and "\ntype: platform\n" in "\n" + cand.read_text():
            entry, name = cand, cand.stem
            break
    code = ("import json, sys, yaml, registry, tiers\n"
            "doc = tiers.upgrade(yaml.safe_load(open(sys.argv[1], encoding='utf-8')))\n"
            "print(json.dumps({'doc': doc, 'errors': registry.validate_v2(doc, sys.argv[2])}, default=str))\n")
    env = names.env_set(names.env_set({**os.environ, "PYTHONPATH": str(BIN)}, "ROOT", str(tree)), "STATE", str(run / "state"))
    r = subprocess.run([sys.executable, "-c", code, str(entry), name], env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise SetupError(_("reading {path}: {output}", path=entry, output=(r.stderr or r.stdout).strip()[-800:]))
    out = json.loads(r.stdout)
    if out["errors"]:
        raise SetupError(_("{path} is not a valid project v2 entry: {errors}", path=entry,
                           errors="; ".join(out["errors"])))
    return out["doc"]


def tier_tmp(run: pathlib.Path, doc: dict) -> str:
    """The tier's TMPDIR. Never the system's: every sandboxed project's own processes write it, and tests execute what they write in
    their temp folder, so a racer there runs its code as whoever runs the tests (real runs: docs/design/mailbox-session-first.md, step 3).
    Run as the user: the private temp folder, outside every repo, since tests make git repos there and some strip GIT_* (the
    ceiling too) from what they start, and then a folder inside a checkout makes git find the enclosing repo (the rehearsal). No folder
    there is a failed run, not a run in the system's.
    A sandboxed project's run (its sandbox can't reach the private folder): the run folder, in its own workspace, where no other
    project's sandbox writes. That one is inside its repo: GIT_CEILING_DIRECTORIES holds for what doesn't strip it. A project whose jobs
    are exempt from the sandbox (service_sandbox_exempt) runs its nightly tiers as the user: the TMPDIR goes in the private folder, but
    its HOME and the exported tree stay in the run folder in its workspace, which its own sandboxed sessions write; being exempt is the
    owner's call to hold it back. Its sessions, sandboxed, can't have the private folder and take the run folder."""
    import isolation
    own = run / "tmp"
    if isolation.sandboxed(doc):
        own.mkdir()
        return str(own)
    try:
        return str(hubconf.test_tmp(f"{names.current('cli')}-test."))
    except OSError as e:
        if (doc.get("enforce") or {}).get("sandbox") is True:   # its own session, inside its sandbox
            own.mkdir()
            return str(own)
        raise SetupError(_("no private temp folder for the tests ({error}); they don't run in the system's, which every sandboxed project "
                           "can write. A hub in the old layout moves with {command}", error=e.strerror or e,
                           command=f"{names.current('cli')} move-instance")) from e


def base_env(main: pathlib.Path, run: pathlib.Path, hub: bool, doc: dict) -> tuple[dict, dict]:
    """The fixed tier environment, and the part of it a result depends on (for the key)."""
    uv = shutil.which("uv", path=f"{os.environ.get('PATH', '')}:{hubconf.LAUNCHD_PATH}")
    # the system's admin tools too (lsof, which hubconf.cwd_users asks): without it a "who is in this folder" check
    # takes its fallback and answers differently (the step 2.3 rehearsal)
    path = ":".join([*([str(pathlib.Path(uv).parent)] if uv else []), hubconf.LAUNCHD_PATH, "/usr/sbin", "/sbin"])
    caches = policy.cache_env(main, doc)
    caches["PLAYWRIGHT_BROWSERS_PATH"] = str(policy.platform_dir(main, doc) / "cache" / "playwright")
    (run / "home").mkdir()
    tmp = tier_tmp(run, doc)
    env = {"PATH": path, "LANG": os.environ.get("LANG") or "en_US.UTF-8", "HOME": str(run / "home"),
           "TMPDIR": tmp, "GIT_CEILING_DIRECTORIES": str(run), "PYTHONDONTWRITEBYTECODE": "1", **caches}
    if hub:
        names.env_set(env, "PYTHON", sys.executable)
    return env, {"PATH": path, "runner": str(RUNNER_VERSION)}


def inputs(doc: dict, tree: pathlib.Path, env: dict, sandboxed: bool = False) -> tuple[list[list[str]], dict]:
    """Each input's value as a digest, and the variables it adds to the tier's environment. A sandboxed project's
    `env:` inputs pass nothing: the names are the project's to choose, so they would hand its tiers whatever the
    starter's environment holds (review F2), and no owner-only field names the ones it may have."""
    listed = {f.name: (var, f) for var, f in hubconf.test_config_inputs()}
    values, extra, dropped = [], {}, []
    for item in doc.get("inputs") or []:
        kind, _sep, value = item.partition(":")
        if kind == "env" and sandboxed:
            dropped.append(value)
            values.append([item, "not passed"])
            continue
        if kind == "file":
            f = tree / value
            digest = hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() and not f.is_symlink() else "absent"
        elif kind == "config":
            if value not in listed:
                digest = "absent"
            else:
                var, f = listed[value]
                if not f.is_file():
                    raise SetupError(_("{file} is listed in {settings} tests.config_inputs but missing", file=f))
                digest = hashlib.sha256(f.read_bytes()).hexdigest()
                extra[var] = str(f)
        elif kind == "env":
            v = os.environ.get(value)
            digest = "unset" if v is None else hashlib.sha256(v.encode()).hexdigest()
            if v is not None:
                extra[value] = v
        else:   # cmd: its output, in the fixed environment
            r = subprocess.run(["/bin/sh", "-c", value], cwd=tree, env=env, capture_output=True, text=True,
                               stdin=subprocess.DEVNULL, timeout=120)
            digest = hashlib.sha256(f"{r.returncode}\n{r.stdout}".encode()).hexdigest()
        values.append([item, digest])
    if dropped:
        print(_("{names}: env inputs aren't passed to a sandboxed project's tiers (the starter's environment stays out of "
                "its sandbox)", names=", ".join(dropped)))
    return values, extra


def environment(tree: pathlib.Path, run: pathlib.Path, env: dict, log) -> dict:
    """A fresh environment for this run from the lockfiles, built from the repo's own caches."""
    env = dict(env)
    if (tree / "uv.lock").is_file():
        venv = run / "venv"
        r = subprocess.run(["uv", "sync", "--frozen", "--quiet"], cwd=tree, env={**env, "UV_PROJECT_ENVIRONMENT": str(venv)},
                           stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise SetupError(_("uv sync --frozen failed (see the output file)"))
        env.update(VIRTUAL_ENV=str(venv), PATH=f"{venv / 'bin'}:{env['PATH']}", UV_PROJECT_ENVIRONMENT=str(venv))
    if (tree / "package-lock.json").is_file():
        r = subprocess.run(["npm", "ci", "--no-audit", "--no-fund", "--loglevel=error"], cwd=tree, env=env, stdout=log,
                           stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise SetupError(_("npm ci failed (see the output file)"))
    return env


class Slots:
    def __init__(self, folder: pathlib.Path):
        self.folder, self.fds = folder, []
        n = os.cpu_count() or 4
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for i in range(n):
                f = folder / f"slot-{i:02d}"
                if not os.path.lexists(f):
                    f.touch()
        except OSError:   # a sandboxed caller cannot create them: it uses what is there, or one worker
            pass

    def _try(self, f: pathlib.Path) -> int | None:
        try:
            fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return None
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
        except OSError:
            pass
        os.close(fd)
        return None

    def take(self, want: int, wait: float = SLOT_WAIT) -> int:
        deadline = time.monotonic() + wait
        files = sorted(self.folder.glob("slot-*")) if self.folder.is_dir() else []
        while True:
            for f in files:
                if len(self.fds) >= want:
                    break
                if (fd := self._try(f)) is not None:
                    self.fds.append(fd)
            if len(self.fds) >= want or time.monotonic() >= deadline or not files:
                return max(len(self.fds), 1)
            time.sleep(0.5)

    def release(self) -> None:
        for fd in self.fds:
            os.close(fd)
        self.fds = []


class Stopped(Exception):
    """The runner was sent TERM (the scheduler's time limit, a person's kill): its tiers are stopped, not left running."""


def _on_term(_sig, _frame):
    raise Stopped()


def descendants(pid: int) -> list[int]:
    """Every process below pid (by parent), whatever its group: a tier's servers may start their own group or session
    (Playwright's webServer does), and killing the tier's group alone left two running for days (the-crucible,
    11-25)."""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
    found, todo = [], [pid]
    while todo:
        for c in kids.get(todo.pop(), []):
            if c not in found:
                found.append(c)
                todo.append(c)
    return found


def working_in(tree: pathlib.Path) -> list[int]:
    """Processes of this user whose working folder is inside the run's tree: a server a tier started detached and whose
    parent already exited is no one's child any more, but it still works in the exported tree."""
    # hubconf asks lsof where there is one, else /proc (a Linux machine often has no lsof)
    root = str(tree.resolve())
    # None (the listing failed): none found to kill; the tree's removal says whatever still holds it
    return [pid for pid, _name, cwd in hubconf.process_cwds() or []
            if pid and pid != os.getpid() and (cwd == root or cwd.startswith(root + "/"))]


def sweep(tree: pathlib.Path) -> None:
    """KILL what still works in the tree after its tier is done (the tree is about to be removed)."""
    for pid in working_in(tree):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def stop(p: subprocess.Popen, grace: float = GRACE) -> None:
    """The whole process group and every process below the command, wherever its group: TERM, a grace period, KILL
    (children that outlived the command included). The tree is taken before the first signal: a child whose parent
    dies is handed to init and can't be traced to the run afterwards."""
    tree = descendants(p.pid)
    groups = {p.pid}
    for pid in tree:
        try:
            groups.add(os.getpgid(pid))
        except (ProcessLookupError, PermissionError):
            pass
    groups.discard(os.getpgrp())   # never the runner's own group

    def alive() -> bool:
        for g in groups:
            try:
                os.killpg(g, 0)
                return True
            except (ProcessLookupError, PermissionError):
                pass
        for pid in tree:
            try:
                os.kill(pid, 0)
                return True
            except (ProcessLookupError, PermissionError):
                pass
        return False

    for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 0)):
        for g in groups:
            try:
                os.killpg(g, sig)
            except (ProcessLookupError, PermissionError):
                pass
        for pid in tree:
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        end = time.monotonic() + wait
        while time.monotonic() < end and alive():
            time.sleep(0.2)
        if not alive():
            return


def run_tier(tier: dict, tree: pathlib.Path, env: dict, slots: Slots, log, cache: pathlib.Path | None = None,
             facts: dict[str, str] | None = None) -> bool:
    decl = tier.get("jobs") or {}
    parallel = "{jobs}" in tier["run"] or decl.get("env")
    cpus = os.cpu_count() or 4
    n = slots.take(min(decl.get("max") or cpus, cpus) if parallel else 1)
    try:
        env = dict(env)
        if cache:   # the tier's own folder that outlives the run: scheduling data only (e.g. how long each module took)
            cache.mkdir(parents=True, exist_ok=True)
            names.env_set(env, "TIER_CACHE", str(cache))
        # what the run is, for what the tier records beside its result (bin/run-tests' flaky log: the tree and who
        # called); never part of the key, they don't change what the tests do
        for var, value in (facts or {}).items():
            names.env_set(env, var, value)
        if decl.get("env"):
            env[decl["env"]] = str(n)
        cmd = tier["run"].replace("{jobs}", str(n))
        log.write(f"$ {cmd}\n".encode())
        log.flush()
        p = subprocess.Popen(["/bin/sh", "-c", cmd], cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            rc = p.wait(timeout=TIMEOUT)
        except (subprocess.TimeoutExpired, KeyboardInterrupt, Stopped):
            # stopped from outside (the scheduler's TERM): a short grace, so the tree is gone before its KILL
            stop(p, grace=min(GRACE, 3))
            p.wait()
            sweep(tree)
            log.write(_("(stopped: over {minutes} minutes or interrupted)\n", minutes=TIMEOUT // 60).encode())
            return False
        stop(p)   # what the command left running in its group, and below it
        sweep(tree)
        return rc == 0
    finally:
        slots.release()


def tail(path: pathlib.Path, n: int = 30) -> str:
    return "\n".join(path.read_text(errors="replace").splitlines()[-n:])


def note(runlog: tiers.RunLog, measured: dict, project: str, tier: str, result: str, secs: float,
         started: float) -> None:
    """A measurement, never a reason to fail the run (the result itself is in the store)."""
    with contextlib.suppress(OSError):
        runlog.record(**measured, project=project, tier=tier, result=result, secs=secs,
                      total=round(time.monotonic() - started, 1))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog=f"{names.current('cli')} test")
    ap.add_argument("--tier", action="append", default=[])
    ap.add_argument("--when", choices=tiers.MOMENTS, default="merge")
    ap.add_argument("--force", action="store_true")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--rev")
    src.add_argument("--index", action="store_true")
    src.add_argument("--index-stdin", action="store_true", help=argparse.SUPPRESS)   # the git broker's commit gate
    ap.add_argument("--project", help=argparse.SUPPRESS)   # the project the caller (the git broker) means: no other
    a = ap.parse_args(argv)
    staged = sys.stdin.buffer.read(INDEX_CAP + 1) if a.index_stdin else None
    if staged is not None and len(staged) > INDEX_CAP:
        print(f"{names.current('cli')} test: " + _("the staged index is too big to test"), file=sys.stderr)
        return 2
    a.index = a.index or a.index_stdin
    signal.signal(signal.SIGTERM, _on_term)
    started = time.monotonic()
    name = None
    relay = None
    try:
        # a sandboxed project's tiers, inputs and installs are its own code: they run in its sandbox whoever starts
        # this (the owner's commit through the commit gate's hook, the owner's terminal), never as the starter; the
        # export too, since git runs the repo's filters (docs/design/git-config-fence.md, r2 B3). Which project it is
        # is decided by the folder, before any git: the repo's own pointers are the project's to write (review F1)
        cwd = pathlib.Path.cwd()
        claimed = claimant(cwd)
        if a.project and (claimed or (None,))[0] != a.project:
            raise SetupError(_("this folder isn't {project}'s; nothing was run", project=a.project))
        if claimed:
            name = claimed[0]
            inner = isolation.run_as_project(*claimed, [*hubconf.launch(BIN / "test-runner.py"), *argv],
                                             names.env_names("TEST_WRAPPED")[1])
            if inner:
                store = platform_store(name)
                return run_wrapped(name, *inner, stdin=staged, relay=store, moment=a.when,
                                   keys=set() if a.force or store is None else store.passing())
            relay = relay_in(name)
        top, git_dir, common = repo_dirs(cwd)
        main_dir = common.parent if common.name == ".git" else top
        name, doc = same_project(claimed, project_of(main_dir), top, common)
        run = pathlib.Path(tempfile.mkdtemp(prefix="run.", dir=runs_dir(main_dir, common)))
    except isolation.SandboxRefused as e:
        print(refused(name, e), file=sys.stderr)
        return 2
    except SetupError as e:
        print(f"{names.current('cli')} test: {e}", file=sys.stderr)
        return 2
    # the platform's folders: the worktree's own for its output, the main checkout's for the repo's store, logs and tier
    # caches (policy.platform_dir: outside the git dir for a project whose git goes through the platform)
    outdir = policy.platform_dir(top, {**doc, "name": name}, git_dir) / "test-output"
    shared = policy.platform_dir(main_dir, {**doc, "name": name}, common)
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    failed = False
    env = None   # its TMPDIR is removed with the run: kept here, never read back from a file in a folder the project writes
    try:
        tree_id = export(top, "rev" if a.rev else "index" if a.index else "worktree", a.rev, run, sandbox_controls(doc),
                         staged)
        # the exported tree's objects are in the run's own folder: this process's later git (which tiers changed)
        # reads them from there; the tiers' environment is fixed and doesn't carry it
        os.environ["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(run / "objects")
        tree = run / "tree"
        decl = declaration(name, doc, tree, run)
        if a.tier:
            chosen = [(name, t) for t in decl.get("tests") or [] if t.get("tier") in a.tier]
            if missing := set(a.tier) - {t["tier"] for _n, t in chosen}:
                raise SetupError(_("no such tier: {tiers}", tiers=", ".join(sorted(missing))))
        else:
            base = None
            if a.when in ("commit", "merge"):
                main_branch = next((b for b in ("main", "master")
                                    if subprocess.run([real_git(), "-C", str(top), "rev-parse", "--verify", "-q", b],
                                                      capture_output=True).returncode == 0), None)
                if main_branch:
                    base = git(top, "merge-base", main_branch, a.rev or "HEAD")
            chosen = tiers.affected(top, base, tree_id, a.when, {name: decl}, real_git())
        if not chosen:
            print(_("brunna test: nothing to run for {project} ({when}): no declared tier is affected",
                    project=name, when=a.when))
            return 0
        env, identity = base_env(main_dir, run, name == hubconf.hub_project(), {**doc, "name": name})
        values, extra = inputs(decl, tree, env, isolation.sandboxed({**doc, "name": name}))
        # a sandboxed project's run inside its sandbox keeps the repo's store, the project's own claims; one a runner
        # outside it started takes hits only from that runner (relay) and leaves the repo's store to its runs inside
        store = tiers.Store(common, at=shared)
        if relay is not None:
            relay.local, store = store, relay
        runlog = tiers.RunLog(common, at=shared)
        measured = {"run": f"{stamp}-{os.getpid()}", "moment": a.when, "caller": caller(a),
                    "source": "rev" if a.rev else "index" if a.index else "worktree", "tree": tree_id[:12]}
        slots = Slots(hubconf.test_slots())
        built = None
        for project, tier in chosen:
            k = tiers.key(tree_id, tier, values, identity)
            label = f"{project}/{tier['tier']}"
            if not a.force and store.passed(k):
                print(_("✓ {tier}: this tree already passed ({key})", tier=label, key=k[:12]))
                store.hit(k, project, tier["tier"])
                note(runlog, measured, project, tier["tier"], "hit", 0.0, started)
                continue
            out = outdir / f"{stamp}-{project}-{tier['tier']}.log"
            t0 = time.monotonic()
            with open(out, "wb") as log:
                try:
                    if built is None:
                        built = environment(tree, run, {**env, **extra}, log)
                    ok = run_tier(tier, tree, built, slots, log,
                                  shared / "tier-cache" / f"{project}-{tier['tier']}",
                                  {"TIER_TREE": tree_id, "TEST_CALLER": measured["caller"]})
                except SetupError as e:
                    log.write(f"{e}\n".encode())
                    ok = False
            secs = round(time.monotonic() - t0, 1)
            store.record(k, project, tier["tier"], ok, a.when, str(out))
            note(runlog, measured, project, tier["tier"], "pass" if ok else "fail", secs, started)
            if ok:
                print(_("✓ {tier} passed in {secs}s; output: {path}", tier=label, secs=secs, path=out))
            else:
                failed = True
                print(_("✗ {tier} failed in {secs}s; complete output: {path}", tier=label, secs=secs, path=out))
                print(tail(out))
        for old in sorted(outdir.glob("*.log"))[:-KEEP_OUTPUTS]:
            old.unlink(missing_ok=True)
        return 1 if failed else 0
    except SetupError as e:
        print(f"{names.current('cli')} test: {e}", file=sys.stderr)
        return 2
    finally:
        if env and env.get("TMPDIR"):
            shutil.rmtree(env["TMPDIR"], ignore_errors=True)
        shutil.rmtree(run, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
