#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""A branch call's graded tests, neutral (docs/design/delegated-branches.md D4): the project's tiers, as of the base
commit, run on the base and on the result under the test profile, and the result graded test by test against the base.

  grade(project, repo, base, result, doc, logs) → dict   the whole step: which tiers, the base's runs (cached), the
                                               result's, a rerun of a tier whose tests regressed, and the verdict
  run_tier(project, repo, commit, tier, …) → TierRun     one tier on a fresh export of a commit: the base's harness laid
                                               over it, the export read-only but for the tier's `writes:`, its report
                                               read from a pipe the platform holds
  harness(tier, files) → [path]                what runs and judges a tier: its `harness:` and the files its run: names

Why it is built so (D4, "Open for the grading"): the tests are the agent's code, no one has read it yet, and they run in
the same sandbox as their runner. So no test writes the tree (another module's test file, the harness), the runner's
outcomes come back on pipes no other module holds, and the report on one only the runner holds: a test can fake its own
outcomes (its code is in the commit, which the review and the session read), not another's. A tier that gives no report
there is graded by its exit alone. Each run gets its own export and temp folder, and what it left running is stopped
before the next one starts.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shlex
import shutil
import stat
import subprocess
import sys
import threading
from typing import NamedTuple

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import delegate  # noqa: E402
import delegate_setup  # noqa: E402
import hubconf  # noqa: E402
import i18n  # noqa: E402
import isolation  # noqa: E402
import names  # noqa: E402
import policy  # noqa: E402
import proc_tree  # noqa: E402
import tiers as tiers_mod  # noqa: E402

_ = i18n.domain(__file__)

DEFAULT_TIMEOUT_S = 1800
DRAIN_WAIT_S = 20         # how long the report pipe may stay open after the tier's stop
TAIL_LINES = 40
EXIT = "(exit)"           # a tier's own entry in a grade: its exit, for a tier graded without a report
# the platform's own files a cached base run depends on: a change to how a run is confined runs the base again
CODE = ("delegate_tests.py", "delegate_setup.py", "delegate.py", "policy.py", "seatbelt.py", "isolation.py", "proc_tree.py")


class TierRun(NamedTuple):
    tier: str
    status: str               # pass | fail | timeout | error (it couldn't run: why says)
    report: dict | None       # {test id: outcome} from the report pipe; None: the tier gave none (graded by its exit)
    tail: str                 # the output's last lines
    why: str | None = None


def shadows(held: list[str], base_files, result_files) -> list[str]:
    """Files the result adds beside a harness file under a standard module's name (bin/json.py, bin/queue/…): the
    runner's own imports would load them, before it keeps its descriptors. They are taken out of the test export as a
    harness file the base doesn't have is, and listed with the harness's changes."""
    folders = {str(pathlib.PurePosixPath(h).parent) for h in held}
    out = []
    for f in sorted(set(result_files) - set(base_files)):
        for d in folders:
            rest = f if d == "." else f[len(d) + 1:] if f.startswith(d + "/") else None
            if rest is None:
                continue
            first = rest.split("/")[0]
            stem = first.split(".")[0]
            if stem in sys.stdlib_module_names and (first == stem or "/" not in rest):
                out.append(f)
                break
    return out


def _words(run: str) -> list[str]:
    try:
        return shlex.split(run, comments=False)
    except ValueError:
        return run.split()


def harness(tier: dict, files) -> list[str]:
    """What runs and judges the tier: its harness: list, and every word of its run: that is a file of the tree (the
    runner, the interpreter's wrapper), in order, once each."""
    out = list(tier.get("harness") or [])
    for w in _words(tier.get("run") or ""):
        w = w.split("=", 1)[1] if "=" in w and not w.startswith(("/", ".")) else w
        if w in files and w not in out:
            out.append(w)
    return out


def writes_problem(tier: dict, files, held: list[str]) -> str | None:
    """Why the tier's writes: can't be given here: a folder that is a file of the tree or holds one, or holds a harness
    file. None when it can."""
    for w in tier.get("writes") or []:
        w = w.rstrip("/")
        ups = {str(q) for q in pathlib.PurePosixPath(w).parents if str(q) != "."}
        hit = next((f for f in files if f == w or f.startswith(w + "/") or f in ups), None)
        if hit:
            return _("tests.{tier}: writes: {folder} holds {file}, a file of the commit: the tests would rewrite it",
                     tier=tier.get("tier"), folder=w, file=hit)
        if (h := next((h for h in held if h == w or h.startswith(w + "/")), None)):
            return _("tests.{tier}: writes: {folder} holds the harness file {file}", tier=tier.get("tier"), folder=w,
                     file=h)
    return None


def _lay(src: pathlib.Path, dst: pathlib.Path, rels: list[str]) -> None:
    """Each harness file as the base has it (src: the base's export), or gone where the base has none."""
    for rel in rels:
        s, d = src / rel, dst / rel
        for top in (src, dst):   # never through a link out of the export
            if any((top / up).is_symlink() for up in pathlib.PurePosixPath(rel).parents):
                raise OSError(0, f"{rel}: a folder on its way is a link")
        if d.is_symlink() or d.is_file():
            d.unlink()
        elif d.is_dir():
            shutil.rmtree(d)
        if s.is_file() and not s.is_symlink():
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(s, d)
            os.chmod(d, stat.S_IMODE(s.stat().st_mode))


def _make_inside(top: pathlib.Path, rel: str) -> None:
    """A writes: folder, made one component at a time: a link or a file on the way refuses it (OSError), never
    followed."""
    d = top
    for part in pathlib.PurePosixPath(rel).parts:
        d = d / part
        if d.is_symlink() or (d.exists() and not d.is_dir()):
            raise OSError(0, f"{rel}: {d.relative_to(top)} is not a folder of the export")
        if not d.exists():
            d.mkdir(mode=0o700)


def _drain(fd: int, box: list) -> None:
    got, n = [], 0
    with os.fdopen(fd, "rb") as f:
        while chunk := f.read(1 << 16):
            n += len(chunk)
            if n <= delegate.REPORT_LIMIT:
                got.append(chunk)
    box.append(b"".join(got) if n <= delegate.REPORT_LIMIT else None)


def _tail(path: pathlib.Path) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 64 * 1024))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-TAIL_LINES:])


