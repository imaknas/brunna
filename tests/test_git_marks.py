"""The marks on a switched-on project (bin/git_marks.py; docs/design/git-broker.md, "Slice 6", 6a)."""
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bin"))
import git_marks  # noqa: E402


_LANG = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})   # the assertions read English


def setUpModule():
    _LANG.start()


def tearDownModule():
    _LANG.stop()

class Marks(unittest.TestCase):
    def setUp(self):
        self.state = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.state, True)

    def at(self, when):
        return mock.patch.object(git_marks, "now", lambda: when)

    def test_one_cause_is_one_mark_and_keeps_its_first_time(self):
        with self.at("2026-12-08T10:00:00"):
            self.assertTrue(git_marks.add("p", "rollout", "f:1", "a turn wrote .git", state=self.state))
        with self.at("2026-12-08T10:15:00"):
            self.assertFalse(git_marks.add("p", "rollout", "f:1", "again", state=self.state))
            self.assertTrue(git_marks.add("p", "rollout", "f:2", "another turn", state=self.state))
            self.assertTrue(git_marks.add("p", "access", "f:1", "the same turn, another kind", state=self.state))
        got = [(m["kind"], m["key"], m["at"]) for m in git_marks.read("p", self.state)]
        self.assertEqual(got, [("rollout", "f:1", "2026-12-08T10:00:00"), ("rollout", "f:2", "2026-12-08T10:15:00"),
                               ("access", "f:1", "2026-12-08T10:15:00")])
        self.assertEqual(json.loads(git_marks.path("p", self.state).read_text())["v"], 2)
        self.assertEqual(oct(git_marks.path("p", self.state).stat().st_mode & 0o777), "0o600")

    def test_a_cause_that_faults_again_after_it_ended_waits_for_a_scan_after_that(self):
        with self.at("2026-12-08T10:00:00"):
            git_marks.add("p", "rollout", "f:1", "a turn wrote .git", open=True, state=self.state)
        git_marks.close("p", "f:1", ended="2026-12-08T10:05:00", state=self.state)
        with self.at("2026-12-08T10:20:00"):
            self.assertFalse(git_marks.add("p", "rollout", "f:1", "again", state=self.state))
        self.assertEqual(git_marks.read("p", self.state)[0]["ended"], "2026-12-08T10:20:00")
        self.assertEqual(git_marks.clear("p", {"at": "2026-12-08T10:10:00", "ids": []}, state=self.state), [],
                         "a scan between the two faults")
        self.assertEqual(len(git_marks.clear("p", {"at": "2026-12-08T10:25:00", "ids": []}, state=self.state)), 1)

    def test_marks_are_per_project_and_none_reads_empty(self):
        self.assertEqual(git_marks.read("p", self.state), [])
        self.assertIsNone(git_marks.reason("p", self.state))
        git_marks.add("p", "install", "sha", "a new Codex", state=self.state)
        self.assertEqual(git_marks.read("q", self.state), [])
        self.assertEqual([m["kind"] for m in git_marks.read("p", self.state)], ["install"])
        self.assertIn("install (a new Codex)", git_marks.reason("p", self.state))

    def test_an_unreadable_file_is_marked_and_never_cleared_or_overwritten(self):
        f = git_marks.path("p", self.state)
        f.parent.mkdir(parents=True)
        for junk in (b"not json", b'{"v": 1, "marks": []}', b'{"v": 2, "marks": [{"kind": "other"}]}'):
            f.write_bytes(junk)
            self.assertEqual([m["kind"] for m in git_marks.read("p", self.state)], ["unreadable"], junk)
            self.assertTrue(git_marks.reason("p", self.state))
            self.assertFalse(git_marks.add("p", "access", "k", "w", state=self.state))
            self.assertEqual(git_marks.clear("p", {"at": "2099-01-01T00:00:00", "ids": []}, answered={"k"},
                                             state=self.state), [])
            self.assertEqual(f.read_bytes(), junk)
        f.unlink()
        os.symlink(self.state / "elsewhere", f)
        self.assertEqual([m["kind"] for m in git_marks.read("p", self.state)], ["unreadable"], "a link isn't followed")

    def test_a_clean_scan_clears_what_was_marked_before_it_and_found_nothing_new(self):
        with self.at("2026-12-08T10:00:00+08:00"):
            git_marks.add("p", "rollout", "a", "w", known=["nested:ws:sub"], state=self.state)
            git_marks.add("p", "no-pass", "b", "w", state=self.state)
        with self.at("2026-12-08T10:05:00+08:00"):
            git_marks.add("p", "shape", "c", "w", state=self.state)
        self.assertEqual(git_marks.clear("p", None, state=self.state), [], "no scan: nothing clears")
        self.assertEqual(git_marks.clear("p", {"at": "2026-12-08T02:00:00Z", "ids": []}, state=self.state), [],
                         "a scan in the same second as the mark (UTC against +08:00) doesn't clear it")
        gone = git_marks.clear("p", {"at": "2026-12-08T10:03:00+08:00", "ids": ["nested:ws:sub"]}, state=self.state)
        self.assertEqual([m["key"] for m in gone], ["a"], "a standing finding it knew doesn't hold it; b's scan had one "
                                                         "it didn't know")
        gone = git_marks.clear("p", {"at": "2026-12-08T10:03:00+08:00", "ids": []}, state=self.state)
        self.assertEqual([m["key"] for m in gone], ["b"])
        self.assertEqual([m["key"] for m in git_marks.read("p", self.state)], ["c"])

    def test_an_open_mark_waits_for_its_cause_to_end_then_for_a_scan_after_that(self):
        with self.at("2026-12-08T10:00:00+00:00"):
            git_marks.add("p", "access", "session:1", "w", open=True, state=self.state)
        late = {"at": "2026-12-08T11:00:00+00:00", "ids": []}
        self.assertEqual(git_marks.clear("p", late, state=self.state), [], "its turn may still write")
        self.assertEqual(git_marks.close("p", "session:1", "2026-12-08T11:30:00+00:00", self.state), 1)
        self.assertEqual(git_marks.clear("p", late, state=self.state), [], "a scan before the turn ended")
        with self.at("2026-12-08T11:40:00+00:00"):
            self.assertFalse(git_marks.add("p", "access", "session:1", "again", open=True, state=self.state))
        self.assertTrue(git_marks.read("p", self.state)[0]["open"], "its next faulting turn opens it again")
        git_marks.close("p", "session:1", "2026-12-08T11:45:00+00:00", self.state)
        self.assertEqual(len(git_marks.clear("p", {"at": "2026-12-08T12:00:00+00:00", "ids": []}, state=self.state)), 1)

    def test_an_install_mark_also_needs_the_gaps_gone(self):
        with self.at("2026-12-08T10:00:00"):
            git_marks.add("p", "install", "sha1", "w", state=self.state)
        scan = {"at": "2026-12-08T11:00:00", "ids": []}
        self.assertEqual(git_marks.clear("p", scan, gaps=lambda: True, state=self.state), [])
        self.assertEqual(git_marks.clear("p", scan, state=self.state), [], "gaps that can't be asked don't clear it")
        self.assertEqual(len(git_marks.clear("p", scan, gaps=lambda: False, state=self.state)), 1)

    def test_a_finding_mark_clears_when_a_later_scan_no_longer_has_it(self):
        with self.at("2026-12-08T10:00:00"):
            git_marks.add("p", "finding", "key:ws/.git/config:core.fsmonitor", "w", state=self.state)
        self.assertEqual(git_marks.clear("p", {"at": "2026-12-08T11:00:00", "ids": [
            "key:ws/.git/config:core.fsmonitor"]}, state=self.state), [])
        self.assertEqual(len(git_marks.clear("p", {"at": "2026-12-08T11:15:00", "ids": ["other"]}, state=self.state)), 1)

    def test_a_listing_mark_clears_when_its_source_answers_and_never_by_a_scan(self):
        with self.at("2026-12-08T10:00:00"):
            git_marks.add("p", "listing", "home:/h", "can't be listed", state=self.state)
            git_marks.add("p", "listing", "installs", "can't be listed", state=self.state)
        self.assertEqual(git_marks.clear("p", {"at": "2026-12-08T11:00:00", "ids": []}, state=self.state), [])
        gone = git_marks.clear("p", None, answered={"installs"}, state=self.state)
        self.assertEqual([m["key"] for m in gone], ["installs"])
        self.assertEqual([m["key"] for m in git_marks.read("p", self.state)], ["home:/h"])

    def test_off_drops_only_what_the_stopped_jobs_could_clear(self):
        for kind, key in (("install", "sha"), ("listing", "installs"), ("no-pass", "process:sha"),
                          ("no-pass", "session:1"), ("rollout", "session:2"), ("finding", "f")):
            git_marks.add("p", kind, key, "w", state=self.state)
        gone = git_marks.drop("p", git_marks.off_drops, self.state)
        self.assertEqual(sorted(m["key"] for m in gone), ["installs", "process:sha", "sha"])
        self.assertEqual(sorted(m["key"] for m in git_marks.read("p", self.state)), ["f", "session:1", "session:2"])

    def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            git_marks.add("p", "whatever", "k", "w", state=self.state)


