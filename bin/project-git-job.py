#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""The git work the platform needs done in a project's repo, run **as that project**
(docs/design/projects-and-repos.md section 4, "Platform git in project repos").

A repo's `.git` (config, hooks, attributes, `objects/info/alternates`) is writable by its projects, and git runs or
reads what it names: `git log` runs the repo's `gpg.program`, `status`/`add` its fsmonitor and clean filters, `diff` its
`diff.external`, `worktree add`/`remove` its hooks and filters, and a fetch or push from the repo serves whatever its
`alternates` point at with the reader's authority. So the platform never runs git in a project's repo itself:
project_git.job() starts this script (isolation.as_project), through bin/sandboxed-run for a project with enforce.sandbox (a no-op for the
others: they have the user's authority already), and what the platform needs back comes as data on stdout (JSON facts,
or a bundle) that it parses or fetches into a repo it owns (project_git.py).

Standard library only, and every path is an argument: inside the sandbox the platform's state and config are not
readable. Nothing here decides anything for the platform; the caller treats the output as untrusted data.

  worktrees <repo> <days>                 JSON {base, worktrees: [{path, branch, last, merged, clean, exists, files,
                                          hidden}], main: [shas on the base branch in the last <days> days]}: the linked
                                          worktrees of another branch than the base (never the main one, the repo's own
                                          folder or the memory branch's). last: the newest of the branch's tip, what
                                          HEAD there last moved at and its index, null when one can't be read; hidden: files
                                          there that git is told not to look at (skip-worktree, assume-unchanged), at most
                                          5; clean: git says so, untracked files included whatever the config shows, and
                                          none hidden
  ignored <worktree>                      JSON [ignored entries]: a folder with nothing else in it as one entry
  ignored-sizes <ws> <least> <names> <pattern> <start> <skip>
                                          JSON {found: [{path, bytes}], capped}: what git ignores in <ws>, grouped by
                                          the top folder of <ws> it is under (however git lists it, which changes as
                                          files are added: a group never moves), a file at the top on its own;
                                          measured here (links never followed, at most
                                          IGNORED_ENTRIES files and folders in all, the groups taken from the <start>-th
                                          on, round), each group over <least> bytes. <names> (JSON list) and <pattern>
                                          (a regex) name what is made again: an entry with such a name anywhere on its
                                          path is left out, and so is a folder so named met on the way. capped: the
                                          walk stopped at the cap. <skip> (JSON list of paths under <ws>): left out
                                          before grouping, with what is under them (declared data, other projects',
                                          the tools' folders). Nothing when <ws> isn't its repo's top folder
  worktree-add <repo> <path>              a detached worktree of HEAD at <path>; prints its HEAD
  worktree-at <repo> <path> <commit> <instead> <names>
                                          a detached worktree at commit, or at instead when commit holds one of names (JSON)
                                          at its top, with no hook or filter of the repo run: JSON {commit}
  worktree-state <path>                   JSON {commit, branch (null: on none), clean, ignored} of a worktree-at's
  worktree-drop <repo> <path>             worktree-remove for a worktree-at's: none of the repo's filters run either
  worktree-remove <repo> <path> [--force]
                                          without --force, refused when the worktree isn't clean (as `worktrees` says)
  worktree-plan <repo> <branch>           JSON {exists: whether refs/heads/<branch> exists}: asked before
                                          session-worktree, so an undo knows whether the branch is the make's to delete
  session-worktree <repo> <path> <branch> <rules>
                                          a coding agent's worktree, made by the platform as the project (its tool's
                                          own worktree mode would make it as the owner: docs/design/git-broker.md r3
                                          B-1): <branch> (new from HEAD, or the existing one) checked out at <path>.
                                          <rules>: JSON {names: [control names, at any depth], roots: [{name,
                                          writable}]}: the tracked paths the sandbox may not write are left out of the
                                          checkout (skip-worktree, so git doesn't see them as deleted). JSON {path,
                                          branch, skipped (at most 50), n_skipped}
  session-worktree-undo <repo> <path> <branch> <new>
                                          what a session-worktree that didn't finish left: the worktree at <path>
                                          (session-worktree-remove's way), and <branch> when <new> is 1 (it made it)
  session-worktree-remove <repo> <path>   a coding agent's worktree removed: everything in it but its .git first,
                                          bottom-up, never through a link; only when all of that went is it
                                          unregistered (`worktree remove --force`), so a folder that can't be deleted
                                          stays a registered worktree (exit 1, what is left on stderr). Then its branch
                                          with `branch -d` (merged ones only)
  branch-delete <repo> <branch>           git branch -d (merged branches only)
  remove-dep <worktree> <dep> <marker> <line>
                                          delete a dependency folder (never through a symlink) and append <line> to
                                          <marker> in the worktree's git dir
  checkout-sigs <repo> <base>             JSON {path: signature}: the files of <base> the checkout did not write as the
                                          blob byte for byte (taken before the agent starts; usually empty)
  changed <repo> <base>                   stdin: checkout-sigs' JSON; JSON [[path, exists]]: changed since <base> by
                                          their bytes, committed or not, untracked too
  resolve-base <repo> <ref> <memory branch>
                                          JSON {commit, tree}: <ref> as a commit, only one reachable from one of the
                                          repo's branches other than the memory branch (a branch call's base,
                                          docs/design/delegated-branches.md D2)
  export <repo> <commit> <dest>           <commit>'s tracked tree written into the empty folder <dest> by `git archive`
                                          (the repo's export attributes applied); JSON {manifest: {path: signature} of
                                          what was written, tree: {path: signature} of the commit, differs: [the paths
                                          written with other bytes than the blob]}. Refused whole, and <dest> emptied,
                                          when an entry would leave <dest> or a folder holds what git could take for a
                                          repo (a submodule's empty folder is removed first)
  ignored-new <repo> <commit> <scratch>   stdin: NUL-separated paths; JSON [those the commit's own .gitignore files
                                          ignore], matched by git in a scratch repo holding only those files (never
                                          this repo's info/exclude, worktree or the user's rules), made in <scratch>
  branch-diff <repo> <base> <commit>      JSON {files: [[path, its diff text, or null past DIFF_FILE]]}: a branch
                                          call's result against its base, for its review (D5); no external diff, no
                                          textconv
  branch-drop <repo> <ref> <commit>       JSON {dropped, why}: a branch call's branch (refs/heads/agent/… only) deleted,
                                          only while it is still at <commit> and no worktree has it checked out (D5,
                                          Cleanup)
  commit-files <repo> <base> <scratch>
                                          stdin: JSON {files: {path: {mode 100644|100755, data (base64)}}, removed: [path], message,
                                          name, email}; one commit on <base> of exactly those bytes, made in a
                                          temporary index in <scratch> (no checkout, no filter), at no ref (branch-set
                                          puts one there); a removed path must be the base's; JSON {commit, tree}.
                                          <scratch>: an empty folder the caller made where no sandbox writes (never the
                                          system's temp)
  branch-set <repo> <ref> <commit> [<old>]  a branch call's branch (refs/heads/agent/… only) put at <commit>: created, an
                                          existing one refused; with <old>, a fix round's, moved only from <old>.
                                          The caller records the commit in between, so it knows its own from others'
  copy-back <src> <dst> <base> <rel>…     stdin: checkout-sigs' JSON; copy each rel from src to dst (deleted in dst when
                                          gone from src); a symlink in src is refused, not followed; a rel that in dst is
                                          not what src started from (its checkout of <base>; a file not in it: nothing)
                                          is never written over, and then nothing is copied; JSON {copied, refused,
                                          conflicts}
  hooks <repo> <hook>…                    JSON {hooks_path, hooks: {name: text, "-> target" for a symlink, or null},
                                          movable: [name]}
                                          for <repo>/.git/hooks (a name may be own/<hook>)
  hook-write <repo> <hook>                stdin → <repo>/.git/hooks/<hook>, replacing a symlink instead of writing
                                          through it
  hook-remove <repo> <hook>
  hook-move <repo> <hook> <to>            <repo>/.git/hooks/<hook> renamed to <to> there (a symlink as itself); either
                                          may be own/<name> (the folder made when needed, removed once empty); exit 3
                                          when <to> is there already or <hook> isn't (nothing moved)
  bundle-unpushed <ws>                    stdout: a bundle of the branches not on any remote (exit 3: nothing)
  diff-head <ws>                          stdout: git diff HEAD --binary
  exclude <repo> <pattern>                the pattern into the repo's .git/info/exclude
  session-folders <ws> <folders> <seconds> <most> <settings file>…
                                          JSON: the repos in ws, the other folders with a .git, with a settings file, why it stopped
                                          early (bounded; no link followed, no git run)
  save <ws> <folder> <name>               stdin → a new file <ws>/<folder>/<name> (never overwriting, never through a
                                          link); prints its path relative to ws
  head <ws>                               JSON {branch, dirty}
  bundle-head <ws>                        stdout: a bundle of the checked-out branch
  bundle-branch <ws> <branch> [<sha>…]    stdout: a bundle of refs/heads/<branch> without what the given commits reach
                                          (the remote's tips, for brunna push: bin/git_remote.py); a sha this repo
                                          lacks is left out of that. Exit 3: nothing the given commits don't reach
                                          (stdout: the branch's commit id instead), 4: no such branch
  set-origin <ws> <url> <branch>          origin = url, the branch tracking it
  origin-urls <ws>                        JSON {url: origin's URL or null, urls: [every one], push: [its push URLs, as
                                          git push uses them]}
  repoint-origin <ws> <url>               origin's URL = url for fetch and push (every url line replaced by it, every
                                          pushurl removed), the remote added when there is none; branches' tracking left
                                          as it is
                                          (rename-project.sh --origin)
  set-identity <ws> <name> <email>        user.name and user.email in the repo's own config: the address the
                                          platform's push allows (brunna push setup, bin/git_push_grant.py)
  tracked <repo> <name>…                  JSON [the tracked paths at or under one of the names, at any depth] (at
                                          most 200): what a sandboxed project tracks among the control names
  test-runs <repo> <since> [<at>]        JSON [run log lines at or after <since> (ISO time)]: the test runner's
                                          measurements in the repo's platform folder (tiers.RunLog: <at>, which the
                                          caller computes from the registry, else the git common dir's), newest MAX_RUNS
  flaky <repo> <since> [<at>]             JSON [{at, run, tier, module, caller, beside}]: the tiers' flaky logs (a test that
                                          failed, then passed alone; tiers.flaky_records) at or after <since>, newest
                                          MAX_RUNS; counts and module names only, not the failure's output
  memory-remotes <ws> <branch>            JSON {remote: [urls]}: the remotes known here to have <branch>
  rename-platform-dirs <common> <top> <from> <to> [<parts>] [--check] [--stale] [--only=<record>]
                                          brunna migrate-names: the platform's folders in the git dir (and each linked
                                          worktree's), refs/<from>/* (loose, packed, reflogs), the exclude line and the
                                          workspace-level .<from>/ of each checkout, moved to <to> (bin/repo_names.py:
                                          renames only, no git run). <parts>: git,workspace (default both). JSON
                                          {moved, deleted, kept, refs, exclude, record}; --check: {steps, kept,
                                          refused}, nothing written; --stale: an old workspace folder beside the live
                                          one kept; --only: exactly what a record names, back
  memory-sync <memdir> <bare> <branch> [--lock] [--rules=<name>,…]
                                          commit memory/ and STATE.md, merge what <bare>'s <branch> has, then stdout: a
                                          bundle of HEAD that <bare> lacks (empty: nothing to push); --lock takes
                                          with-lock.sh's lock; what a memory branch may not hold (memory_paths, with the
                                          rules files' names --rules gives) stays in the folder, uncommitted, said on stderr
"""
from __future__ import annotations

import contextlib
import datetime
import errno
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import names  # noqa: E402  (standard library only, like this file)

# the real git, by the absolute path project_git resolved: for a project whose git goes through the platform,
# sandboxed-run puts the platform's wrapper first on PATH, which refuses bundle, worktree and the like. Its folder goes
# first on PATH too, for what this job's helpers run (memory_paths)
GIT = names.env("GIT_BIN") or ""
if os.path.isabs(GIT) and os.path.basename(GIT) == "git" and os.access(GIT, os.X_OK):
    os.environ["PATH"] = os.pathsep.join([os.path.dirname(GIT), *filter(None, [os.environ.get("PATH")])])
else:
    GIT = "git"
REAL_GIT = GIT   # bundles: the platform's own, never through the broker
# a project whose git goes through the platform (its sandbox names the broker's socket): every git of this job goes
# through the platform's wrapper (reads run in place there, writes reach the broker), and memory_paths' plain `git` too
# (docs/design/git-broker.md, step 5, slice 5a)
BROKER = bool(names.env("GIT_SOCKET"))
if BROKER:
    _WRAPPER = pathlib.Path(__file__).resolve().parent / "git-wrapper"
    GIT = str(_WRAPPER / "git")
    os.environ["PATH"] = os.pathsep.join([str(_WRAPPER), *filter(None, [os.environ.get("PATH")])])

MEMORY_PATHS = ("memory", "STATE.md")
NOTHING = 3


def git(cwd, *args, check=False, env=None, text=True, real=False, **kw) -> subprocess.CompletedProcess:
    """real: the real git even for a switched-on project (a bundle: the platform's own, never through the broker)."""
    r = subprocess.run([REAL_GIT if real else GIT, "-C", str(cwd), *args], capture_output="stdout" not in kw, text=text,
                       env={**os.environ, **(env or {})}, **kw)
    if check and r.returncode != 0:
        sys.stderr.write(f"git {' '.join(args)}: {(r.stderr or '').strip()[-300:]}\n")
        sys.exit(1)
    return r


def out(cwd, *args) -> str:
    r = git(cwd, *args)
    return r.stdout if r.returncode == 0 else ""


def emit(obj) -> int:
    json.dump(obj, sys.stdout)
    return 0


def base_branch(repo) -> str | None:
    return next((b for b in ("main", "master") if out(repo, "rev-parse", "--verify", "-q", b)), None)


def op_worktrees(repo: str, days: str) -> int:
    base = base_branch(repo)
    if not base:
        return emit({"base": None, "worktrees": [], "main": []})
    rp = pathlib.Path(repo).resolve()
    wts, cur, n = [], {}, 0
    for line in out(repo, "worktree", "list", "--porcelain").splitlines() + [""]:
        if line.startswith("worktree "):
            cur = {"path": line[9:]}
            n += 1   # git lists the main worktree first, whichever one this is asked in
        elif line.startswith("branch "):
            cur["branch"] = line[7:].removeprefix("refs/heads/")
        elif line == "" and cur:
            p = pathlib.Path(cur["path"])
            if n > 1 and p.resolve() != rp and p.name != ".agent-memory" and cur.get("branch") not in (None, "agent-memory", base):
                b = cur["branch"]
                here = p.is_dir()
                hidden = hidden_files(p) if here else []
                cur.update(merged=git(repo, "merge-base", "--is-ancestor", f"refs/heads/{b}", base).returncode == 0,
                           last=last_work(repo, p, b) if here else None,
                           clean=here and hidden == [] and is_clean(p), hidden=(hidden or [])[:5],
                           exists=here,
                           files=out(repo, "diff", "--name-only", f"{base}...refs/heads/{b}").split())
                wts.append(cur)
            cur = {}
    main = out(repo, "log", f"--since={int(days)} days ago", "--format=%H", base).split()
    return emit({"base": base, "worktrees": wts, "main": main})


# Looking at a worktree: without git's optional locks (a status that refreshes the index would make the worktree look used),
# and with what the repo's config could turn off in a status turned on
LOOK = {"GIT_OPTIONAL_LOCKS": "0"}
STATUS = ("-c", "status.showUntrackedFiles=all", "-c", "core.fsmonitor=false")


def is_clean(wt) -> bool:
    """git says nothing changed here; one that can't say is not clean."""
    r = git(wt, *STATUS, "status", "--porcelain", "--ignore-submodules=none", env=LOOK)
    return r.returncode == 0 and not r.stdout.strip()


def hidden_files(wt) -> list[str] | None:
    """The files here that git is told not to look at (`ls-files -v`: S skip-worktree, lower case assume-unchanged), so a status
    shows no edit in them. One that isn't there (a path left out of the checkout: a sparse one, the control files of a sandboxed
    project's worktree) holds nothing. None when git can't say."""
    r = git(wt, "ls-files", "-v", "-z", env=LOOK, text=False)
    if r.returncode != 0:
        return None
    return [e[2:] for e in _z(r) if (e[0] == "S" or e[0].islower()) and os.path.lexists(pathlib.Path(wt) / e[2:])]


REFLOG_AT = re.compile(rb"> (\d+) [+-]\d{4}(\t|$)")


def head_moved(gd: pathlib.Path) -> int:
    """When HEAD last moved there: what the last line of logs/HEAD says, not the file's time, which `gc` (reflog expire)
    renews in every worktree. 0 when there is none (expired, or logging is off)."""
    try:
        with open(gd / "logs" / "HEAD", "rb") as fh:
            fh.seek(max(0, os.fstat(fh.fileno()).st_size - 65536))
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return 0
    m = REFLOG_AT.search(lines[-1]) if lines else None
    return int(m[1]) if m else 0


def last_work(repo, wt, branch: str) -> int | None:
    """The newest of the branch's tip, what HEAD there last moved at (a checkout, a reset, its making) and the index: a
    session that committed nothing still staged or checked out there. Not the admin folder's own time: gc, maintenance and
    any status renew it. The index's is another matter: git writes it again only when what's on disk is not what it noted
    (measured with git 2.30 and 2.50, untracked cache included: a status in a worktree left alone leaves it), so a tool
    that polls status makes a worktree younger once after a change, not every time, and where it does, the worktree is
    only kept longer. None when one of them can't be read."""
    tip = out(repo, "log", "-1", "--format=%ct", f"refs/heads/{branch}", "--").strip()
    gd = out(wt, "rev-parse", "--absolute-git-dir").strip()
    try:
        return max(int(tip), head_moved(pathlib.Path(gd)), int(os.stat(pathlib.Path(gd) / "index").st_mtime)) if gd else None
    except (OSError, ValueError):
        return None


def _ignored(wt: str) -> list[str] | None:
    # both said here, whatever status.showUntrackedFiles is: `no` would list no ignored file, `all` each one in a folder
    r = git(wt, "status", "--porcelain", "-z", "--untracked-files=normal", "--ignored=traditional", env=LOOK, text=False)
    if r.returncode != 0:
        sys.stderr.write(f"git status: {os.fsdecode(r.stderr).strip()[-300:]}\n")
        return None
    return [e[3:].rstrip("/") for e in _z(r) if e.startswith("!! ")]


def op_ignored(wt: str) -> int:
    found = _ignored(wt)
    return 1 if found is None else emit(found)


IGNORED_ENTRIES = 200_000   # files looked at in all by one ignored-sizes: a tree of millions of empty files ends here


def _ignored_bytes(path: str, made_again, left: list[int], skip: tuple[str, ...] = ()) -> int:
    """Bytes of regular files at path (a file, or a folder walked without following a link), folders that are made
    again left out; left[0] counts down the files it may still look at."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if path in skip:
        return 0
    if stat.S_ISREG(st.st_mode):
        left[0] -= 1
        return st.st_size
    if not stat.S_ISDIR(st.st_mode):
        return 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        left[0] -= 1   # a folder counts too: a tree of millions of empty folders ends at the cap
        if left[0] <= 0:
            return total
        dirnames[:] = [d for d in dirnames if not made_again(d) and os.path.join(dirpath, d) not in skip]
        for f in filenames:
            left[0] -= 1
            if left[0] <= 0:
                return total
            if os.path.join(dirpath, f) in skip or made_again(f):   # a declared file, or one made again
                continue
            try:
                fst = os.lstat(os.path.join(dirpath, f))
            except OSError:
                continue
            if stat.S_ISREG(fst.st_mode):
                total += fst.st_size
    return total


def op_ignored_sizes(ws: str, least: str, made: str, pattern: str, start: str = "0", skip: str = "[]") -> int:
    root = os.path.realpath(ws)
    if os.path.realpath(out(ws, "rev-parse", "--show-toplevel").strip() or "/nonexistent") != root:
        return emit({"found": [], "capped": False})   # a folder inside a bigger repo, or none: not this folder's paths
    names_, rx = {n.lower() for n in json.loads(made)}, re.compile(pattern, re.I)
    made_again = lambda name: name.lower() in names_ or bool(rx.search(name))  # noqa: E731
    skipped = [s.strip("/") for s in json.loads(skip) if isinstance(s, str) and s.strip("/")]
    left_out = lambda rel: any(rel == s or rel.startswith(s + "/") for s in skipped)  # noqa: E731
    r = git(ws, "-c", "core.fsmonitor=false", "status", "--porcelain", "-z", "--untracked-files=normal",
            "--ignored=traditional", env=LOOK, text=False)
    if r.returncode != 0:
        sys.stderr.write(f"git status: {os.fsdecode(r.stderr).strip()[-300:]}\n")
        return 1
    groups: dict[str, list[str]] = {}
    for e in _z(r):
        if not e.startswith("!! "):
            continue
        rel = e[3:].rstrip("/")
        parts = rel.split("/")
        if not rel or rel.startswith("/") or ".." in parts or any(made_again(p) for p in parts) or left_out(rel):
            continue
        # the top folder it is under: git lists a folder whole or file by file depending on what else is in it, which
        # changes as files are added, so only the top folder is a group that never moves; a file at the top is its own
        groups.setdefault(parts[0], []).append(rel)
    keys = sorted(groups)
    if keys:
        n0 = int(start) % len(keys)
        keys = keys[n0:] + keys[:n0]   # a different first group each night, so a cap never leaves the same ones out
    left, found = [IGNORED_ENTRIES], []
    skip_paths = tuple(os.path.join(root, s) for s in skipped)
    for key in keys:
        n = 0
        for rel in groups[key]:
            if left[0] <= 0:
                break
            n += _ignored_bytes(os.path.join(root, rel), made_again, left, skip_paths)
        if n > int(least):
            found.append({"path": key, "bytes": n})
        if left[0] <= 0:
            break
    return emit({"found": found, "capped": left[0] <= 0})


def op_worktree_add(repo: str, path: str) -> int:
    git(repo, "worktree", "add", "--detach", path, "HEAD", check=True)
    print(out(path, "rev-parse", "HEAD").strip())
    return 0


def _run_nothing(repo: str) -> None:
    """No git command of this process runs a hook, a file monitor or a filter driver of the repo's: what they name can be a
    file of a commit nobody has read. In git's own environment form, which wins over every config file."""
    off = {"core.hooksPath": os.devnull, "core.fsmonitor": "false"}
    for key in _z(git(repo, "config", "--name-only", "-z", "--get-regexp", r"^filter\..*", text=False)):
        off[key] = "false" if key.rsplit(".", 1)[1] == "required" else ""
    n = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    for i, (k, v) in enumerate(off.items(), n):
        os.environ[f"GIT_CONFIG_KEY_{i}"], os.environ[f"GIT_CONFIG_VALUE_{i}"] = k, v
    os.environ["GIT_CONFIG_COUNT"] = str(n + len(off))


def op_worktree_at(repo: str, path: str, commit: str, instead: str, names: str) -> int:
    """A detached worktree of a commit nobody has read yet: no hook of the repo runs, and no filter driver (a name the
    commit's own attributes choose), so nothing the commit holds is run by making it. The commit `instead` when the first one
    holds one of names (JSON) at its top. {commit: the one it is at}; never over anything that is there."""
    if not OID.fullmatch(commit) or not OID.fullmatch(instead):
        sys.stderr.write("worktree-at: the commits are commit ids\n")
        return 1
    top = git(repo, "ls-tree", "--name-only", "-z", commit, text=False)
    if top.returncode != 0:
        sys.stderr.write(os.fsdecode(top.stderr or b"").strip()[-300:] + "\n")
        return 1
    if {n.lower() for n in _z(top)} & {n.lower() for n in json.loads(names)}:
        commit = instead
    _run_nothing(repo)
    r = git(repo, "worktree", "add", "--detach", "--no-checkout", path, commit)
    if r.returncode == 0:
        _run_nothing(path)   # a worktree can have config of its own (includeIf by its git dir), with filters of its own
        r = git(path, "reset", "--hard", "-q", commit)
    if r.returncode != 0:
        sys.stderr.write((r.stderr or "").strip()[-300:] + "\n")
        return 1
    return emit({"commit": commit})


def op_worktree_state(path: str) -> int:
    """{commit, branch: None when detached, clean: no change git sees, and none hidden from it, ignored: as op_ignored} of a
    worktree-at's, read as it was made: running nothing of it."""
    _run_nothing(path)
    if (ignored := _ignored(path)) is None:
        return 1
    ref = git(path, "symbolic-ref", "-q", "HEAD")
    return emit({"commit": out(path, "rev-parse", "--verify", "-q", "HEAD").strip(),
                 "branch": None if ref.returncode == 1 else ref.stdout.strip() or "?",
                 "clean": hidden_files(path) == [] and is_clean(path), "ignored": ignored})


def op_worktree_drop(repo: str, path: str) -> int:
    """worktree-remove for a worktree-at's: running nothing of it."""
    _run_nothing(repo)
    _run_nothing(path)
    return op_worktree_remove(repo, path)


def op_worktree_remove(repo: str, path: str, *flags: str) -> int:
    force = "--force" in flags
    if not force and os.path.isdir(path) and (hidden_files(path) != [] or not is_clean(path)):
        sys.stderr.write(f"{path} holds changes that are not committed\n")
        return 1
    r = git(repo, *STATUS, "worktree", "remove", *(["--force"] if force else []), path)
    sys.stderr.write(r.stderr)
    return r.returncode


def op_worktree_plan(repo: str, branch: str) -> int:
    if git(repo, "check-ref-format", "--branch", branch).returncode != 0:
        sys.stderr.write(f"not a branch name: {branch}\n")
        return 2
    return emit({"exists": git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}").returncode == 0})


def _remove_worktree(repo: str, path: str) -> list[str]:
    """Empty the worktree but its .git (bottom-up, links removed as links), then unregister it only if nothing was left:
    git's own `worktree remove` unregisters even when it can't delete the folder (measured 11-15: a control file the
    project's sandbox may not remove). Only this one: `worktree prune` would drop the entry of every worktree whose folder
    isn't there right now (an unmounted disk), with what was staged in it. What was left, if anything."""
    top = pathlib.Path(path)
    if not top.is_dir() or top.is_symlink():
        if not os.path.lexists(top):   # gone already: only its admin entry, if any (a link's target is another's)
            git(repo, "worktree", "remove", "--force", path)
        return []
    left = []
    for root, dirs, files in os.walk(top, topdown=False, followlinks=False):
        r = pathlib.Path(root)
        for n in files + [d for d in dirs if (r / d).is_symlink()]:
            if r == top and n == ".git":
                continue
            try:
                os.unlink(r / n)
            except FileNotFoundError:
                pass
            except OSError:
                left.append(str((r / n).relative_to(top)))
        for d in dirs:
            if (r / d).is_symlink() or (r == top and d == ".git"):
                continue
            try:
                os.rmdir(r / d)
            except FileNotFoundError:
                pass
            except OSError:
                left.append(str((r / d).relative_to(top)) + "/")
    if left:
        return left
    r = git(repo, "worktree", "remove", "--force", path)
    if r.returncode != 0:
        return [f"git worktree remove: {r.stderr.strip()[-200:]}"]
    return []


def op_session_worktree_remove(repo: str, path: str) -> int:
    branch = out(path, "symbolic-ref", "-q", "--short", "HEAD").strip()
    if left := _remove_worktree(repo, path):
        sys.stderr.write(f"left in the worktree, which stays registered: {', '.join(left[:10])}\n")
        return 1
    if branch:
        git(repo, "branch", "-d", branch)   # merged only: a branch with work of its own stays
    return 0


def op_session_worktree_undo(repo: str, path: str, branch: str, new: str) -> int:
    if left := _remove_worktree(repo, path):
        sys.stderr.write(f"left in the worktree, which stays registered: {', '.join(left[:10])}\n")
        return 1
    if new == "1" and git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}").returncode == 0:
        git(repo, "branch", "-D", branch)
    return 0


def _not_writable(path: str, rules: dict) -> bool:
    """What the project's sandbox may not write in a checkout (policy.protect and protect_roots, passed in): at or under a
    control name at any depth, or in a runtime's own folder outside the entries it names writable."""
    q, parts = "/" + path, pathlib.PurePosixPath(path).parts
    if any(q.endswith("/" + n) or f"/{n}/" in q + "/" for n in rules.get("names") or []):
        return True
    return any(parts[:1] == (r.get("name"),) and (len(parts) < 2 or parts[1] not in (r.get("writable") or []))
               for r in rules.get("roots") or [])


def op_session_worktree(repo: str, path: str, branch: str, rules: str) -> int:
    rules = json.loads(rules)
    if git(repo, "check-ref-format", "--branch", branch).returncode != 0:
        sys.stderr.write(f"not a branch name: {branch}\n")
        return 2
    if os.path.lexists(path):
        sys.stderr.write(f"{path} is already there\n")
        return 2
    exists = git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}").returncode == 0
    git(repo, "worktree", "add", "--no-checkout", *([path, branch] if exists else ["-b", branch, path, "HEAD"]),
        check=True)

    def step(*args, **kw):
        r = git(path, *args, **kw)
        if r.returncode != 0:   # undone, so the same name can be made again: the worktree, and the branch if new
            sys.stderr.write(f"git {args[0]}: {(r.stderr if isinstance(r.stderr, str) else os.fsdecode(r.stderr or b'')).strip()[-300:]}\n")
            git(repo, "worktree", "remove", "--force", path)
            if not exists:
                git(repo, "branch", "-D", branch)
            sys.exit(1)
        return r
    step("reset", "-q")   # the index from the branch; nothing written in the folder yet
    skipped = [p for p in _z(step("ls-files", "-z", text=False)) if _not_writable(p, rules)]
    if skipped:
        step("update-index", "--skip-worktree", "-z", "--stdin", input=b"".join(os.fsencode(p) + b"\0" for p in skipped),
             text=False)
    if BROKER:   # the broker serves checkout from the index, which leaves skip-worktree entries alone as checkout-index
        step("checkout", "--", ".")   # -a does (git-broker.md step 5, slice 5b); at the worktree's top
    else:
        step("checkout-index", "-a")
    return emit({"path": path, "branch": branch, "skipped": skipped[:50], "n_skipped": len(skipped)})


def op_branch_delete(repo: str, branch: str) -> int:
    return git(repo, "branch", "-d", branch).returncode


def op_remove_dep(wt: str, dep: str, marker: str, line: str) -> int:
    # <dep> or <folder>/<dep> (worktrees.py _dep_folders): no step a symlink, no step leaving the worktree
    parts = dep.split("/")
    if len(parts) > 2 or any(x in ("", ".", "..") for x in parts):
        return 1
    d = pathlib.Path(wt)
    for x in parts:
        d = d / x
        if d.is_symlink() or not d.is_dir():
            return 1
    shutil.rmtree(d)
    if marker.startswith("top:"):   # a switched-on project: the worktree's own platform folder (git-broker.md step 5)
        name = marker[len("top:"):]
        if name in ("", ".", "..") or "/" in name:
            return 1
        place = names.resolve(pathlib.Path(wt), "product", ".{}")
        place.mkdir(exist_ok=True)
        with open(place / name, "a") as fh:
            fh.write(line + "\n")
        return 0
    gd = out(wt, "rev-parse", "--absolute-git-dir").strip()
    if gd and "/" not in marker:
        with open(pathlib.Path(gd) / marker, "a") as fh:
            fh.write(line + "\n")
    return 0


# What the agent changed in a throwaway worktree is decided by the files' bytes, never by git's view of them: git
# status and diff run the clean filters and line-ending conversions that attributes name, and a `.gitattributes` the
# agent writes (`*.md filter=lfs` on a machine whose git config defines filter.lfs, as git-lfs installs do) turns
# files it never touched into changes, which copy-back would then write over the real checkout's (an uncommitted edit
# lost). So each file is hashed as it is (a git blob id of its raw bytes, a link's target for a symlink, plus the
# executable bit) and compared with the base tree's entry (`ls-tree`, which reads objects only); where the checkout
# itself wrote other bytes than the blob (a project's own filter or line endings), checkout-sigs records what it
# wrote before the agent starts, and that is the reference instead. Plain git plumbing every supported git has.

def _z(r) -> list[str]:
    return [os.fsdecode(x) for x in r.stdout.split(b"\0") if x]


def _tree(repo: str, base: str) -> tuple[dict[str, str], set[str]]:
    """(path → the signature the checkout of <base> should have written, the submodules' paths, left out)"""
    sigs, gitlinks = {}, set()
    for entry in _z(git(repo, "ls-tree", "-r", "-z", "--full-tree", base, check=True, text=False)):
        meta, _, path = entry.partition("\t")
        mode, kind, oid = meta.split(" ")
        if kind == "blob":
            sigs[path] = f"l:{oid}" if mode == "120000" else f"f:{oid}:{'x' if mode == '100755' else '-'}"
        else:
            gitlinks.add(path)
    return sigs, gitlinks


def _sig(root: str, rel: str, algo: str) -> str | None:
    """the file as it is: f:<blob id>:<x|->, l:<blob id of the link's target>, other (a folder, a FIFO…), or None when
    missing or under a folder that is a symlink (then it is not the file git checked out)."""
    p = pathlib.Path(root)
    for part in pathlib.PurePath(rel).parts[:-1]:
        p = p / part
        if p.is_symlink() or not p.is_dir():
            return None
    p = p / pathlib.PurePath(rel).name
    try:
        st = os.lstat(p)
    except OSError:
        return None
    h = hashlib.new(algo)
    if stat.S_ISLNK(st.st_mode):
        target = os.readlink(os.fsencode(p))
        h.update(b"blob %d\0" % len(target) + target)
        return f"l:{h.hexdigest()}"
    if not stat.S_ISREG(st.st_mode):
        return "other"
    with open(p, "rb") as fh:
        h.update(b"blob %d\0" % os.fstat(fh.fileno()).st_size)
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return f"f:{h.hexdigest()}:{'x' if st.st_mode & 0o100 else '-'}"


def _algo(tree: dict[str, str]) -> str:
    oid = next(iter(tree.values()), "f:" + "0" * 40).split(":")[1]
    return "sha256" if len(oid) == 64 else "sha1"


def op_checkout_sigs(repo: str, base: str) -> int:
    """JSON {path: signature} for the files of <base> whose checkout in <repo> is not the blob byte for byte (null when
    missing); run right after the worktree is made, before anyone works in it. Usually empty."""
    tree = _tree(repo, base)[0]
    algo = _algo(tree)
    return emit({p: s for p, want in tree.items() if (s := _sig(repo, p, algo)) != want})


def op_changed(repo: str, base: str) -> int:
    """stdin: checkout-sigs' JSON for this worktree. The paths of <base> whose bytes (or link, or executable bit) are no
    longer what the checkout wrote, and the files that are not in <base> (tracked since, or untracked and not ignored).
    A git that fails here fails the op: an empty list would read as "the agent changed nothing"."""
    try:
        wrote = json.loads(sys.stdin.read())
    except ValueError:
        wrote = None
    if not isinstance(wrote, dict):
        sys.stderr.write("changed: stdin is not checkout-sigs' JSON\n")
        return 1
    tree, gitlinks = _tree(repo, base)
    algo = _algo(tree)
    paths = {p for p, want in tree.items() if _sig(repo, p, algo) != wrote.get(p, want)}
    for listing in (("ls-files", "-z"), ("ls-files", "-z", "--others", "--exclude-standard")):
        paths |= {p for p in _z(git(repo, *listing, check=True, text=False))
                  if p not in tree and p not in gitlinks}
    return emit([[p, os.path.lexists(pathlib.Path(repo) / p)] for p in sorted(paths) if p])


def op_tracked(repo: str, *names: str) -> int:
    """JSON [the tracked paths at or under one of these names, at any depth] (policy.is_control's test), at most 200."""
    out = []
    for p in _z(git(repo, "ls-files", "-z", check=True, text=False)):
        q = "/" + p
        if p and any(q.endswith("/" + n) or f"/{n}/" in q + "/" for n in names):
            out.append(p)
            if len(out) >= 200:
                break
    return emit(out)


DRIVER_KEY = re.compile(r"(filter|merge)\.(.+)\.(clean|smudge|process|driver)")
CHECK_ATTR_MAX = 200_000   # paths checked at most (the rest isn't, and the answer says so)


def op_drivers(repo: str) -> int:
    """JSON {"defined": {"filter": [..], "merge": [..]}, "selected": {..}, "partial": bool}: what git itself, in this
    repo, takes as drivers (git-broker.md step 3 slice 4). defined: every config scope git reads here, includes and
    includeIf's included (system, global, XDG, the repo's own); selected: what the attributes of the tracked and
    untracked files select, by git check-attr (every attributes source: the worktree's and the index's .gitattributes,
    the global attributes file, info/attributes, the system's). Names only, at most 100 each. The broker's git runs
    none of them (its config holds no driver, and a repo-config driver's program is refused by its exec guard)."""
    defined: dict[str, set[str]] = {"filter": set(), "merge": set()}
    r = git(repo, "config", "--includes", "--name-only", "-z", "--get-regexp",
            r"^(filter\..*\.(clean|smudge|process)|merge\..*\.driver)$", text=False)
    for key in r.stdout.split(b"\0") if r.returncode == 0 else []:
        m = DRIVER_KEY.fullmatch(key.decode("utf-8", errors="replace"))
        if m and m.group(1) == ("filter" if m.group(3) != "driver" else "merge") and len(defined[m.group(1)]) < 100:
            defined[m.group(1)].add(m.group(2))
    paths = []
    for listing in (("ls-files", "-z"), ("ls-files", "-z", "--others", "--exclude-standard")):
        paths += [p for p in _z(git(repo, *listing, check=True, text=False)) if p]
    partial = len(paths) > CHECK_ATTR_MAX
    selected: dict[str, set[str]] = {"filter": set(), "merge": set()}
    if paths:
        r = subprocess.run([GIT, "-C", repo, "check-attr", "-z", "--stdin", "filter", "merge"], capture_output=True,
                           input=b"".join(os.fsencode(p) + b"\0" for p in paths[:CHECK_ATTR_MAX]), check=False)
        if r.returncode != 0:
            sys.stderr.write(f"git check-attr: {r.stderr.decode(errors='replace').strip()[-300:]}\n")
            return 1
        f = r.stdout.split(b"\0")
        for i in range(0, len(f) - 2, 3):   # path, attribute, value
            attr, value = f[i + 1].decode(), f[i + 2].decode("utf-8", errors="replace")
            if attr in selected and value not in ("unspecified", "unset", "set") and len(selected[attr]) < 100:
                selected[attr].add(value)
    return emit({"defined": {k: sorted(v) for k, v in defined.items()},
                 "selected": {k: sorted(v) for k, v in selected.items()}, "partial": partial})


def op_copy_back(src: str, dst: str, base: str, *rels: str) -> int:
    wrote = json.loads(sys.stdin.read())
    tree = _tree(src, base)[0]
    algo = _algo(tree)

    def meanwhile(rel: str) -> bool:   # someone else has written it since: neither what src started from nor what it is now
        have = _sig(dst, rel, algo)
        if have is None and os.path.lexists(pathlib.Path(dst) / rel):   # under a folder that is a link
            return True
        # (the blob's own bytes too: a file the project's filters would write otherwise, left as it was committed)
        return have not in (wrote.get(rel, tree.get(rel)), tree.get(rel, wrote.get(rel)), _sig(src, rel, algo))

    ok = [r for r in rels if not (".." in pathlib.PurePath(r).parts or r.startswith("/") or (pathlib.Path(src) / r).is_symlink())]
    copied, refused, conflicts = [], [r for r in rels if r not in ok], [r for r in ok if meanwhile(r)]
    for rel in [] if conflicts else ok:
        s, d = pathlib.Path(src) / rel, pathlib.Path(dst) / rel
        tmp = d.with_name(f".{d.name}.{os.getpid()}.copy-back")
        try:
            if s.exists():
                d.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(s, tmp)
            if meanwhile(rel):   # asked again with everything ready: only the rename (or the removal) is left
                conflicts.append(rel)
                break
            if s.exists():
                os.replace(tmp, d)   # replaces a link at d instead of writing to where it points
            else:
                d.unlink(missing_ok=True)
        finally:
            tmp.unlink(missing_ok=True)
        copied.append(rel)
    return emit({"copied": copied, "refused": refused, "conflicts": conflicts})


# A branch call's git (docs/design/delegated-branches.md D2, D3): the base resolved, its tree exported, the base's ignore
# rules matched, and the result committed from bytes the platform read itself. Run as the project, which is never a
# sandboxed one (D1), so its own hooks and config are its own; none of these reads or writes the export with git.

def op_resolve_base(repo: str, ref: str, memory: str) -> int:
    r = git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
    sha = r.stdout.strip() if r.returncode == 0 else ""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        sys.stderr.write(f"resolve-base: {ref!r} is not a commit here\n")
        return 1
    heads = [h for h in out(repo, "for-each-ref", "--format=%(refname)", "--contains", sha, "refs/heads/").split()
             if h != f"refs/heads/{memory}"]
    if not heads:
        sys.stderr.write(f"resolve-base: {ref!r} is on none of the repo's branches (the memory branch is not one)\n")
        return 1
    return emit({"commit": sha, "tree": out(repo, "rev-parse", f"{sha}^{{tree}}").strip()})


def _walk_sigs(root: str, algo: str) -> dict[str, str]:
    """{path: signature} of every file and link under root (folders only as what holds them)."""
    sigs = {}
    for d, dirs, files in os.walk(root):
        for name in [*files, *(x for x in dirs if os.path.islink(os.path.join(d, x)))]:
            rel = os.path.relpath(os.path.join(d, name), root)
            sigs[rel] = _sig(root, rel, algo) or "other"
    return sigs


OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _layouts(root: str) -> list[str]:
    """The folders under root (itself included) git could take for a git dir: a .git in any case, or HEAD with objects
    and refs (or a commondir file), names folded as a case-insensitive file system finds them."""
    out = []
    for d, dirs, files in os.walk(root):
        names = {n.lower() for n in [*dirs, *files]}
        rel = os.path.relpath(d, root)
        if ".git" in names or ("head" in names and ({"objects", "refs"} <= names or "commondir" in names)):
            out.append(rel)
    return out


def _clear(folder: str) -> None:
    for n in os.listdir(folder):
        p = os.path.join(folder, n)
        shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.unlink(p)


def op_export(repo: str, commit: str, dest: str) -> int:
    import tarfile
    import threading
    if not OID.fullmatch(commit):
        sys.stderr.write(f"export: {commit!r} is not a commit id\n")
        return 1
    if sys.version_info < (3, 13, 4):   # the data filter's fixes for links out of the folder (CVE-2025-4517, -4330)
        sys.stderr.write("export: needs Python 3.13.4 or later for a safe extraction\n")
        return 1
    if os.path.islink(dest) or not os.path.isdir(dest) or os.listdir(dest):
        sys.stderr.write(f"export: {dest} is not an empty folder\n")
        return 1
    tree, gitlinks = _tree(repo, commit)
    algo = _algo(tree)
    p = subprocess.Popen([GIT, "-C", repo, "archive", "--format=tar", "--end-of-options", commit],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    err: list[bytes] = []
    drain = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)   # a noisy filter never blocks it
    drain.start()
    why = None
    try:
        with tarfile.open(fileobj=p.stdout, mode="r|") as tf:   # streamed: no file of it anywhere
            tf.extractall(dest, filter="data")   # no entry outside dest, no link out of it, no device
    except (tarfile.TarError, OSError) as e:
        why = f"refused, {e}"
        p.kill()
    code = p.wait()
    drain.join()
    if code != 0:   # git's own reason first: a tree it won't archive leaves an empty stream
        why = f"git archive: {b''.join(err).decode(errors='replace').strip()[-300:]}"
    if why is None:
        for g in sorted(gitlinks, reverse=True):   # archive writes a submodule as an empty folder: none is the tree's
            with contextlib.suppress(OSError):
                os.rmdir(os.path.join(dest, g))
        if (bad := _layouts(dest)):
            why = f"refused, what git could take for a repo: {', '.join(bad[:5])}"
    if why is not None:
        _clear(dest)   # nothing of a refused export is left for anyone to start in
        sys.stderr.write(f"export: {why}\n")
        return 1
    wrote = _walk_sigs(dest, algo)
    return emit({"manifest": wrote, "tree": tree, "differs": sorted(p for p, s in wrote.items() if tree.get(p) != s)})


def _bare_git(cwd: str, *args, **kw) -> subprocess.CompletedProcess:
    """git with no config but the command line's (no system or global file, no excludes file)."""
    return subprocess.run([REAL_GIT, "-C", cwd, "-c", "core.excludesFile=", *args], capture_output=True,
                          env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}, **kw)


