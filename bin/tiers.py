#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""The test system's declarations and results (docs/design/test-waiting.md B1–B3): one module for what a project's
tests are, which of them a change needs, and whether a run already happened. Standard library only; the runner
(bin/test-runner.py) is its one caller that runs anything.

  upgrade(doc) → doc                     a v1 registry document as v2: runtime.test becomes a `full` tier with
                                         when [merge, nightly, deploy]; runtime keeps only deploy (an emptied runtime
                                         stays {}: its presence still means <services_root>/<name>); no `code` means
                                         every file. A v2 document comes back as it is.
  is_code(doc, paths) → bool             does a change to these paths (relative to the project's folder) count as
                                         its code
  selected(doc, changed, moment) → [tier]
                                         the tiers a change needs at a moment (commit | merge | nightly | deploy);
                                         changed=None = every tier of that moment (nightly, deploy)
  affected(repo, base, head, moment, docs) → [(project, tier)]
                                         the same for every project of the repo (today the repo has one; scopes and
                                         depends_on extend it, projects-and-repos.md); base=None = every tier
  key(tree, tier, inputs, env) → str     what a result depends on: the tested tree, the declared run and jobs.max (not
                                         the worker count), the inputs' values, the tier environment, KEY_FORMAT
  Store(common_dir, at=…)                one store per repo, in its platform folder (place(): at, given by a caller
                                         that knows the project, else brunna/ in the git common dir; test-results.jsonl):
  Store(path=…)                          or the platform's for a sandboxed project (hubconf.test_results, below)
    .record(key, project, tier, ok, moment, output)
    .passed(key) → bool                  a pass not older than MAX_AGE_DAYS, unless the latest nightly run of the key
                                         failed (a flaky pass does not stay green for merges and deploys)
    .passing() → {key}                   every key that passed() now
  RunLog(common_dir, at=…)               the waiting report's measurements (test-waiting.md B7), beside the store
                                         (brunna/test-runs.jsonl): one line per tier per invocation, hits included,
                                         with how long it took. Measurement only: what counts as a pass is the store's
                                         alone, so a hit written here never extends a recorded pass's life.
    .record(**fields)                    {at, run, project, tier, moment, caller, source, result: hit|pass|fail,
                                         secs (the tier), total (from the invocation's start to this result), tree}

Which store (docs/design/git-broker.md, "Open point E"): an unsandboxed project's runs, and brunna's, keep the repo's,
read and written by whoever runs the tests, as itself (no boundary: every process of theirs is the owner's). A
sandboxed project's repo store is the project's to write, so it holds only the project's own claims: a run inside its
sandbox (a session's) keeps it, and nothing else believes it. A run started outside the sandbox (the owner's commit
hook or terminal, the git broker's gate, the nightly run) keeps the platform's store, <state>/test-results/<project>.jsonl,
which no sandbox reads or writes: it hands the run inside the keys that pass (its only hits) and records what that run
says on the relay (RelayStore, verdicts), never what the repo's git dir holds. The run log and the flaky log stay in the
repo's git dir: measurements, never a reason to skip a tier.
"""
from __future__ import annotations

import copy
import datetime
import hashlib
import json
import os
import pathlib
import sys
import stat
import subprocess

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import names  # noqa: E402  (standard library only, like this file)

KEY_FORMAT = 1           # bump when what a recorded result means changes (not on every platform commit)
MOMENTS = ("commit", "merge", "nightly", "deploy")
MAX_AGE_DAYS = 30
KEEP_LINES = 5000


def upgrade(doc: dict) -> dict:
    if not isinstance(doc, dict) or doc.get("v") != 1:
        return doc
    new = copy.deepcopy(doc)
    new["v"] = 2
    rt = new.get("runtime")
    if isinstance(rt, dict) and "test" in rt:
        test = rt.pop("test")
        if test:
            new["tests"] = [{"tier": "full", "run": test, "when": ["merge", "nightly", "deploy"]}]
    return new


def match(path: str, pattern: str) -> bool:
    return pathlib.PurePosixPath(path).full_match(pattern)


def is_code(doc: dict, paths: list[str]) -> bool:
    code = doc.get("code")
    if code is None:
        return bool(paths)
    return any(match(p, c) for p in paths for c in code)


def selected(doc: dict, changed: list[str] | None, moment: str) -> list[dict]:
    tiers = [t for t in (doc.get("tests") or []) if moment in (t.get("when") or [])]
    if changed is None:
        return tiers
    if not is_code(doc, changed):
        return []
    return [t for t in tiers if not t.get("paths") or any(match(p, g) for p in changed for g in t["paths"])]


def changed_paths(repo: pathlib.Path, base: str, head: str, git: str = "git") -> list[str]:
    """Paths that differ between two commits or trees (the runner passes the merge base and the exported tree, and its
    own git)."""
    r = subprocess.run([git, "-C", str(repo), "diff", "--name-only", "--no-renames", base, head],
                       capture_output=True, text=True, check=True)
    return [line for line in r.stdout.splitlines() if line]


def affected(repo: pathlib.Path, base: str | None, head: str, moment: str,
             docs: dict[str, dict], git: str = "git") -> list[tuple[str, dict]]:
    """docs: the repo's projects (name → v2 document). Today a repo has one project, whose folder is the repo's root,
    so its paths are the repo's paths."""
    changed = None if base is None else changed_paths(repo, base, head, git)
    return [(name, t) for name, doc in sorted(docs.items()) for t in selected(doc, changed, moment)]


def key(tree: str, tier: dict, inputs: list[list[str]], env: dict[str, str]) -> str:
    blob = [KEY_FORMAT, tree, tier.get("run"), (tier.get("jobs") or {}).get("max"), inputs, sorted(env.items())]
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()


def _open(path: pathlib.Path, flags: int) -> int:
    """Without following a link and without blocking on a FIFO; a regular file or nothing."""
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(f"{path} is not a regular file")
    return fd


def read_jsonl(path: pathlib.Path) -> list[dict]:
    try:
        fd = _open(path, os.O_RDONLY)
    except OSError:
        return []
    with os.fdopen(fd, encoding="utf-8", errors="replace") as f:
        out = []
        for line in f:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if isinstance(o, dict):
                out.append(o)
        return out


def append_jsonl(path: pathlib.Path, entry: dict) -> None:
    """One line appended (the file kept to KEEP_LINES: past it, the newer half stays)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = _open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    recs = read_jsonl(path)
    if len(recs) > KEEP_LINES:
        tmp = path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs[-KEEP_LINES // 2:]))
        tmp.replace(path)


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def place(common_dir: pathlib.Path | None, at: pathlib.Path | None = None) -> pathlib.Path:
    """The repo's platform folder the store, the run log and the tier caches live in: at, which a caller that knows the
    project passes (policy.platform_dir: <main checkout>/.brunna/ for a project whose git goes through the platform), else
    the one in the git common dir, as before."""
    return pathlib.Path(at) if at is not None else names.repo_dir(common_dir)


class RunLog:
    def __init__(self, common_dir: pathlib.Path | None, at: pathlib.Path | None = None):
        self.path = place(common_dir, at) / "test-runs.jsonl"

    def record(self, **fields) -> None:
        append_jsonl(self.path, {"at": now_iso(), **fields})

    def records(self) -> list[dict]:
        return read_jsonl(self.path)


def flaky_records(common_dir: pathlib.Path | None, at: pathlib.Path | None = None) -> list[dict]:
    """Every tier's flaky log (bin/run-tests, TEST_FLAKY in a tier's cache folder: a failed item that passed alone), each
    line with its tier's folder name as `tier`. Read as whoever reads the store: never followed through a link."""
    cache = place(common_dir, at) / "tier-cache"
    out = []
    try:
        folders = sorted(p for p in cache.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return []
    for folder in folders:
        out += [{**r, "tier": folder.name} for r in read_jsonl(folder / "flaky.jsonl")]
    return out


class Store:
    def __init__(self, common_dir: pathlib.Path | None = None, path: pathlib.Path | None = None,
                 at: pathlib.Path | None = None):
        self.path = path if path is not None else place(common_dir, at) / "test-results.jsonl"

    def passing(self, now: datetime.datetime | None = None) -> set[str]:
        """Every key that passed() now (what a wrapped run is handed as its hits)."""
        recs = self.records()
        keys = {r.get("key") for r in recs if r.get("ok") and isinstance(r.get("key"), str)}
        return {k for k in keys if self.passed(k, now, recs)}

    def records(self) -> list[dict]:
        return read_jsonl(self.path)

    def hit(self, key_: str, project: str, tier: str) -> None:
        """A hit is the run log's to note (RelayStore says it to the outer runner)."""

    def record(self, key_: str, project: str, tier: str, ok: bool, moment: str, output: str = "") -> None:
        append_jsonl(self.path, {"key": key_, "project": project, "tier": tier, "ok": ok, "moment": moment,
                                 "output": output, "at": now_iso()})

    def passed(self, key_: str, now: datetime.datetime | None = None, recs: list[dict] | None = None) -> bool:
        mine = [r for r in (self.records() if recs is None else recs) if r.get("key") == key_]
        nightly = [r for r in mine if r.get("moment") == "nightly"]
        if nightly and not nightly[-1].get("ok"):
            return False
        oks = [r for r in mine if r.get("ok")]
        if not oks:
            return False
        try:
            at = datetime.datetime.fromisoformat(oks[-1]["at"])
        except (KeyError, ValueError):
            return False
        now = now or datetime.datetime.now().astimezone()
        return (now - at).days < MAX_AGE_DAYS and mine[-1].get("ok", False)


# ---------- the relay between a wrapped run and the runner that started it (git-broker.md, "Open point E") ----------
# A sandboxed project's run started outside its sandbox re-runs itself inside it (isolation.run_as_project). The outer
# runner, the platform's process, keeps the platform's store; the inner one, in the sandbox, is handed the keys that
# pass on one inherited pipe and says what it did on another, one JSON line per event. The outer believes nothing the
# repo's git dir holds.

RELAY_VAR = "TIER_RELAY_FDS"        # "<keys>,<verdicts>": no platform prefix, so isolation.kept_env never carries a stale one
RELAY_CAP = 4 << 20                 # bytes read from either pipe
HELLO = {"relay": 1}


def _key_ok(k) -> bool:
    return isinstance(k, str) and len(k) == 64 and all(c in "0123456789abcdef" for c in k)


class RelayStore:
    """The inner run's store: hits only from the keys the outer runner handed over; every result written to the
    verdict pipe, and to the repo's store too (local: the project's own claims, which only runs inside its sandbox
    read, so they keep their hits; test-waiting B3)."""

    def __init__(self, keys: set[str], out, local: Store | None):
        self.keys, self.out, self.local = keys, out, local
        self._say(HELLO)

    def _say(self, entry: dict) -> None:
        self.out.write(json.dumps(entry) + "\n")
        self.out.flush()

    def passed(self, key_: str, now=None) -> bool:
        return key_ in self.keys

    def hit(self, key_: str, project: str, tier: str) -> None:
        self._say({"key": key_, "project": project, "tier": tier, "result": "hit"})

    def record(self, key_: str, project: str, tier: str, ok: bool, moment: str, output: str = "") -> None:
        self._say({"key": key_, "project": project, "tier": tier, "result": "pass" if ok else "fail",
                   "moment": moment, "output": output})
        if self.local is not None:
            try:
                self.local.record(key_, project, tier, ok, moment, output)
            except OSError:
                pass


def read_capped(fd: int, cap: int = RELAY_CAP) -> bytes:
    """Everything up to EOF, kept up to cap+1 bytes (past cap: the caller refuses it). Read to EOF whatever the size, so
    the writer is never left blocked on a pipe nobody drains."""
    chunks, n = [], 0
    while True:
        b = os.read(fd, 65536)
        if not b:
            break
        if n <= cap:
            chunks.append(b[:cap + 1 - n])
            n += len(chunks[-1])
    return b"".join(chunks)


def verdicts(raw: bytes, project: str, moment: str, sent: set[str]) -> tuple[bool, list[dict], list[str], bool]:
    """The inner run's lines, as the outer runner takes them: (said hello, results to record, problems, forged: a hit
    the outer never handed over, so the run's exit says nothing the outer can believe). A result is
    kept only for this project and moment with a well-formed key; a hit must be a key that was handed over. Lines are
    the project's process's words: types coerced, the output kept as an opaque short string no reader opens."""
    hello, out, problems, forged = False, [], [], False
    if len(raw) > RELAY_CAP:
        return False, [], ["the run said more than the relay takes"], True
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            problems.append("a line that isn't JSON")
            continue
        if o == HELLO:
            hello = True
            continue
        if not isinstance(o, dict) or not _key_ok(o.get("key")) or o.get("project") != project \
                or not isinstance(o.get("tier"), str) or o.get("result") not in ("hit", "pass", "fail"):
            problems.append("a line that isn't a result of this project's")
            continue
        if o["result"] == "hit":
            if o["key"] not in sent:
                forged = True
                problems.append(f"a hit for a key that wasn't handed over ({o['tier'][:40]})")
            continue
        if o.get("moment") != moment:
            problems.append(f"a result for another moment ({o['tier'][:40]})")
            continue
        out.append({"key": o["key"], "tier": o["tier"][:100], "ok": o["result"] == "pass",
                    "output": str(o.get("output") or "")[:300]})
    return hello, out, problems, forged