class Readers(unittest.TestCase):
    """What a mark holds: the sessions' confinement, land, the owner's push, the restore; and what clears it."""

    def setUp(self):
        self.state = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.state, True)
        p = mock.patch.object(git_marks, "_state", lambda s: pathlib.Path(s) if s is not None else self.state)
        p.start()
        self.addCleanup(p.stop)
        import git_broker
        self.gb = git_broker

    def mark(self, kind="rollout", key="f:1", at="2026-12-08T10:00:00"):
        with mock.patch.object(git_marks, "now", lambda: at):
            git_marks.add("p", kind, key, "a turn reached .git", state=self.state)

    def test_a_rebuilt_projects_sessions_are_unconfined_while_marked(self):
        import runtime_codex as rx
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(rx, "_switch", lambda p: self.gb.REBUILT):
            self.assertIsNone(rx.unconfined("p"))
            self.mark()
            why = rx.unconfined("p")
        self.assertIn("p is marked", why)
        self.assertIn("a turn reached .git", why)

    def test_land_refuses_while_marked_before_it_reads_the_repo(self):
        b = self.gb.Broker(state=self.state, shared=self.state, projects=lambda: {})
        self.mark()
        with mock.patch.object(b, "context", side_effect=AssertionError("read the repo")):
            with self.assertRaises(self.gb.Answer) as e:
                b.land(None, "p", {}, {}, "/", "a" * 40)
        self.assertIn("land refused", str(e.exception))

    def test_the_owners_push_and_the_restore_only_say_it(self):
        import git_rebuild
        import git_rebuild_write
        import git_remote
        self.mark()
        err = []
        with mock.patch.object(git_remote, "registered", lambda p: {}), \
                mock.patch.object(git_remote, "can_write_platform", side_effect=RuntimeError("went on")), \
                mock.patch("builtins.print", lambda *a, **k: err.append(" ".join(map(str, a)))):
            with self.assertRaises(RuntimeError):
                git_remote.owner_push("p", [])
        self.assertTrue(any("p is marked" in e for e in err), err)
        err.clear()
        with mock.patch.object(git_rebuild.hubconf, "worktree_lookup", lambda: None), \
                mock.patch.object(git_rebuild_write, "restore_command", lambda p, at: 0), \
                mock.patch("builtins.print", lambda *a, **k: err.append(" ".join(map(str, a)))):
            self.assertEqual(git_rebuild.main(["restore", "p", "--at", "2026-12-08T09:00:00"]), 0)
        self.assertTrue(any("p is marked" in e for e in err), err)

    def fence(self, rep, states, bounds, records=None):
        import git_fence
        import switch_state
        told = []
        rec = (lambda p, *a, **k: records.get(p)) if records is not None else \
            (lambda p, *a, **k: {"state": "rebuilt"} if p in states else None)
        with mock.patch.object(self.gb, "alert_marks", lambda p, s=None: told.append(p) or True), \
                mock.patch.object(switch_state, "read", rec), \
                mock.patch.object(self.gb, "switch_state", lambda p, *a, **k: states.get(p, self.gb.OFF)), \
                mock.patch.object(self.gb, "bound", lambda p, *a, **k: bounds.get(p)), \
                mock.patch.object(self.gb, "last_scan", lambda p: None), \
                mock.patch.object(self.gb, "fence_check_gaps", side_effect=AssertionError("no install mark")), \
                mock.patch("sys.stdout"):
            git_fence.clear_marks(rep)
        return told

    def test_the_fence_scan_clears_what_it_found_clean_and_keeps_the_rest(self):
        self.mark()
        with mock.patch.object(git_marks, "now", lambda: "2026-12-08T10:00:00"):
            git_marks.add("q", "access", "t", "w", state=self.state)
        rep = {"at": "2026-12-08T10:15:00", "projects": {"p": {"findings": []}, "q": {"findings": [{"id": "x:y:z"}]},
                                                         "r": {"findings": []}}}
        told = self.fence(rep, {}, {})
        self.assertEqual(git_marks.read("p"), [])
        self.assertEqual([m["key"] for m in git_marks.read("q")], ["t"], "a finding it didn't know holds it")
        self.assertEqual(sorted(told), ["p", "q"], "a project with no marks file isn't touched")

    def test_a_finding_beyond_the_rebuilds_baseline_marks_and_an_off_project_drops_its_job_marks(self):
        import git_fence
        on, since = {"p": self.gb.REBUILT}, {"p": "2026-12-08T09:00:00+00:00"}
        # every mark is stamped before the scans below, whatever the clock says
        clock = mock.patch.object(git_marks, "now", lambda: "2026-12-08T08:00:00+00:00")
        clock.start()
        self.addCleanup(clock.stop)

        def f(i, sha=None):
            return {"id": i, "kind": "key", "where": "workspace", "key": i, **({"sha": sha} if sha else {})}
        # no baseline taken: every finding marks
        self.fence({"at": "2026-12-08T09:10:00+00:00", "projects": {"p": {"findings": [f("a", "1")]}}}, on, since)
        self.assertEqual([m["key"] for m in git_marks.read("p")], ["a#1"])
        git_marks.drop("p", lambda m: True, self.state)
        with mock.patch.object(git_fence.hubconf, "write_atomic", lambda f_, t: pathlib.Path(f_).write_text(t)):
            git_fence.write_baseline("p", since["p"], {"findings": [f("a", "1")]})
        self.fence({"at": "2026-12-08T09:15:00+00:00", "projects": {"p": {"findings": [f("a", "1")]}}}, on, since)
        self.assertEqual(git_marks.read("p"), [], "what the rebuild's scan found marks nothing")
        # the same id with another value: a new finding (B1)
        self.fence({"at": "2026-12-08T09:30:00+00:00", "projects": {"p": {"findings": [f("a", "2")]}}}, on, since)
        self.assertEqual([(m["kind"], m["key"]) for m in git_marks.read("p")], [("finding", "a#2")])
        # a partial scan clears nothing (B2), a complete one without it does
        partial = {"at": "2026-12-08T09:45:00+00:00", "projects": {"p": {"findings": [
            {"id": "incomplete:workspace:", "kind": "incomplete", "where": "workspace", "why": "time limit"}]}}}
        self.fence(partial, on, since)
        self.assertIn("a#2", [m["key"] for m in git_marks.read("p")])
        git_marks.drop("p", lambda m: m["kind"] == "finding" and m["key"].startswith("incomplete"), self.state)
        self.fence({"at": "2026-12-08T10:00:00+00:00", "projects": {"p": {"findings": [f("a", "1")]}}}, on, since)
        self.assertEqual(git_marks.read("p"), [], "gone from a later complete scan: cleared")
        # no bound to read: marked as can't tell, cleared once it reads
        self.fence({"at": "2026-12-08T10:15:00+00:00", "projects": {"p": {"findings": [f("a", "1")]}}}, on, {})
        self.assertIn("switch-record", [m["key"] for m in git_marks.read("p")])
        self.fence({"at": "2026-12-08T10:30:00+00:00", "projects": {"p": {"findings": [f("a", "1")]}}}, on, since)
        self.assertEqual([m["key"] for m in git_marks.read("p") if m["kind"] == "listing"], [])
        # switched off: the job marks go, the rest stay for a clean scan
        for kind, key in (("install", "sha"), ("rollout", "session:1")):
            git_marks.add("p", kind, key, "w", state=self.state)
        self.fence({"at": "2026-12-01T08:00:00+00:00", "projects": {"p": {"findings": []}}}, {}, {})
        self.assertIn("session:1", [m["key"] for m in git_marks.read("p")])
        self.assertNotIn("sha", [m["key"] for m in git_marks.read("p")])
        # off and no longer sandboxed: everything goes
        with mock.patch.object(git_fence.hubconf, "STATE", self.state):
            self.fence({"at": "2026-12-01T08:00:00+00:00", "projects": {}}, {}, {})
        self.assertEqual(git_marks.read("p"), [])

    def test_a_finding_mark_the_rebuilds_baseline_holds_is_dropped(self):
        import git_fence
        on, since = {"p": self.gb.REBUILT}, {"p": "2026-12-08T09:00:00+00:00"}
        found = {"id": "a", "kind": "key", "where": "workspace", "key": "a", "sha": "2"}
        self.fence({"at": "2026-12-08T09:10:00+00:00", "projects": {"p": {"findings": [found]}}}, on, since)
        self.assertEqual([m["key"] for m in git_marks.read("p")], ["a#2"])
        with mock.patch.object(git_fence.hubconf, "write_atomic", lambda f_, t: pathlib.Path(f_).write_text(t)):
            git_fence.write_baseline("p", since["p"], {"findings": [found]})   # the owner rebuilt after looking
        self.fence({"at": "2026-12-08T09:20:00+00:00", "projects": {"p": {"findings": [found]}}}, on, since)
        self.assertEqual(git_marks.read("p"), [])

    def test_a_switched_on_project_never_rebuilt_is_left_alone(self):
        found = {"id": "a", "kind": "key", "where": "workspace", "key": "a", "sha": "1"}
        self.mark()
        self.fence({"at": "2026-12-08T10:15:00+00:00", "projects": {"p": {"findings": [found]}}},
                   {"p": self.gb.NOT_REBUILT}, {}, records={})
        self.assertEqual([(m["kind"], m["key"]) for m in git_marks.read("p")], [("rollout", "f:1")],
                         "no finding mark, no can't-tell mark, and nothing cleared")

    def test_marks_command_shows_each_and_says_one_stands(self):
        import git_rebuild
        self.mark()
        out = []
        with mock.patch.object(git_rebuild.hubconf, "projects", lambda: {"p": {}, "q": {}}), \
                mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            self.assertEqual(git_rebuild.main(["marks"]), 1)
            self.assertEqual(git_rebuild.main(["marks", "q"]), 0)
        self.assertTrue(any("rollout" in o and "f:1" in o for o in out), out)


if __name__ == "__main__":
    unittest.main()