def run_tier(project: str, repo, commit: str, tier: dict, held: list[str], base_export: pathlib.Path | None,
             log: pathlib.Path, timeout_s: int, setup=None) -> TierRun:
    """The tier on a fresh export of commit, under the test profile: held (the harness) laid over it from base_export
    (None: the commit is the base itself), its writes: made, the rest read-only. Its output goes to log (outside the
    run folder); its report, when the tier declares one, comes back on a pipe (TEST_REPORT=/dev/fd/<n>)."""
    name = tier["tier"]
    try:
        x = delegate.make(project, repo, commit)
    except delegate.Refused as e:
        return TierRun(name, "error", None, "", str(e))
    run_dir = x.path.parent
    try:
        try:
            if base_export is not None:
                _lay(base_export, x.path, held)
            if (why := writes_problem(tier, set(x.tree), held)):
                return TierRun(name, "error", None, "", why)
            for w in tier.get("writes") or []:
                _make_inside(x.path, w)
        except OSError as e:
            return TierRun(name, "error", None, "", _("its harness or its writes: folders can't be laid out: {why}",
                                                      why=e.strerror or e))
        try:
            delegate_setup.lay(project, setup, x.tmp)
        except OSError as e:
            return TierRun(name, "error", None, "", _("the project's packages can't be copied: {why}",
                                                      why=e.strerror or e))
        spec = policy.test_profile(x.path, x.tmp, held, list(tier.get("writes") or []))
        try:
            suffix, text = isolation.test_render(spec)
        except OSError as e:
            return TierRun(name, "error", None, "", _("the test profile can't be made here: {why}",
                                                      why=e.strerror or e))
        prof = run_dir / f"profile{suffix}"
        prof.write_text(text)
        env = isolation.test_env(spec)
        if "--frozen" in _words(tier["run"]):   # the tier's own choice, as at the merge gate; uv refuses the two together
            env.pop("UV_LOCKED", None)
        env.update(LANG=os.environ.get("LANG") or "en_US.UTF-8", PYTHONDONTWRITEBYTECODE="1",
                   GIT_CEILING_DIRECTORIES=str(run_dir))
        (x.tmp / "cache" / "tier").mkdir(parents=True, exist_ok=True)
        names.env_set(env, "TIER_CACHE", str(x.tmp / "cache" / "tier"))
        r = w = None
        if tier.get("report"):
            r, w = os.pipe()
            env["TEST_REPORT"] = f"/dev/fd/{w}"
        box: list = []
        reader = threading.Thread(target=_drain, args=(r, box), daemon=True) if r is not None else None
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "wb") as out:
            out.write(f"$ {tier['run']}\n".encode())
            out.flush()
            try:
                p = subprocess.Popen(isolation.test_argv(prof, ["/bin/sh", "-c", tier["run"].replace("{jobs}", "4")]),
                                     cwd=x.path, env=env, stdout=out, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, start_new_session=True, pass_fds=(w,) if w else ())
            except OSError as e:
                if r is not None:
                    os.close(r)
                return TierRun(name, "error", None, "", _("it couldn't be started: {why}", why=e.strerror or e))
            finally:
                if w is not None:
                    os.close(w)
            if reader:
                reader.start()
            timed_out = False
            try:
                rc = p.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                rc = None
            proc_tree.stop(p, grace=3)
            p.wait()
            proc_tree.sweep(run_dir)
        if reader:
            reader.join(DRAIN_WAIT_S)
        tail = _tail(log)
        if timed_out:
            return TierRun(name, "timeout", None, tail, _("over {minutes} minutes", minutes=timeout_s // 60))
        report = None
        data = box[0] if box else None
        if reader and reader.is_alive():
            return TierRun(name, "error", None, tail, _("its report pipe was still held after it ended"))
        if data:
            try:
                report = delegate.parse_report(data, _("{tier}'s report", tier=name))
            except delegate.Refused as e:
                return TierRun(name, "error", None, tail, str(e))
        return TierRun(name, "pass" if rc == 0 else "fail", report, tail)
    finally:
        proc_tree.sweep(run_dir)   # a run stopped on the way out too, before its folder goes
        delegate.remove(x.path)


def _entries(run: TierRun) -> dict[str, str]:
    """A run as test outcomes: its report, or its exit as one entry when it gave none."""
    if run.report is not None:
        return dict(run.report)
    return {f"{run.tier}::{EXIT}": "pass" if run.status == "pass" else "fail"}


# ---------- the base's runs, kept ----------

def _code_digest() -> str:
    h = hashlib.sha256()
    for f in CODE:
        try:
            h.update((BIN / f).read_bytes())
        except OSError:
            h.update(b"-")
    return h.hexdigest()


def _key(project: str, tree: dict, tier: dict, held: list[str], setup=None) -> str:
    """A base run's key: the tree, the tier as declared, its harness, the packages it was lent, and the platform's code
    that confines it."""
    blob = json.dumps([project, sorted(tree.items()), tier, held, setup and setup.name, _code_digest()], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _cache_dir(project: str) -> pathlib.Path:
    return hubconf.STATE / "delegate-tests" / project


def _cached(project: str, key: str) -> TierRun | None:
    try:
        got = json.loads((_cache_dir(project) / f"{key}.json").read_text())
        return TierRun(got["tier"], got["status"], got["report"], got["tail"], got.get("why"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _keep(project: str, key: str, run: TierRun) -> None:
    if run.status not in ("pass", "fail"):
        return   # a timeout or an error is the machine's, not the base's: run again next time
    d = _cache_dir(project)
    d.mkdir(parents=True, exist_ok=True)
    part = d / f"{key}.json.part"
    part.write_text(json.dumps(run._asdict()))
    os.replace(part, d / f"{key}.json")


# ---------- the whole step ----------

def changed(base_tree: dict, result_tree: dict) -> list[str]:
    return sorted(p for p in set(base_tree) | set(result_tree) if base_tree.get(p) != result_tree.get(p))


def _tests_problem(doc: dict) -> str | None:
    """Why the tests: of an entry read from a commit can't be used: what becomes a path here has to be one inside it."""
    import registry
    tests = doc.get("tests") or []
    if not isinstance(tests, list) or not all(isinstance(t, dict) for t in tests):
        return _("the base's tests: is not a list of tiers")
    for t in tests:
        name, held, writes = t.get("tier"), t.get("harness") or [], t.get("writes") or []
        if not isinstance(name, str) or not registry.MODEL_POINT.match(name) or not isinstance(t.get("run"), str):
            return _("the base declares a tier without a plain name or a run:")
        if not isinstance(held, list) or not isinstance(writes, list):
            return _("tests.{tier}: harness: and writes: are lists", tier=name)
        if (why := next((w for x in [*held, *writes] if (w := registry.repo_path_problem(x))), None)):
            return f"tests.{name}: {why}"
    return None


def base_doc(project: str, export: pathlib.Path) -> dict:
    """The project's entry as of the base (D4: the grading is the base's): the hub's own from its tree, another
    project's from the registry (its declaration isn't in its repo)."""
    import registry
    import yaml
    if project == hubconf.hub_project():
        f = export / "projects" / f"{project}.yaml"
        try:
            got = yaml.safe_load(f.read_text()) if f.is_file() and not f.is_symlink() else None
        except (OSError, yaml.YAMLError):
            got = None
        doc = tiers_mod.upgrade(got) if isinstance(got, dict) else {}
        if (why := _tests_problem(doc)):   # a follow-up's base is agent-written, and no registry check has read it
            raise delegate.Refused(why)
        return doc
    return registry.refresh()["projects"].get(project) or {}


def grade(project: str, repo, base: str, result: str, logs: pathlib.Path, doc: dict | None = None,
          timeout_s: int | None = None, setup=None) -> dict:
    """The graded tests of a result commit against its base (D4), with doc the project's entry as of the base (its
    tests:; base_doc when None) and setup the packages lent (delegate_setup). {tested, why, passed, tiers: [{tier, how, base, result, regressed, vanished, still, flaky, why}],
    harness_changed}. tested False: nothing graded it, why says; passed: tested, and no tier regressed."""
    if (why := isolation.test_refusal()):
        return {"tested": False, "why": why, "passed": False, "tiers": [], "harness_changed": []}
    try:
        bx = delegate.make(project, repo, base)
    except delegate.Refused as e:
        return {"tested": False, "why": str(e), "passed": False, "tiers": [], "harness_changed": []}
    try:
        try:
            rx = delegate.make(project, repo, result)
        except delegate.Refused as e:
            return {"tested": False, "why": str(e), "passed": False, "tiers": [], "harness_changed": []}
        result_tree = dict(rx.tree)
        delegate.remove(rx.path)
        doc = base_doc(project, bx.path) if doc is None else doc
        todo = tiers_mod.selected(doc, changed(bx.tree, result_tree), "merge")
        out, harness_changed = [], set()
        for tier in todo:
            held = harness(tier, set(bx.tree))
            harness_changed.update(h for h in held if bx.tree.get(h) != result_tree.get(h))
            bad = shadows(held, bx.tree, result_tree)
            harness_changed.update(bad)
            limit = timeout_s or (tier_timeout(tier) or DEFAULT_TIMEOUT_S)
            out.append(_grade_tier(project, repo, base, result, tier, held, bx, logs, limit, bad, setup))
    finally:
        delegate.remove(bx.path)
    used = [t for t in out if t["how"] != "not used"]
    if not used:
        why = "; ".join(f"{t['tier']}: {t['why']}" for t in out if t["why"]) or _("no tier runs for this change")
        return {"tested": False, "why": why, "passed": False, "tiers": out, "harness_changed": sorted(harness_changed)}
    # a test the base passed and the result's report doesn't name fails it too: a sibling that cut its module short
    # (a signal) leaves no trace but the missing names, and a test the change deleted shows in the diff
    return {"tested": True, "why": None, "passed": all(not t["regressed"] and not t["vanished"] for t in used),
            "tiers": out,
            "harness_changed": sorted(harness_changed)}


def harness_changed(project: str, repo, base: str, result: str) -> list[str]:
    """grade()'s harness_changed alone, nothing run: what a call without tests still says. Raises what an export or its entry can."""
    trees, doc = [], None
    for commit in (base, result):
        x = delegate.make(project, repo, commit)
        try:
            trees.append(dict(x.tree))
            doc = doc or base_doc(project, x.path)
        finally:
            delegate.remove(x.path)
    old, new = trees
    out = set()
    for tier in tiers_mod.selected(doc, changed(old, new), "merge"):
        held = harness(tier, set(old))
        out.update(h for h in held if old.get(h) != new.get(h))
        out.update(shadows(held, old, new))
    return sorted(out)


def tier_timeout(tier: dict) -> int | None:
    import registry
    return registry.every_minutes(str(tier["timeout"])) * 60 if tier.get("timeout") else None


def _grade_tier(project, repo, base, result, tier, held, bx, logs, limit, shadowing=(), setup=None) -> dict:
    name = tier["tier"]
    row = {"tier": name, "how": "not used", "base": None, "result": None, "regressed": [], "vanished": [], "still": [],
           "flaky": [], "why": None}
    key = _key(project, bx.tree, tier, held, setup)
    keep = setup is None or setup.name is not None   # without packages the project declares, an outcome is this call's only
    b = _cached(project, key) if keep else None
    if b is None:
        b = run_tier(project, repo, base, tier, held, None, logs / f"{name}-base.log", limit, setup)
        if b.report and any(o in delegate.BAD for o in b.report.values()):
            # a test that failed by chance would count as the base's own failure, for good: a second run, and a test
            # bad in the base is one bad in both
            again = run_tier(project, repo, base, tier, held, None, logs / f"{name}-base-again.log", limit, setup)
            if again.report is not None:
                merged = {t: ("pass" if o in delegate.BAD and again.report.get(t) == "pass" else o)
                          for t, o in b.report.items()}
                b = b._replace(report=merged)
        if keep:
            _keep(project, key, b)
    row["base"] = b.status
    if b.status not in ("pass", "fail"):
        row["why"] = _("it couldn't run on the base: {why}", why=b.why)
        return row
    if b.report is None and b.status != "pass":
        row.update(why=_("it fails on the base and gives no report to grade by test"), tail=b.tail)
        return row
    if b.report is not None and not any(o == "pass" for o in b.report.values()):
        row["why"] = _("no test of it passes on the base")
        return row
    # the result's runs: the shadowing files laid over from the base too, which has none of them: gone
    on_result = [*held, *shadowing]
    r = run_tier(project, repo, result, tier, on_result, bx.path, logs / f"{name}-result.log", limit, setup)
    row["result"] = r.status
    row["how"] = "by test" if b.report is not None else "by exit"
    g = _judge(b, r)
    if g is None:
        row.update(regressed=[f"{name}::{EXIT}"], tail=r.tail,
                   why=r.why or _("it gave no report on the result, where it gave one on the base"))
        return row
    if g.regressed or g.vanished:   # once more, in a fresh export: one that passes then is flaky, not a regression
        again = run_tier(project, repo, result, tier, on_result, bx.path, logs / f"{name}-rerun.log", limit, setup)
        g2 = _judge(b, again)
        if g2 is not None:   # graded the same way as the first (a rerun with no report changes nothing)
            # flaky only what the rerun's report says passed: a test it doesn't name, or names bad, stays as it was
            # (a sibling that cut its module short in the rerun alone must not clear it); an item the rerun cut short
            # is kept as its own error
            passed = {t for t, o in _entries(again).items() if o == "pass"}
            row["flaky"] = sorted((set(g.regressed) | set(g.vanished)) & passed)
            cut = {t for t in g2.regressed if t.partition("::")[0] == t.partition("::")[2]}
            g = delegate.Graded(sorted((set(g.regressed) - passed) | cut), sorted(set(g.vanished) - passed), g.still)
    row.update(regressed=g.regressed, vanished=g.vanished, still=g.still,
               tail=r.tail if g.regressed or g.vanished else "")
    return row


def _judge(b: TierRun, r: TierRun) -> delegate.Graded | None:
    """The result run against the base, or None when it can't be graded the base's way: it timed out or couldn't run,
    or the base gave a report and it gave none (a test that kills the runner ends the report with it)."""
    if r.status not in ("pass", "fail") or (b.report is not None and r.report is None):
        return None
    return delegate.grade(_entries(b), _entries(r))