def _scratch(path: str, op: str) -> bool:
    if os.path.islink(path) or not os.path.isdir(path) or os.listdir(path):
        sys.stderr.write(f"{op}: {path} is not an empty folder\n")
        return False
    return True


def _tree_path(rel: str) -> bool:
    """A path inside a tree: relative, no empty, . or .. component, no .git in any case, no NUL or newline."""
    parts = rel.split("/")
    return bool(rel) and not any(c in rel for c in "\0\n\r") and \
        not any(x in ("", ".", "..") or x.lower() == ".git" for x in parts)


def _write_new(root: str, rel: str, data: bytes) -> None:
    """data as a new file at root/rel, through folders that are none of them links (made as needed); never over one."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in rel.split("/")[:-1]:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, 0o700, dir_fd=fd)
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        out_fd = os.open(rel.split("/")[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        with os.fdopen(out_fd, "wb") as f:
            f.write(data)
    finally:
        os.close(fd)


def op_ignored_new(repo: str, commit: str, scratch: str) -> int:
    if not OID.fullmatch(commit):
        sys.stderr.write(f"ignored-new: {commit!r} is not a commit id\n")
        return 1
    if not _scratch(scratch, "ignored-new"):
        return 1
    paths = [p for p in sys.stdin.buffer.read().split(b"\0") if p]
    rules = []
    for entry in _z(git(repo, "ls-tree", "-r", "-z", "--full-tree", commit, check=True, text=False)):
        meta, _, path = entry.partition("\t")
        mode, kind, oid = meta.split(" ")
        if kind == "blob" and mode != "120000" and (path == ".gitignore" or path.endswith("/.gitignore")):
            if not _tree_path(path):   # a crafted tree: its rules would be written outside the scratch repo
                sys.stderr.write(f"ignored-new: {path!r} is not a path in a tree\n")
                return 1
            rules.append((path, oid))
    r = _bare_git(scratch, "init", "-q", "--template=", ".")
    if r.returncode != 0:
        sys.stderr.write(f"ignored-new: git init: {r.stderr.decode(errors='replace')[-300:]}\n")
        return 1
    for rel, oid in rules:
        _write_new(scratch, rel, git(repo, "cat-file", "blob", oid, check=True, text=False).stdout)
    if not paths:
        return emit([])
    r = _bare_git(scratch, "check-ignore", "--no-index", "--stdin", "-z", input=b"\0".join(paths) + b"\0")
    if r.returncode not in (0, 1):   # 1: none of them is ignored
        sys.stderr.write(f"ignored-new: git check-ignore: {r.stderr.decode(errors='replace')[-300:]}\n")
        return 1
    return emit(sorted({os.fsdecode(p) for p in r.stdout.split(b"\0") if p}))


def op_commit_files(repo: str, base: str, scratch: str) -> int:
    import base64
    if not _scratch(scratch, "commit-files"):
        return 1
    try:
        req = json.loads(sys.stdin.read())
        files, removed = req["files"], req.get("removed") or []
        message, name, email = req["message"], req["name"], req["email"]
        assert isinstance(files, dict) and isinstance(removed, list) and all(isinstance(x, str) for x in removed)
        assert isinstance(message, str) and message.strip()
        assert all(isinstance(x, str) and x.strip(" .") and not any(c in x for c in "\n\r<>\0") for x in (name, email))
    except (ValueError, KeyError, TypeError, AssertionError):
        sys.stderr.write("commit-files: stdin is not {files, removed, message, name, email}\n")
        return 1
    if not OID.fullmatch(base):
        sys.stderr.write(f"commit-files: {base!r} is not a commit id\n")
        return 1
    # everything checked before git writes anything: links are never committed (D3 refuses them), only these modes
    blobs = {}
    for rel, f in [*files.items(), *((r, None) for r in removed)]:
        if not isinstance(rel, str) or not _tree_path(rel):
            sys.stderr.write(f"commit-files: {rel!r} is not a path in a tree\n")
            return 1
        if f is None:
            continue
        if not isinstance(f, dict) or f.get("mode") not in ("100644", "100755"):
            sys.stderr.write(f"commit-files: {rel}: a file's mode is 100644 or 100755\n")
            return 1
        try:
            blobs[rel] = (f["mode"], base64.b64decode(f.get("data") or "", validate=True))
        except (ValueError, TypeError):
            sys.stderr.write(f"commit-files: {rel}: its data is not base64\n")
            return 1
    if not blobs and not removed:
        sys.stderr.write("commit-files: nothing to commit\n")
        return 1
    base_sha = out(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{base}^{{commit}}").strip()
    if base_sha != base:
        sys.stderr.write(f"commit-files: {base!r} is not a commit here\n")
        return 1
    have = {p for p, _s in _tree(repo, base_sha)[0].items()}
    if (gone := [r for r in removed if r not in have]):
        sys.stderr.write(f"commit-files: not in the base, so not removed: {', '.join(gone[:5])}\n")
        return 1
    env = {"GIT_INDEX_FILE": os.path.join(scratch, "index")}
    git(repo, "read-tree", base_sha, check=True, env=env)
    for rel in removed:
        git(repo, "update-index", "--force-remove", "--", rel, check=True, env=env)
    for rel, (mode, data) in sorted(blobs.items()):
        # the bytes as given: --no-filters, so no attribute of the repo turns them into other bytes
        oid = git(repo, "hash-object", "-w", "--no-filters", "--stdin", check=True, text=False,
                  input=data).stdout.decode().strip()
        git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{oid},{rel}", check=True, env=env)
    tree = git(repo, "write-tree", check=True, env=env).stdout.strip()
    who = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
    commit = git(repo, "commit-tree", tree, "-p", base_sha, check=True, env=who, input=message + "\n").stdout.strip()
    return emit({"commit": commit, "tree": tree})


def _branch_ref(repo: str, op: str, ref: str, *oids: str) -> bool:
    if not ref.startswith("refs/heads/agent/") or git(repo, "check-ref-format", ref).returncode != 0 \
            or not all(OID.fullmatch(o) for o in oids):
        sys.stderr.write(f"{op}: {ref!r} is not a branch call's ref (refs/heads/agent/…) at a commit id\n")
        return False
    return True


def op_branch_set(repo: str, ref: str, commit: str, old: str = "") -> int:
    if not _branch_ref(repo, "branch-set", ref, commit, *([old] if old else [])):
        return 1
    # created only: an existing ref is refused; a fix round moves it from the commit it fixed, and from nothing else
    r = git(repo, "update-ref", "--no-deref", "-m", "branch call", ref, commit, old or "0" * len(commit))
    if r.returncode != 0:
        sys.stderr.write(f"branch-set: {ref} was not created: {(r.stderr or '').strip()[-300:]}\n")
        return 1
    return emit({"commit": commit})


DIFF_FILE = 800_000    # bytes of one file's diff in a branch call's result; its review shows less
DIFF_LIMIT = 12 << 20  # and of all of them (as JSON, six times that at worst: the reader's cap)


def op_branch_diff(repo: str, base: str, commit: str) -> int:
    if not OID.fullmatch(base) or not OID.fullmatch(commit):
        sys.stderr.write("branch-diff: the base and the commit are commit ids\n")
        return 1
    # no external diff, no textconv: nothing the repo's config names runs or rewrites what the reviewer reads
    how = ("diff-tree", "-r", "--no-renames", "--no-ext-diff", "--no-textconv")
    files, left = [], DIFF_LIMIT
    for rel in _z(git(repo, *how, "--name-only", "-z", base, commit, "--", check=True, text=False)):
        data = b""
        if left > 0:
            data = git(repo, "--literal-pathspecs", *how, "-p", "--no-color", base, commit, "--", rel, check=True,
                       text=False).stdout
        fits = 0 < len(data) <= min(left, DIFF_FILE)   # one that doesn't takes nothing from the others
        files.append([rel, data.decode("utf-8", "replace") if fits else None])
        left -= len(data) if fits else 0
    return emit({"files": files})


def op_branch_drop(repo: str, ref: str, commit: str) -> int:
    if not _branch_ref(repo, "branch-drop", ref, commit):
        return 1
    if out(repo, "rev-parse", "--verify", "--quiet", ref).strip() != commit:
        return emit({"dropped": False, "why": "gone or moved on"})
    if f"branch {ref}" in git(repo, "worktree", "list", "--porcelain", check=True).stdout.splitlines():   # unknown: kept
        return emit({"dropped": False, "why": "checked out"})
    r = git(repo, "update-ref", "--no-deref", "-d", ref, commit)   # only from that commit: a move meanwhile keeps it
    return emit({"dropped": r.returncode == 0, "why": (r.stderr or "").strip()[-200:]})


OWN_HOOKS = "own"   # .git/hooks/own/<hook>: a hook the project had, kept by the platform's (render-project-settings OWN)


def hook_file(repo: str, hook: str) -> pathlib.Path:
    """<repo>/.git/hooks/<hook>, or own/<hook> there: nothing else, and never through an own/ that is a link."""
    sub, _sep, name = hook.rpartition("/")
    if sub not in ("", OWN_HOOKS) or not name or name in (".", ".."):
        sys.exit(2)
    hooks = pathlib.Path(repo) / ".git" / "hooks"
    if sub and (hooks / sub).is_symlink():
        sys.stderr.write(f"hooks/{sub} is a link: not followed\n")
        sys.exit(2)
    return hooks / hook


SHELL_LINE = re.compile(rb"#!\s*(\S*/)?(env\s+)?(\S*/)?(ba|da|z|k)?sh(\s|$)")
PLACE = (b"$0", b"${0", b"BASH_SOURCE")   # how a shell script finds the files beside it


def movable(f: pathlib.Path) -> bool:
    """Whether a hook does the same run from another folder, as far as its text tells: a shell script that never asks where
    it is. A hook manager's (husky's shim, the pre-commit framework with its pre-commit.legacy) does; in another language, or
    unreadable, nobody can tell. A link is judged by the script it leads to."""
    try:
        data = f.read_bytes()
    except OSError:
        return False
    return SHELL_LINE.match(data) is not None and not any(p in data for p in PLACE)


def op_hooks(repo: str, *hooks: str) -> int:
    texts = {}
    folder = pathlib.Path(repo) / ".git" / "hooks"
    for h in hooks:
        f = hook_file(repo, h)
        texts[h] = f"-> {os.readlink(f)}" if f.is_symlink() else f.read_text(errors="replace") if f.is_file() else None
    # a hooks folder that is a link is a folder of the project's, maybe tracked: as its own core.hooksPath, never written in
    linked = f".git/hooks -> {os.readlink(folder)}" if folder.is_symlink() else ""
    return emit({"hooks_path": out(repo, "config", "core.hooksPath").strip() or linked, "hooks": texts,
                 "movable": [h for h, text in texts.items() if text is not None and movable(hook_file(repo, h))]})


def op_hook_write(repo: str, hook: str) -> int:
    f = hook_file(repo, hook)
    tmp = f.with_name(f".{hook}.agent-hub-new")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.write_text(sys.stdin.read())
    tmp.chmod(0o755)
    os.replace(tmp, f)   # replaces a symlink at f instead of writing to where it points
    return 0


def op_hook_remove(repo: str, hook: str) -> int:
    f = hook_file(repo, hook)
    if f.is_symlink() or f.exists():
        f.unlink()
    return 0


def op_hook_move(repo: str, hook: str, to: str) -> int:
    f, t = hook_file(repo, hook), hook_file(repo, to)
    if t.is_symlink() or t.exists() or not (f.is_symlink() or f.exists()):
        return NOTHING
    t.parent.mkdir(exist_ok=True)
    if f.is_symlink() and not os.path.isabs(os.readlink(f)) and f.parent != t.parent:
        # a link into the project's scripts, relative to where it was: the same file from where it goes
        os.symlink(os.path.relpath(os.path.join(f.parent, os.readlink(f)), t.parent), t)
        f.unlink()
    else:
        os.rename(f, t)
    if f.parent.name == OWN_HOOKS and f.parent != t.parent:
        with contextlib.suppress(OSError):   # anything else of the project's left there: kept
            f.parent.rmdir()
    return 0


def op_bundle_unpushed(ws: str) -> int:
    r = git(ws, "bundle", "create", "-", "--branches", "--not", "--remotes", text=False, real=True, stdout=sys.stdout.buffer,
            stderr=subprocess.PIPE)
    if r.returncode and b"empty bundle" in (r.stderr or b""):
        return NOTHING
    sys.stderr.write((r.stderr or b"").decode(errors="replace"))
    return r.returncode


def op_diff_head(ws: str) -> int:
    return git(ws, "diff", "HEAD", "--binary", text=False, stdout=sys.stdout.buffer).returncode


def op_memory_sync(memdir: str, bare: str, branch: str, *flags: str) -> int:
    """git-sync-memory.sh's commit, then what git-safe-push.sh's pull did (merge the bare repo's branch), then a bundle
    of what the bare repo lacks. --lock: take with-lock.sh's lock (the same directory in the git dir); without it the
    caller holds it."""
    import memory_paths
    # its own toplevel, the memory branch checked out (memory_paths.is_checkout): anywhere else these commits and merges
    # would be another branch's
    top = out(memdir, "rev-parse", "--is-inside-work-tree", "--show-prefix").strip() == "true"
    if top and memory_paths.begun(memdir):   # first: a rebase has no branch checked out, and checking it out throws it away
        return say_under_way(memdir)
    if not top or out(memdir, "symbolic-ref", "-q", "--short", "HEAD").strip() != branch:
        sys.stderr.write(f"{memdir} is not a checkout of {branch}\n")
        return memory_paths.BRANCH_BAD
    for f in flags:
        if f.startswith("--rules="):
            memory_paths.RULES_NAMES = tuple(n for n in f[len("--rules="):].split(",") if n)
    if "--lock" not in flags:
        return memory_sync(memdir, bare, branch)
    at = next((f[len("--lock-at="):] for f in flags if f.startswith("--lock-at=")), None)
    try:
        with memory_paths.locked(memdir, at):
            return memory_sync(memdir, bare, branch)
    except memory_paths.Blocked as e:
        sys.stderr.write(f"not synced this time: {e}\n")
        return 1


def say_under_way(memdir: str) -> int:
    """A merge (or the like) is someone's to finish, whoever began it: staging its files would mark the conflicts in them
    resolved."""
    import memory_paths
    sys.stderr.write(f"a merge or the like is under way in {memdir}; nothing is committed until it is finished. Take the conflict marks "
                     f"out of {', '.join(memory_paths.unfinished(memdir)[:5])}, then run: {memory_paths.finish_with(memdir)}\n")
    return memory_paths.UNDER_WAY


def memory_sync(memdir: str, bare: str, branch: str) -> int:
    import memory_paths
    MG = memory_paths.GIT
    if memory_paths.under_way(memdir):
        return say_under_way(memdir)
    for p in MEMORY_PATHS:
        if os.path.lexists(pathlib.Path(memdir) / p) or git(memdir, "ls-files", "--error-unmatch", "--", p).returncode == 0:
            git(memdir, *MG, "add", "-A", "--", p, check=True)   # a failed one (the index locked) is a failed sync
    try:
        left = memory_paths.unstage_refused(memdir)
    except memory_paths.Unreadable as e:
        sys.stderr.write(f"what was staged can't be checked, nothing committed ({e})\n")
        return 1
    if left:
        sys.stderr.write("left in the folder, not committed (a memory branch holds only plain notes): " + "; ".join(left) + "\n")
    files = _z(git(memdir, "diff", "--cached", "--name-only", "--no-renames", "-z", "--", "memory/", "STATE.md", check=True, text=False))
    if files:
        git(memdir, *MG, "--literal-pathspecs", "commit", "-q", "-m", "brunna: sync memory/STATE.md", "--", *files, check=True)
    up = out(memdir, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").strip()
    track = f"refs/remotes/{up}" if up and "/" in up else names.repo_ref("memory-remote")
    if BROKER:   # the platform's memory bare repo is no path of the project's: the broker fetches it
        r = subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve().parent / "broker_op.py"),
                            "memory-fetch", track], cwd=memdir)
        if r.returncode != 0:
            return 1
    else:
        git(memdir, *MG, "fetch", "-q", bare, f"+refs/heads/{branch}:{track}", check=True)
    head, remote = out(memdir, "rev-parse", "HEAD").strip(), out(memdir, "rev-parse", track).strip()
    if git(memdir, "merge-base", "--is-ancestor", remote, head).returncode != 0:
        if memory_paths.under_way(memdir):
            return say_under_way(memdir)
        r = git(memdir, *MG, "merge", "--no-edit", "-q", remote)
        if r.returncode != 0:
            if (files := memory_paths.undo_conflict(memdir, remote, r.returncode)) is not None:
                sys.stderr.write(f"the notes here and the platform's both changed {', '.join(files[:5])}; the merge was undone. Someone "
                                 f"has to merge them: git -C '{memdir}' fetch -q '{bare}' {branch} && git -C '{memdir}' merge FETCH_HEAD, "
                                 f"take the conflict marks out, then git -C '{memdir}' commit -a -m merge\n")
                return memory_paths.CONFLICT
            if memory_paths.under_way(memdir):
                return say_under_way(memdir)
            sys.stderr.write(f"the notes could not be merged with the platform's: {memory_paths.scrub(r.stderr or r.stdout).strip()[-300:]}\n")
            return 1
        head = out(memdir, "rev-parse", "HEAD").strip()
    if head == remote:
        return 0
    sys.stdout.flush()
    return subprocess.run([REAL_GIT, "-C", memdir, "bundle", "create", "-q", "-", "HEAD", f"^{remote}"],
                          stdout=sys.stdout.buffer).returncode


def op_memory_remotes(ws: str, branch: str) -> int:
    """JSON {remote: [urls]}: the remotes this repo knows to have <branch> (its remote-tracking refs; nothing is asked over
    the network)."""
    have = {}
    for r in out(ws, "remote").split():
        if git(ws, "rev-parse", "-q", "--verify", f"refs/remotes/{r}/{branch}").returncode == 0:
            have[r] = out(ws, "remote", "get-url", "--all", r).splitlines()
    return emit(have)


def op_exclude(repo: str, pattern: str) -> int:
    """pattern into the repo's .git/info/exclude (shared by its worktrees) when it isn't there yet. A project whose git
    goes through the platform (its sandbox names the broker's socket) asks the broker: none of its sandboxes writes a
    git dir (docs/design/git-broker.md, step 5, slice 5c)."""
    if names.env("GIT_SOCKET"):
        return subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve().parent / "broker_op.py"),
                               "exclude-add", pattern], cwd=repo).returncode
    common = out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    if not common:
        return 1
    ex = pathlib.Path(common) / "info" / "exclude"
    lines = ex.read_text().splitlines() if ex.exists() else []
    if pattern not in lines:
        ex.parent.mkdir(parents=True, exist_ok=True)
        ex.write_text("\n".join(lines + [pattern]) + "\n")
    return 0


def op_session_folders(ws: str, folders: str, seconds: str, most: str, *settings: str) -> int:
    """JSON {"repos": [folders in ws, not ws, with a .git folder that has a HEAD], "others": [the ones with any other .git:
    a file, a link, a folder without one], "settings": [other folders holding one of these settings files], "over": why it
    stopped early, or null}, as relative paths. Nothing followed, nothing read."""
    end, left, cap = time.monotonic() + float(seconds), int(folders), int(most)
    repos, others, found, over, todo = [], [], [], None, [""]
    tops = {s.split("/")[0].casefold() for s in settings}
    for rel in todo:   # grows as it goes: the nearest first
        left -= 1
        if left < 0 or time.monotonic() > end:
            over = "more folders than are looked through" if left < 0 else "it took too long"
            break
        here = os.path.join(ws, rel) if rel else ws
        try:
            with os.scandir(here) as it:
                got = [(e.name, e.is_dir(follow_symlinks=False)) for e in it]
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EPERM, errno.ENOENT, errno.ENOTDIR) or not rel:   # no session opens those
                over = over or f"{rel or '.'}: {e.strerror}"
            continue
        names_ = {n.casefold() for n, _d in got}
        if rel and ".git" in names_ and os.path.lexists(os.path.join(here, ".git")):   # as the volume opens it
            dot = os.path.join(here, ".git")
            real = stat.S_ISDIR(os.lstat(dot).st_mode) if os.path.lexists(dot) else False
            (repos if real and os.path.lexists(os.path.join(dot, "HEAD")) else others).append(rel)
        elif rel and names_ & tops and any(os.path.lexists(os.path.join(here, *s.split("/"))) for s in settings):
            found.append(rel)
        if max(len(repos), len(others), len(found)) > cap:
            over = "more repos or settings files than are listed"
            break
        # never inside a git dir (in another case only where the volume opens it as one); the memory checkout is the
        # platform's, and holds notes only
        folds = ".git" not in {n for n, _d in got} and os.path.lexists(os.path.join(here, ".git"))
        todo += [os.path.join(rel, n) if rel else n for n, d in sorted(got)
                 if d and n != ".git" and not (folds and n.casefold() == ".git") and (rel or n != ".agent-memory")]
    return emit({"repos": repos, "others": others, "settings": found, "over": over})


def op_save(ws: str, folder: str, name: str) -> int:
    """stdin's bytes into <ws>/<folder>/<name>, a new file (a number added when the name is taken); prints its path
    relative to ws."""
    if "/" in folder or "/" in name or folder.startswith(".") or not name:
        return 2
    d = pathlib.Path(ws) / folder
    d.mkdir(exist_ok=True)
    data, stem = sys.stdin.buffer.read(), name
    for i in range(1, 1000):
        try:
            fd = os.open(d / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        except FileExistsError:
            name = f"{i}-{stem}"
            continue
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        print(f"{folder}/{name}")
        return 0
    return 1


def op_head(ws: str) -> int:
    """JSON {branch, dirty}: the checked-out branch (null when detached) and whether tracked files have changes. A git
    that fails (exit 128: it can't read the repo, or the sandbox denied it something) is an error, not a detached HEAD
    or a clean tree: symbolic-ref -q exits 1 only for a detached HEAD."""
    b = git(ws, "symbolic-ref", "--short", "-q", "HEAD")
    if b.returncode not in (0, 1):
        sys.stderr.write(f"git symbolic-ref: {b.stderr.strip()[-300:]}\n")
        return 1
    s = git(ws, "status", "--porcelain", "--untracked-files=no", check=True)
    return emit({"branch": b.stdout.strip() if b.returncode == 0 else None, "dirty": bool(s.stdout.strip())})


def op_rev(ws: str, *flags: str) -> int:
    """JSON {commit}: the commit HEAD names (a project's own service's version, docs/design/service-ecosystem.md step
    11), or with --base its main branch's, whatever is checked out (own-service-copies.md); a git that fails is an
    error, never a version."""
    ref = "HEAD"
    if flags == ("--base",):
        if not (base := base_branch(ws)):
            sys.stderr.write("rev: no main or master branch\n")
            return 1
        ref = f"refs/heads/{base}"
    r = git(ws, "rev-parse", "--verify", "-q", ref)
    if r.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", r.stdout.strip()):
        sys.stderr.write(f"git rev-parse: {r.stderr.strip()[-300:]}\n")
        return 1
    return emit({"commit": r.stdout.strip()})


README_NAMES = ("README.md", "README", "readme.md", "README.rst", "README.txt", "Readme.md")


def op_first_look(ws: str) -> int:
    """JSON {readme, commits, tree} for a first summary of a newly connected project (bin/first-look.py): read from the
    committed tree (a README that is a link is a link blob, never what it points to), each capped."""
    tree = [x for x in out(ws, "ls-tree", "--name-only", "HEAD").splitlines() if x][:120]
    readme = ""
    for name in README_NAMES:
        if name in tree:
            kind = out(ws, "ls-tree", "HEAD", "--", name).split()
            if kind and kind[0] == "100644":   # a regular file, not a link (120000) or a submodule
                readme = out(ws, "show", f"HEAD:{name}")[:12000]
            break
    commits = [x for x in out(ws, "log", "-30", "--format=%as %s").splitlines() if x]
    count = out(ws, "rev-list", "--count", "HEAD").strip()
    return emit({"readme": readme, "commits": commits, "tree": tree, "commit_count": int(count) if count.isdigit() else 0})


def op_bundle_head(ws: str) -> int:
    """stdout: a bundle of the checked-out branch (its whole history)."""
    b = out(ws, "symbolic-ref", "--short", "-q", "HEAD").strip()
    if not b:
        return 1
    return git(ws, "bundle", "create", "-q", "-", f"refs/heads/{b}", text=False, real=True, stdout=sys.stdout.buffer).returncode


NO_BRANCH = 4


def op_bundle_branch(ws: str, branch: str, *have: str) -> int:
    """stdout: a bundle of refs/heads/<branch>, less what the commits in <have> reach (only the ones this repo has: a
    bundle's prerequisites must exist here). The caller fetches it into a bare repo that holds those commits."""
    if git(ws, "check-ref-format", "--branch", branch).returncode != 0 or branch.startswith("-"):
        sys.stderr.write(f"not a branch name: {branch}\n")
        return 2
    ref = f"refs/heads/{branch}"
    if git(ws, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").returncode != 0:
        sys.stderr.write(f"no branch {branch} in this repo\n")
        return NO_BRANCH
    known = [h for h in have if len(h) in (40, 64) and all(c in "0123456789abcdef" for c in h)
             and git(ws, "cat-file", "-e", f"{h}^{{commit}}").returncode == 0]
    if out(ws, "rev-list", "--count", ref, "--not", *known, "--").strip() == "0":
        # the remote has every commit (git's bundle would print its header before refusing an empty one): the ref
        # may still have to move there, a new branch at a known commit, say
        sys.stdout.write(out(ws, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").strip())
        return NOTHING
    r = git(ws, "bundle", "create", "-q", "-", ref, *(f"^{h}" for h in known), text=False, real=True, stdout=sys.stdout.buffer,
            stderr=subprocess.PIPE)
    sys.stderr.write((r.stderr or b"").decode(errors="replace"))
    return r.returncode


def op_set_origin(ws: str, url: str, branch: str) -> int:
    """origin = url, and the branch tracks origin's branch of the same name (the platform pushed it)."""
    has = git(ws, "remote", "get-url", "origin").returncode == 0
    for args in (["remote", "set-url" if has else "add", "origin", url],
                 ["config", f"branch.{branch}.remote", "origin"],
                 ["config", f"branch.{branch}.merge", f"refs/heads/{branch}"]):
        if git(ws, *args).returncode != 0:
            return 1
    return 0


def op_origin_urls(ws: str) -> int:
    url = git(ws, "remote", "get-url", "origin")
    if url.returncode != 0:
        return emit({"url": None, "push": []})
    urls = out(ws, "remote", "get-url", "--all", "origin").splitlines()
    push = out(ws, "remote", "get-url", "--push", "--all", "origin").splitlines()
    return emit({"url": url.stdout.strip(), "urls": urls, "push": push})


def op_repoint_origin(ws: str, url: str) -> int:
    """Fetch and push both go to url: a pushurl left behind would keep pushing to the old repo."""
    if git(ws, "remote", "get-url", "origin").returncode != 0:
        return 0 if git(ws, "remote", "add", "origin", url).returncode == 0 else 1
    for key in ("remote.origin.url", "remote.origin.pushurl"):   # several url lines: all of them go
        if git(ws, "config", "--local", "--unset-all", key).returncode not in (0, 5):   # 5: there was none
            return 1
    return 0 if git(ws, "config", "--local", "remote.origin.url", url).returncode == 0 else 1


def op_set_identity(ws: str, name: str, email: str) -> int:
    """The repo's commits carry this name and email (its own config; worktrees share it)."""
    if any(c in name + email for c in "\n\r\0") or "@" not in email:
        sys.stderr.write("set-identity: a name and an email address, one line each\n")
        return 2
    for key, value in (("user.name", name), ("user.email", email)):
        if git(ws, "config", "--local", key, value).returncode != 0:
            return 1
    return 0


MAX_RUNS = 5000


def op_test_runs(repo: str, since: str, at: str = "") -> int:
    """Read here, as the project: the git dir is the project's to write (a link or a FIFO in the file's place is
    refused by the reader, never followed)."""
    common = out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    if not common:
        sys.stderr.write("not a git repo\n")
        return 1
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import tiers
    try:
        cut = datetime.datetime.fromisoformat(since)
    except ValueError:
        sys.stderr.write(f"since: not an ISO time: {since}\n")
        return 2
    keep = []
    for r in tiers.RunLog(pathlib.Path(common), pathlib.Path(at) if at else None).records():
        try:
            if datetime.datetime.fromisoformat(str(r.get("at"))) >= cut:
                keep.append(r)
        except (ValueError, TypeError):
            continue
    return emit(keep[-MAX_RUNS:])


def op_flaky(repo: str, since: str, at: str = "") -> int:
    """Read here, as the project, like test-runs: the tier cache is in the project's git dir."""
    common = out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    if not common:
        sys.stderr.write("not a git repo\n")
        return 1
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import tiers
    try:
        cut = datetime.datetime.fromisoformat(since)
    except ValueError:
        sys.stderr.write(f"since: not an ISO time: {since}\n")
        return 2
    keep = []
    for r in tiers.flaky_records(pathlib.Path(common), pathlib.Path(at) if at else None):
        try:
            if datetime.datetime.fromisoformat(str(r.get("at"))) >= cut:
                keep.append({k: r.get(k) for k in ("at", "run", "tier", "module", "caller", "beside")})
        except (ValueError, TypeError):
            continue
    return emit(sorted(keep, key=lambda r: str(r.get("at")))[-MAX_RUNS:])


def op_rename_platform_dirs(common: str, top: str, src: str, dst: str, parts: str = "git,workspace",
                            *flags: str) -> int:
    """brunna migrate-names (docs/design/rename-migrate.md, step 3.1): the platform's folders and refs in this repo
    moved from one spelling to the other (bin/repo_names.py; no git run). Flags: --check (JSON {steps, kept, refused},
    nothing written), --stale (an old workspace folder beside the live one is kept), --only=<JSON record> (exactly
    what an earlier move's record names, back). Otherwise JSON {moved, deleted, kept, refs, exclude, record}, or exit 1
    with the refusal on stderr."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import repo_names
    if src not in names.all("repo_dir") or dst not in names.all("repo_dir") or src == dst:
        sys.stderr.write("rename-platform-dirs: the two spellings of the platform's folder, one to the other\n")
        return 2
    which = tuple(x for x in parts.split(",") if x in ("git", "workspace"))
    only = None
    for f in flags:
        if f.startswith("--only="):
            try:
                only = json.loads(f[len("--only="):])
            except ValueError:
                only = None
            if not isinstance(only, dict):
                sys.stderr.write("rename-platform-dirs: --only takes a JSON object (a move's record)\n")
                return 2
        elif f not in ("--check", "--stale"):
            sys.stderr.write(f"rename-platform-dirs: unknown flag {f}\n")
            return 2
    stale = "--stale" in flags
    if "--check" in flags:
        return emit(repo_names.plan(common, top or None, src, dst, which, only, stale))
    try:
        return emit(repo_names.move(common, top or None, src, dst, which, only, stale))
    except repo_names.Refused as e:
        sys.stderr.write(f"{e}\n")
        return 1


OPS = {"rename-platform-dirs": op_rename_platform_dirs, "session-folders": op_session_folders, "test-runs": op_test_runs, "flaky": op_flaky, "worktrees": op_worktrees, "ignored": op_ignored, "ignored-sizes": op_ignored_sizes, "worktree-add": op_worktree_add, "worktree-at": op_worktree_at, "worktree-state": op_worktree_state, "worktree-drop": op_worktree_drop,
       "worktree-remove": op_worktree_remove, "worktree-plan": op_worktree_plan, "session-worktree": op_session_worktree,
       "session-worktree-undo": op_session_worktree_undo, "session-worktree-remove": op_session_worktree_remove, "branch-delete": op_branch_delete, "remove-dep": op_remove_dep,
       "checkout-sigs": op_checkout_sigs, "changed": op_changed, "copy-back": op_copy_back, "hooks": op_hooks,
       "hook-write": op_hook_write, "hook-remove": op_hook_remove, "hook-move": op_hook_move, "bundle-unpushed": op_bundle_unpushed, "diff-head": op_diff_head,
       "memory-sync": op_memory_sync, "memory-remotes": op_memory_remotes, "exclude": op_exclude, "save": op_save, "head": op_head, "rev": op_rev, "first-look": op_first_look,
       "bundle-head": op_bundle_head, "bundle-branch": op_bundle_branch, "set-origin": op_set_origin, "origin-urls": op_origin_urls,
       "repoint-origin": op_repoint_origin, "tracked": op_tracked,
       "set-identity": op_set_identity, "drivers": op_drivers, "resolve-base": op_resolve_base, "export": op_export,
       "ignored-new": op_ignored_new, "commit-files": op_commit_files, "branch-set": op_branch_set, "branch-diff": op_branch_diff, "branch-drop": op_branch_drop}


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in OPS:
        sys.stderr.write(f"usage: project-git-job.py {{{'|'.join(OPS)}}} …\n")
        sys.exit(2)
    try:
        sys.exit(OPS[sys.argv[1]](*sys.argv[2:]))
    except PermissionError as e:
        # a write this job's own code makes (copy-back, a removal), run as the project under its sandbox: refused there
        # (git's own refusals come back as its exit code and stderr, not here)
        sys.stderr.write(f"{sys.argv[1]}: writing {e.filename} was refused ({e.strerror}); this job runs as the project, "
                         "under its sandbox\n")
        sys.exit(1)
