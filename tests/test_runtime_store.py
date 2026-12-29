"""The store of checked copies (bin/runtime_store.py, docs/design/runtime-versions.md section 3) and the job that keeps
it (bin/update-runtimes.py), against a stand-in distribution port: no npm, no network, no model."""
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import runtime_store as store  # noqa: E402


class Dist:
    """A distribution port that writes a small executable saying its version."""
    MIN_VERSION = "2.1.300"

    def __init__(self):
        self.calls = []

    def install(self, version, folder):
        self.calls.append((version, pathlib.Path(folder)))
        exe = pathlib.Path(folder) / "node_modules" / ".bin" / "tool"
        exe.parent.mkdir(parents=True)
        exe.write_text(f"#!/bin/sh\necho {version}\n")
        exe.chmod(0o755)
        return exe


class Temp(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name).resolve()
        p = mock.patch.object(hubconf, "runtimes_dir", lambda: self.tmp / "runtimes")
        p.start()
        self.addCleanup(p.stop)
        self.dist = Dist()


class Store(Temp):
    def test_install_stages_then_renames_and_keeps_what_is_there(self):
        exe = store.install("claude", "2.1.400", self.dist)
        self.assertEqual(exe, self.tmp / "runtimes" / "claude" / "2.1.400" / "node_modules" / ".bin" / "tool")
        self.assertTrue(self.dist.calls[0][1].name.startswith(".staging-"))
        self.assertEqual(list((self.tmp / "runtimes" / "claude").glob(".staging-*")), [])
        self.assertEqual(store.install("claude", "2.1.400", self.dist), exe)
        self.assertEqual(len(self.dist.calls), 1, "already there: not installed again")
        half = self.tmp / "runtimes" / "claude" / "2.1.401"
        half.mkdir()
        store.install("claude", "2.1.401", self.dist)
        self.assertTrue((half / "installed.json").exists(), "a folder no install finished is replaced")
        with self.assertRaises(RuntimeError):
            store.install("claude", "latest", self.dist)

    def test_a_failed_install_leaves_nothing(self):
        class Broken:
            def install(self, version, folder):
                pathlib.Path(folder).mkdir(parents=True)
                raise RuntimeError("npm said no")
        with self.assertRaises(RuntimeError):
            store.install("claude", "2.1.400", Broken())
        self.assertEqual(store.versions("claude"), [])
        self.assertEqual(list((self.tmp / "runtimes" / "claude").glob(".staging-*")), [])

    def test_promote_previous_and_rollback(self):
        self.assertIsNone(store.current("claude"))
        store.install("claude", "2.1.400", self.dist)
        e = store.promote("claude", "2.1.400", "/r.json")
        self.assertEqual((e.version, e.promoted["result"]), ("2.1.400", "/r.json"))
        self.assertEqual(os.readlink(self.tmp / "runtimes" / "claude" / "current"), "2.1.400", "a relative link")
        self.assertIsNone(store.previous("claude"))
        store.install("claude", "2.1.401", self.dist)
        store.promote("claude", "2.1.401")
        self.assertEqual((store.current("claude").version, store.previous("claude").version), ("2.1.401", "2.1.400"))
        store.rollback("claude")
        self.assertEqual((store.current("claude").version, store.previous("claude").version), ("2.1.400", "2.1.401"))
        with self.assertRaises(RuntimeError):
            store.promote("claude", "2.1.999")

    def test_verify(self):
        store.install("claude", "2.1.400", self.dist)
        e = store.promote("claude", "2.1.400")
        self.assertIsNone(store.verify(e))
        st = e.exe.stat()
        e.exe.write_text("#!/bin/sh\necho X.X.XXX\n")   # same size, another content
        os.utime(e.exe, (st.st_atime, st.st_mtime))
        self.assertIsNone(store.verify(e), "checked today already: size and time only")
        (e.folder / ".verified").unlink()
        self.assertIsNotNone(store.verify(e), "the content is read once a day")
        e.exe.write_text("#!/bin/sh\necho longer than before\n")
        self.assertIsNotNone(store.verify(e))
        e.exe.unlink()
        self.assertIsNotNone(store.verify(e))

    def test_every_executable_of_a_copy_is_verified(self):
        """runtime-codex.md, Step 1: a copy whose runs execute more than its executable (Codex's code-mode host)."""
        def executables(exe):
            host = exe.parent / "host"
            host.write_text("#!/bin/sh\necho host\n")
            return [exe, host]
        self.dist.executables = executables
        store.install("claude", "2.1.400", self.dist)
        e = store.promote("claude", "2.1.400")
        self.assertEqual(list(e.promoted["also"]), ["node_modules/.bin/host"])
        self.assertIsNone(store.verify(e))
        host = e.exe.parent / "host"
        st = host.stat()
        host.write_text("#!/bin/sh\necho hosX\n")
        os.utime(host, (st.st_atime, st.st_mtime))
        self.assertIsNone(store.verify(e), "checked today already: size and time only")
        (e.folder / ".verified").unlink()
        self.assertIn("host", store.verify(e) or "")
        host.write_text("#!/bin/sh\necho a longer host\n")
        self.assertIn("host", store.verify(e) or "")
        host.unlink()
        self.assertIn("host", store.verify(e) or "")

    def test_an_entry_never_points_outside_its_folder(self):
        store.install("claude", "2.1.400", self.dist)
        e = store.promote("claude", "2.1.400")
        rec = json.loads((e.folder / store.PROMOTED).read_text())
        for bad in ("../../x", "/bin/sh"):
            (e.folder / store.PROMOTED).write_text(json.dumps({**rec, "exe": bad}))
            self.assertIsNone(store.current("claude"), bad)
        os.unlink(self.tmp / "runtimes" / "claude" / "current")
        os.symlink("../../elsewhere", self.tmp / "runtimes" / "claude" / "current")
        self.assertIsNone(store.current("claude"))

    def test_a_held_version_is_kept_and_an_old_free_one_goes(self):
        for v in ("2.1.400", "2.1.401", "2.1.402", "2.1.403"):
            store.install("claude", v, self.dist)
        store.promote("claude", "2.1.402")
        store.promote("claude", "2.1.403")
        old = time.time() - 20 * 86400
        for v in ("2.1.400", "2.1.401"):
            os.utime(self.tmp / "runtimes" / "claude" / v, (old, old))
        import fcntl
        fd = os.open(self.tmp / "runtimes" / "claude" / "2.1.401" / ".lock", os.O_RDONLY)
        fcntl.flock(fd, fcntl.LOCK_SH)
        try:
            self.assertEqual(store.prune("claude"), ["2.1.400"], "the held one stays, current and previous stay")
        finally:
            os.close(fd)
        self.assertEqual(store.prune("claude"), ["2.1.401"])
        self.assertEqual(store.versions("claude"), ["2.1.402", "2.1.403"])

    def test_hold(self):
        with store.hold("claude") as e:
            self.assertIsNone(e)
        store.install("claude", "2.1.400", self.dist)
        store.promote("claude", "2.1.400")
        with store.hold("claude", inheritable=True) as e:
            self.assertEqual(e.version, "2.1.400")


class UpdateRuntimes(Temp):
    def setUp(self):
        super().setUp()
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("update_runtimes", str(BIN / "update-runtimes.py"))
        self.m = importlib.util.module_from_spec(importlib.util.spec_from_loader("update_runtimes", loader))
        loader.exec_module(self.m)
        self.alerts = []
        for p in (mock.patch.object(self.m, "HELD", self.tmp / "held.json"),
                  mock.patch.object(self.m.alert, "once", lambda key, problems, ok, ids=None: self.alerts.append((key, problems))),
                  mock.patch.object(self.m.runtime_ports, "login_chosen", lambda n: True),
                  mock.patch.object(self.m.conformance, "record", lambda doc: self.tmp / "r.json")):
            p.start()
            self.addCleanup(p.stop)
        self.dist.latest = lambda: self.latest
        self.dist.version_of = lambda exe, env=None: "2.1.400"
        self.latest = "2.1.400"

    def doc(self, state="pass", version=None):
        return {"runtime": "claude", "version": version or self.latest, "checks": {
            "a": {"port": "agent", "kind": "safety", "state": state, "reason": "leaked" if state != "pass" else ""}}}

    def test_no_login_chosen_is_off_and_no_failure(self):
        """Nothing to check a copy with: nothing is downloaded, nobody is alerted, until the owner chooses one."""
        asked = []
        self.dist.latest = lambda: asked.append(1) or self.latest
        with mock.patch.object(self.m.runtime_ports, "login_chosen", lambda n: False), \
                mock.patch.object(self.m.runtime_ports, "login_missing", lambda n: "no login chosen"):
            had, promoted, said = self.m.first_or_new("claude", self.dist, False)
        self.assertEqual((had, promoted, asked), (True, False, []))
        self.assertIn("no login chosen", said)
        self.assertFalse([p for _k, p in [(a[0], a[1]) for a in self.alerts] if p])

    def test_first_install_then_nothing_new_then_a_new_version(self):
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            had, promoted, _said = self.m.first_or_new("claude", self.dist, first=True)
            self.assertEqual((had, promoted, store.current("claude").version), (True, True, "2.1.400"))
            had, promoted, said = self.m.first_or_new("claude", self.dist, first=True)
            self.assertEqual((had, promoted), (True, False), "--first with a copy in place does nothing")
            self.assertEqual(len(self.dist.calls), 1)
            self.assertEqual(self.m.first_or_new("claude", self.dist, first=False)[1:], (False, ""))
            self.latest = "2.1.401"
            self.assertEqual(self.m.first_or_new("claude", self.dist, first=False)[:2], (True, True))
        self.assertEqual((store.current("claude").version, store.previous("claude").version), ("2.1.401", "2.1.400"))

    def test_a_version_that_fails_is_held_back_and_said_by_check(self):
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            self.m.first_or_new("claude", self.dist, first=False)
        self.latest = "2.1.401"
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc("fail")):
            had, promoted, said = self.m.first_or_new("claude", self.dist, first=False)
        self.assertEqual((had, promoted, store.current("claude").version), (True, False, "2.1.400"))
        key, problems = self.alerts[-1]
        self.assertEqual(key, "runtime-held-claude")
        self.assertIn("leaked", problems[0])
        self.assertEqual(json.loads((self.tmp / "held.json").read_text())["claude"]["version"], "2.1.401")

    def test_below_the_floor_is_never_promoted(self):
        self.latest = "2.1.200"
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            had, promoted, _said = self.m.first_or_new("claude", self.dist, first=False)
        self.assertEqual((had, promoted), (False, False))
        self.assertIsNone(store.current("claude"))

    def test_the_users_copy_goes_up_never_down(self):
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            self.m.first_or_new("claude", self.dist, first=False)
        put = []
        self.dist.user_copy = lambda: self.tmp / "nvm-claude"
        self.dist.install_global = lambda v: put.append(v)
        for have, want in (("2.1.300", ["2.1.400"]), ("2.1.400", []), ("2.1.500", [])):
            put.clear()
            self.dist.version_of = lambda exe, env=None, have=have: have
            self.m.raise_user_copy("claude", self.dist)
            self.assertEqual(put, want, have)

    def test_a_rollback_holds_until_a_newer_version(self):
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            self.m.first_or_new("claude", self.dist, first=False)
            self.latest = "2.1.401"
            self.m.first_or_new("claude", self.dist, first=False)
            store.rollback("claude")
            self.assertEqual(store.rolled_back_from("claude"), "2.1.401")
            self.assertEqual(self.m.first_or_new("claude", self.dist, first=False)[:2], (True, False),
                             "the version left isn't promoted again the next night")
            self.assertEqual(store.current("claude").version, "2.1.400")
            self.latest = "2.1.402"
            self.assertEqual(self.m.first_or_new("claude", self.dist, first=False)[:2], (True, True))
        self.assertIsNone(store.rolled_back_from("claude"), "a promotion ends it")

    def test_what_is_promoted_is_what_was_checked(self):
        store.install("claude", "2.1.400", self.dist)
        with self.assertRaises(RuntimeError):
            store.promote("claude", "2.1.400", expect="0" * 64)
        self.assertIsNone(store.current("claude"))
        doc = {**self.doc(), "digest": "0" * 64}
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: doc):
            had, promoted, _said = self.m.first_or_new("claude", self.dist, first=False)
        self.assertEqual((had, promoted), (False, False))

    def test_held_back_clears_when_nothing_newer_is_left(self):
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            self.m.first_or_new("claude", self.dist, first=False)
        self.latest = "2.1.401"
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc("fail")):
            self.m.first_or_new("claude", self.dist, first=False)
        self.assertTrue(json.loads((self.tmp / "held.json").read_text()).get("claude"))
        self.latest = "2.1.400"   # the newer one withdrawn
        self.m.first_or_new("claude", self.dist, first=False)
        self.assertFalse(json.loads((self.tmp / "held.json").read_text()).get("claude"))
        self.assertIn(("runtime-held-claude", []), self.alerts)

    def test_no_user_copy_is_left_alone(self):
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            self.m.first_or_new("claude", self.dist, first=False)
        put = []
        self.dist.user_copy = lambda: None
        self.dist.install_global = lambda v: put.append(v)
        self.assertEqual(self.m.raise_user_copy("claude", self.dist), "")
        self.assertEqual(put, [])

    def test_refusals(self):
        with mock.patch.object(self.m.hubconf, "worktree_lookup", lambda: True):
            self.assertEqual(self.m.main([]), 1)
        self.assertEqual(self.m.main(["--nope"]), 2)

    def test_the_fence_checks_run_after_its_work_while_a_project_is_switched_on(self):
        """git-broker.md slice 6, 6c: a version installed tonight is checked now, not by the next hourly installs job."""
        import git_rebuild
        ran = []
        for on, want in ((False, []), (True, [["claude", "codex"]])):
            ran.clear()
            with mock.patch.object(self.m.hubconf, "worktree_lookup", lambda: None), \
                    mock.patch.object(self.m, "in_use", lambda: ["claude"]), \
                    mock.patch.object(self.m, "first_or_new", lambda rt, mod, first: (True, False, "")), \
                    mock.patch.object(self.m, "daily", lambda rt: ""), \
                    mock.patch.object(self.m, "raise_user_copy", lambda rt, mod: ""), \
                    mock.patch.object(self.m.runtime_store, "prune", lambda rt: []), \
                    mock.patch.object(self.m.runtime_ports, "git_platform_on", lambda: on), \
                    mock.patch.object(self.m.runtime_ports, "switch_runtimes", lambda: ["claude", "codex"]), \
                    mock.patch.object(git_rebuild, "checks_command", lambda rts: ran.append(rts) or 1):
                self.assertEqual(self.m.main([]), 1 if on else 0)
            self.assertEqual(ran, want)

    def test_the_branch_checks_run_on_the_copy_while_a_branch_call_is_declared(self):
        """delegated-branches.md D2: the checks that hold branch calls, run on the checked copy when its binary has no
        pass of them on the platform's code as it is now, recorded by its digest; nothing while no call is declared."""
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            self.m.first_or_new("claude", self.dist, first=True)
        ran, recorded = [], []
        gaps = {"g": ["b1"]}

        def run(rt, exe, only=None, named=None):
            ran.append((only, named))
            return {"runtime": rt, "version": "2.1.400", "checks": {"b1": {"kind": "safety", "state": "fail", "reason": "x"}}}
        for on, missing, want in ((False, ["b1"], []), (True, [], []), (True, ["b1"], [(["b1"], ["b1"])])):
            ran.clear()
            gaps["g"] = missing
            with self.subTest(on=on, missing=missing), \
                    mock.patch.object(self.m.conformance, "branch_checks", lambda rt: ["b1", "b2"]), \
                    mock.patch.object(self.m.conformance, "passed_by_digest", lambda rt, exe, names: (gaps["g"], None)), \
                    mock.patch.object(self.m.conformance, "run", run), \
                    mock.patch.object(self.m.conformance, "record_digest", lambda doc: recorded.append(doc)), \
                    mock.patch.object(self.m.runtime_ports, "branch_calls_on", lambda o=on: o):
                said = self.m.branch("claude")
            self.assertEqual(ran, want)
            if want:
                self.assertTrue(recorded and said)
                self.assertTrue([a for a in self.alerts if a[0] == "runtime-branch-claude" and a[1]], "a fail is alerted")

    def test_a_branch_call_tries_again_only_what_hasnt_failed_on_this_code(self):
        """--branch, what a call asks for when a merge voided the passes: the nightly job tries a failed one again."""
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            self.m.first_or_new("claude", self.dist, first=True)
        ran, check = [], mock.Mock(holds=self.m.runtime_ports.HOLDS_BRANCH)
        check.name = "b1"

        def run(rt, exe, only=None, named=None):
            ran.append(only)
            return {"runtime": rt, "version": "2.1.400", "checks": {"b1": {"kind": "safety", "state": "pass"}}}
        with mock.patch.object(self.m.conformance, "branch_checks", lambda rt: ["b1"]), \
                mock.patch.object(self.m.conformance, "checks", lambda rt: [check]), \
                mock.patch.object(self.m.conformance, "code_digest", lambda rt: "now"), \
                mock.patch.object(self.m.conformance, "binary_digest_cached", lambda exe: "sha"), \
                mock.patch.object(self.m.conformance, "digest_result", lambda *a: {"b1": {"state": "fail", "code": self.code}}), \
                mock.patch.object(self.m.conformance, "passed_by_digest", lambda rt, exe, names: (["b1"], None)), \
                mock.patch.object(self.m.conformance, "run", run), mock.patch.object(self.m.conformance, "record_digest", lambda doc: None), \
                mock.patch.object(self.m, "in_use", lambda: ["claude"]), mock.patch.object(self.m.hubconf, "worktree_lookup", lambda: None), \
                mock.patch.object(self.m.runtime_ports, "branch_calls_on", lambda: True):
            self.code = "now"
            self.assertEqual(self.m.main(["--branch", "--runtime", "claude"]), 0)
            self.assertEqual(ran, [])
            self.m.branch("claude")
            self.code = "before"
            self.assertEqual(self.m.main(["--branch", "--runtime", "claude"]), 0)
            self.assertEqual(ran, [["b1"], ["b1"]])
            self.assertEqual(self.m.main(["--branch"]), 2)
            recorded = []
            with mock.patch.object(self.m.conformance, "run", lambda *a, **k: {**run(*a), "code": "older"}), \
                    mock.patch.object(self.m.conformance, "record_digest", recorded.append):
                self.alerts.clear()
                self.assertTrue(self.m.branch("claude"))
            self.assertEqual(recorded, [], "which code they ran on can't be told")
            self.assertTrue([a for a in self.alerts if a[0] == "runtime-branch-claude" and a[1]])

    def test_the_branch_checks_say_and_alert_what_keeps_them_from_running(self):
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: self.doc()):
            self.m.first_or_new("claude", self.dist, first=True)

        def broken(*a, **k):
            raise ValueError("odd")
        for gaps, run in (((["b1"], "unreadable"), None), ((["b1"], None), broken)):
            self.alerts.clear()
            with mock.patch.object(self.m.conformance, "branch_checks", lambda rt: ["b1"]), \
                    mock.patch.object(self.m.conformance, "passed_by_digest", lambda rt, exe, names, g=gaps: g), \
                    mock.patch.object(self.m.conformance, "run", run or broken), \
                    mock.patch.object(self.m.runtime_ports, "branch_calls_on", lambda: True):
                said = self.m.branch("claude")
            self.assertTrue(said)
            self.assertTrue([a for a in self.alerts if a[0] == "runtime-branch-claude" and a[1]])

    def test_a_branch_check_fail_is_alerted_only_while_a_call_is_declared(self):
        doc = {"runtime": "codex", "version": "1", "checks": {
            "b": {"kind": "safety", "state": "fail", "reason": "x", "holds": "branch-calls"}}}
        for on in (False, True):
            with mock.patch.object(self.m.runtime_ports, "branch_calls_on", lambda o=on: o), \
                    mock.patch.object(self.m.runtime_ports, "holds_of", lambda rt, n, st: st):
                self.assertEqual(bool(self.m._problems(doc)[0]), on)

    def test_what_is_in_use(self):
        conf = {"runtime.default": "claude", "runtime.installed": ["claude", "acp"], "llm.points": {"x": {"runtime": "fake"}},
                "llm.providers": {"p": {"impl": "claude"}}}
        with mock.patch.object(self.m.hubconf, "get", lambda k, d=None: conf.get(k, d)):
            self.assertEqual(self.m.in_use(), ["claude"], "only runtimes with a distribution port")

    def test_a_runtime_only_installed_for_sessions_is_not_in_use(self):
        """runtime-codex.md, Step 1 r2, D11: a copy of the platform's only for a runtime that runs platform work."""
        dist = {"claude", "codex"}
        caps = lambda n: {"distribution"} if n in dist else set()   # noqa: E731
        for conf, want in (({"runtime.default": "claude", "runtime.installed": ["claude", "codex"]}, ["claude"]),
                           ({"runtime.default": "claude", "llm.points": {"first-look": {"runtime": "codex"}}},
                            ["claude", "codex"]),
                           ({"runtime.default": "claude", "llm.providers": {"c": {"impl": "codex"}}}, ["claude", "codex"]),
                           ({"runtime.default": "codex", "runtime.installed": ["claude", "codex"]}, ["codex"])):
            with mock.patch.object(self.m.hubconf, "get", lambda k, d=None: conf.get(k, d)), \
                    mock.patch.object(self.m.runtime_ports, "capabilities", caps):
                self.assertEqual(self.m.in_use(), want, conf)

    def test_the_held_back_alert_names_the_login_checks_not_a_sessions_only_fail(self):
        doc = self.doc()
        doc["checks"]["session-folder-git"] = {"port": "sessions", "kind": "safety", "state": "fail", "reason": "B1",
                                               "holds": "sessions"}
        doc["checks"]["completion-no-tools"] = {"port": "completion", "kind": "safety", "state": "not-checkable",
                                                "reason": "needs a login", "login": True}
        self.assertEqual(self.m._problems(doc), ([], []), "a sessions-only fail isn't the copy's problem")
        with mock.patch.object(self.m.conformance, "run", lambda r, exe, only=None: doc):
            self.m.first_or_new("claude", self.dist, first=False)
        key, lines = [(k, ls) for k, ls in self.alerts if k == "runtime-held-claude"][-1]
        self.assertTrue(lines and "completion-no-tools" in lines[0] and "B1" not in lines[0], lines)

    def test_a_copy_whose_login_checks_havent_run_isnt_promoted(self):
        doc = self.doc()
        doc["checks"]["completion-no-tools"] = {"port": "completion", "kind": "safety", "state": "not-checkable",
                                                "reason": "needs a login", "login": True}
        self.assertIn("completion-no-tools", self.m.promotable(doc, self.dist) or "")
        doc["checks"]["completion-no-tools"]["state"] = "pass"
        self.assertIsNone(self.m.promotable(doc, self.dist))


class Location(unittest.TestCase):
    def test_a_throwaway_state_keeps_its_own(self):
        self.assertEqual(hubconf.runtimes_dir(), hubconf.STATE / "runtimes") if hubconf.STATE != hubconf.MAIN / ".state" \
            else self.assertIn(hubconf.runtimes_dir().name, ("runtimes",))


if __name__ == "__main__":
    unittest.main()
