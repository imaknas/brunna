"""brunna migrate-names' units and stop, in process (bin/migrate_names.py): the commands the service manager is given,
through a stand-in that records them (never launchctl or systemctl themselves), and a stop that can't finish putting
the units back.

    bin/py -m unittest tests.test_migrate_names_units
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import migrate_names as mn  # noqa: E402
import migrate_paths as mp  # noqa: E402
import names  # noqa: E402

UID = os.getuid()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        p = mock.patch.dict(os.environ, {**names.env_strip(os.environ), "HOME": str(self.tmp)}, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.units_dir = self.tmp / "units"
        self.units_dir.mkdir()
        self.state = self.tmp / "state"
        self.state.mkdir()
        # what render-services recorded as its own (a project's units carry no platform prefix)
        (self.state / "service-units.json").write_text('{"local.alpha.web": {}, "local.alpha.tick": {}}')
        self.calls = []
        patches = [mock.patch.object(mn.inv, "unit_folder", return_value=self.units_dir),
                   mock.patch.object(hubconf, "home_is_the_accounts", return_value=True),
                   mock.patch.object(hubconf, "STATE", self.state),
                   mock.patch.object(mn.Units, "_run", side_effect=self.run_)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.watchdog = names.unit_label(names.CORE_UNITS[1])
        self.scheduler = names.unit_label(names.CORE_UNITS[0])

    def run_(self, *argv):
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    def units(self, kind: str) -> mn.Units:
        u = mn.Units()
        u.kind = kind
        self.assertFalse(u.sim)
        return u


class Launchd(Base):
    def setUp(self):
        super().setUp()
        for label in (self.scheduler, self.watchdog, "local.alpha.web"):
            (self.units_dir / f"{label}.plist").write_text("x")

    def test_stop_disables_before_it_boots_out(self):
        self.units("launchd").stop("local.alpha.web")
        self.assertEqual(self.calls, [["launchctl", "disable", f"gui/{UID}/local.alpha.web"],
                                      ["launchctl", "bootout", f"gui/{UID}/local.alpha.web"]])

    def test_start_enables_then_bootstraps_the_file(self):
        self.units("launchd").start("local.alpha.web")
        self.assertEqual(self.calls, [["launchctl", "enable", f"gui/{UID}/local.alpha.web"],
                                      ["launchctl", "bootstrap", f"gui/{UID}",
                                       str(self.units_dir / "local.alpha.web.plist")]])

    def test_the_units_processes_are_read_from_the_service_manager(self):
        def run(*argv):
            self.calls.append(list(argv))
            out = "\tstate = running\n\tpid = 4242\n" if argv[-1].endswith("/local.alpha.web") else "\tstate = waiting\n"
            return subprocess.CompletedProcess(list(argv), 0, out, "")
        with mock.patch.object(mn.Units, "_run", side_effect=run):
            self.assertEqual(self.units("launchd").pids(), {4242})

    def test_before_the_stop_the_units_processes_dont_refuse_but_others_do(self):
        """The fresh preflight runs while the platform's units still run (step 2 stops them and waits): a unit's
        process and what runs under it are left out; a process of anything else working in a watched folder isn't."""
        ws = str(self.tmp / "ws")
        plan = {"checkout": {"old": str(self.tmp / "co")}, "projects": [{"workspace": ws}], "venv": {}}
        tree = {100: (1, "python3 svc.py"), 101: (100, "python3 child.py"), 200: (1, "python3 mine.py")}
        with mock.patch.object(hubconf, "process_cwds", return_value=[(100, "python3", ws), (101, "python3", ws),
                                                                       (200, "python3", ws)]), \
                mock.patch.object(mn, "_ps", return_value=tree), mock.patch.object(mn, "_ancestors", return_value=[1]), \
                mock.patch.object(mn, "_open_files", return_value=[]), \
                mock.patch.object(hubconf, "p", return_value=None):
            got = mn.still_running(plan, spare={100})
            self.assertEqual(len(got), 1, got)
            self.assertIn("200", got[0])
            self.assertEqual(len(mn.still_running(plan)), 3, "after the stop, every one counts")
            with mock.patch.object(mn.Units, "pids", return_value={100}), \
                    mock.patch.object(mn.owner_terminal, "refusal", return_value=None), \
                    mock.patch.object(mn, "sessions_open", return_value=[]):
                why = mn.preflight(plan, [], fresh=False)
                self.assertEqual(len([w for w in why if "pid" in w]), 3, "not fresh: nothing spared")
                with mock.patch.object(mn, "_git", return_value=subprocess.CompletedProcess([], 0, "main\n", "")), \
                        mock.patch.object(mn.inv, "moving", return_value=[]), \
                        mock.patch.object(mn, "checkout_entry_errors", return_value=[]), \
                        mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                        mock.patch.object(mn.inv, "tool_files", return_value=[]), \
                        mock.patch("runtime_ports.settings_files", return_value=[]):
                    why = mn.preflight({**plan, "settings": {}}, [], fresh=True)
        self.assertEqual([w for w in why if "pid" in w and "200" not in w], [], why)
        self.assertTrue(any("200" in w for w in why), why)

    def test_the_scheduler_lock_is_taken_before_a_unit_is_stopped(self):
        """A tick that runs ends its job first: the lock, then the stops (never a tick killed mid-job)."""
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "take_lock", side_effect=lambda j: self.calls.append(["lock"]) or 0), \
                mock.patch.object(mn, "still_running", return_value=[]):
            mn.do_stop({"plan": {}, "done": []})
        self.assertEqual(self.calls[0], ["lock"], self.calls)
        self.assertTrue(any(c[1:2] == ["bootout"] for c in self.calls[1:]))

    def test_a_unit_that_didnt_start_fails_verify(self):
        """The failed start is in the journal, and verify asks launchd, never only the unit folder."""
        def run_(*argv):
            self.calls.append(list(argv))
            bad = argv[-1].endswith("local.alpha.web.plist") or argv[-1].endswith("/local.alpha.web")
            if argv[1] == "bootstrap" and bad:
                return subprocess.CompletedProcess(list(argv), 5, "", "Bootstrap failed: 5: Input/output error")
            if argv[1] == "print":
                return subprocess.CompletedProcess(list(argv), 113 if bad else 0, "", "")
            return subprocess.CompletedProcess(list(argv), 0, "", "")
        j = {"plan": {"venv": {}}, "units": [self.scheduler, "local.alpha.web"], "done": ["start"]}
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(mn.Units, "_run", side_effect=run_), mock.patch.object(mn, "say") as say, \
                mock.patch.object(mn, "release"), mock.patch.object(mn, "TICK_WAIT_S", 0), \
                mock.patch.object(mn, "save"), mock.patch.object(mn.inv, "scan", return_value=[]), \
                mock.patch.object(mn.inv, "blocking", return_value=[]):
            mn.do_start(j)
            self.assertEqual([f.split(":")[0] for f in j["start_failed"]], ["local.alpha.web"])
            self.assertEqual(mn.verify(j), mn.FAILED)
        said = " ".join(str(c) for c in say.call_args_list)
        self.assertIn("local.alpha.web", said)
        self.assertIn("Input/output error", said)

    def test_the_stop_leaves_the_watchdog_and_the_start_reloads_it_last(self):
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "take_lock", return_value=0), \
                mock.patch.object(mn, "still_running", return_value=[]):
            j = {"plan": {}, "done": []}
            mn.do_stop(j)
            stopped = {c[2].rsplit("/", 1)[1] for c in self.calls if c[1] == "bootout"}
            self.assertEqual(stopped, {self.scheduler, "local.alpha.web"})
            self.assertTrue(mp.mark_path().is_file(), "the maintenance mark")
            self.calls.clear()
            with mock.patch.object(mn, "release"), mock.patch.object(mn, "TICK_WAIT_S", 0):
                mn.do_start(j)
        boots = [c[3].rsplit("/", 1)[1][:-len(".plist")] for c in self.calls if c[1] == "bootstrap"]
        self.assertEqual(boots[-1], self.watchdog, "the watchdog is reloaded last")
        self.assertIn(["launchctl", "bootout", f"gui/{UID}/{self.watchdog}"], self.calls)


class OwnersUnits(Base):
    """A unit the owner had stopped stays stopped; the watchdog's start and every unit of the platform's are checked."""
    def setUp(self):
        super().setUp()
        for label in (self.scheduler, self.watchdog, "local.alpha.web"):
            (self.units_dir / f"{label}.plist").write_text("x")
        self.down = {"local.alpha.web"}   # not loaded: launchctl print fails for it
        self.bad_boot = set()

    def run_(self, *argv):
        self.calls.append(list(argv))
        label = argv[-1].rsplit("/", 1)[-1].removesuffix(".plist")
        if argv[1] == "print":
            return subprocess.CompletedProcess(list(argv), 113 if label in self.down else 0, "", "")
        if argv[1] == "bootstrap":
            if label in self.bad_boot:
                return subprocess.CompletedProcess(list(argv), 5, "", "Bootstrap failed: 5: Input/output error")
            self.down.discard(label)
        if argv[1] == "bootout":
            self.down.add(label)
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    def run(self, result=None):
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "take_lock", return_value=0), mock.patch.object(mn, "release"), \
                mock.patch.object(mn, "TICK_WAIT_S", 0), mock.patch.object(mn, "save"), \
                mock.patch.object(mn, "still_running", return_value=[]), \
                mock.patch.object(mn.inv, "scan", return_value=[]), mock.patch.object(mn.inv, "blocking", return_value=[]):
            return super().run(result)

    def booted(self):
        return [c[3].rsplit("/", 1)[1][:-len(".plist")] for c in self.calls if c[1] == "bootstrap"]

    def test_a_unit_the_owner_had_stopped_is_neither_stopped_nor_started(self):
        j = {"plan": {"venv": {}}, "done": []}
        mn.do_stop(j)
        self.assertEqual(j["units_off"], ["local.alpha.web"])
        self.assertNotIn("local.alpha.web", j["units"])
        self.assertFalse(any(c[1] == "bootout" and c[2].endswith("/local.alpha.web") for c in self.calls))
        self.calls.clear()
        mn.do_stop(j)   # a resumed stop: the unit stopped by the first is not taken for the owner's
        self.assertEqual(j["units_off"], ["local.alpha.web"])
        self.assertIn(self.scheduler, j["units"])
        self.calls.clear()
        mn.do_start(j)
        self.assertNotIn("local.alpha.web", self.booted())
        self.assertIn(self.scheduler, self.booted())
        j["done"] = ["start"]
        self.assertEqual(mn.verify(j), mn.OK)
        self.calls.clear()
        mn.undo_stop(j)
        self.assertNotIn("local.alpha.web", self.booted())

    def test_a_watchdog_that_doesnt_start_fails_verify(self):
        self.down.clear()
        self.bad_boot = {self.watchdog}
        j = {"plan": {"venv": {}}, "done": []}
        mn.do_stop(j)
        mn.do_start(j)
        self.assertEqual([f.split(":")[0] for f in j["start_failed"]], [self.watchdog])
        j["done"] = ["start"]
        self.assertEqual(mn.verify(j), mn.FAILED)

    def test_a_unit_of_the_platforms_the_stop_never_saw_is_checked_too(self):
        """verify asks about every unit of the platform's there now, not only the ones the stop recorded."""
        self.down.clear()
        j = {"plan": {"venv": {}}, "done": []}
        mn.do_stop(j)
        mn.do_start(j)
        j["done"] = ["start"]
        self.assertEqual(mn.verify(j), mn.OK)
        (self.units_dir / "local.alpha.tick.plist").write_text("x")   # rendered after the stop, never loaded
        self.down.add("local.alpha.tick")
        self.assertEqual(mn.verify(j), mn.FAILED)


class UnitsAfterRender(OwnersUnits):
    def test_a_label_first_written_by_the_render_is_started_on_a_later_stop(self):
        """A --resume (or --rollback) stops again after the write-only render: a label it wrote, never loaded yet,
        is the platform's own, not one the owner had stopped."""
        self.down.clear()
        old = names.unit_label(names.CORE_UNITS[0], names.old("unit"))
        if old == self.scheduler:
            self.skipTest("one spelling")
        (self.units_dir / f"{self.scheduler}.plist").rename(self.units_dir / f"{old}.plist")
        j = {"plan": {"venv": {}}, "done": []}
        mn.do_stop(j)
        self.assertEqual(j["units_off"], [])
        j["done"] = ["stop", "repos", "render"]
        # the render: the old spelling's unit removed, the new one written, not loaded
        (self.units_dir / f"{old}.plist").unlink()
        (self.units_dir / f"{self.scheduler}.plist").write_text("x")
        self.down.add(self.scheduler)
        self.calls.clear()
        mn.do_stop(j)
        self.assertNotIn(self.scheduler, j["units_off"])
        self.assertIn(self.scheduler, j["units"])
        mn.do_start(j)
        self.assertIn(self.scheduler, self.booted())
        j["done"].append("start")
        self.assertEqual(mn.verify(j), mn.OK)


class Simulated(Base):
    def test_the_simulated_manager_loads_only_what_was_there_when_it_first_looked(self):
        (self.units_dir / "local.alpha.web.plist").write_text("x")
        with mock.patch.object(hubconf, "home_is_the_accounts", return_value=False), \
                mock.patch.object(sys, "platform", "darwin"):
            u = mn.Units()
            self.assertTrue(u.sim)
            self.assertTrue(u.loaded("local.alpha.web"))
            (self.units_dir / "local.alpha.tick.plist").write_text("x")   # written later (the render)
            self.assertFalse(mn.Units().loaded("local.alpha.tick"))
            u.start("local.alpha.tick")
            self.assertTrue(u.loaded("local.alpha.tick"))
            u.stop("local.alpha.web")
            self.assertFalse(u.loaded("local.alpha.web"))


class JournalledFirst(Base):
    """Each act is saved in the journal before it is done: an interruption in it leaves what a rollback must undo."""
    def setUp(self):
        super().setUp()
        self.o, self.n = str(self.tmp / "co-old"), str(self.tmp / "co-new")
        os.makedirs(self.o)
        for p in (mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True),
                  mock.patch.object(mn, "_worktrees", return_value=[])):
            p.start()
            self.addCleanup(p.stop)

    def j(self):
        return {"plan": {"checkout": {"old": self.o, "new": self.n}, "projects": []}, "answers": {"checkout": True},
                "owners": {}, "done": []}

    def saved(self):
        return mp.read_journal()

    def test_the_per_folder_entries(self):
        def moved(o, n, user_files=False, apply=True, errors=None):
            if apply:
                raise KeyboardInterrupt
            return [{"runtime": "claude", "file": "f", "from": o, "to": n}]
        with mock.patch.object(mn.runtime_ports, "folder_moved", side_effect=moved), \
                mock.patch.object(mn.runtime_ports, "settings_files", return_value=[]), \
                self.assertRaises(KeyboardInterrupt):
            mn.owners_class(self.j(), [(self.o, self.n)], False)
        self.assertTrue(self.saved()["owners"]["folder_entries"])
        # and the files holding them, in the same save: a --resume finds none pending, and would rewrite the
        # checkout's path in the rest of such a file
        self.assertEqual(self.saved()["owners"]["entry_files"], ["f"])

    def test_the_user_settings(self):
        f = self.tmp / "settings.json"
        f.write_text(f'{{"hook": "{self.o}/bin/x"}}')
        with mock.patch.object(mn.runtime_ports, "folder_moved", return_value=[]), \
                mock.patch.object(mn.runtime_ports, "settings_files", return_value=[str(f)]), \
                mock.patch.object(mn, "_hub", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            mn.owners_class(self.j(), [(self.o, self.n)], False)
        self.assertTrue(self.saved()["owners"]["user_settings"])

    def test_the_mcp_registration(self):
        with mock.patch.object(mn.runtime_ports, "folder_moved", return_value=[]), \
                mock.patch.object(mn.runtime_ports, "settings_files", return_value=[]), \
                mock.patch.object(mn, "mcp_moves", return_value=["claude"]), \
                mock.patch.object(mn, "mcp_register_again", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            mn.owners_class(self.j(), [(self.o, self.n)], False)
        self.assertTrue(self.saved()["owners"]["mcp"])

    def test_the_agents_records_of_the_checkout(self):
        with mock.patch.object(mn.runtime_ports, "folder_moved", side_effect=KeyboardInterrupt), \
                mock.patch.object(mn, "settings_follow"), self.assertRaises(KeyboardInterrupt):
            mn.do_checkout(self.j())
        self.assertEqual(self.saved()["records_moved"], [[self.o, self.n]])

    def test_a_finish_that_has_begun_cant_be_rolled_back(self):
        j = {**self.j(), "status": "verified", "done": ["stop", "start"], "plan": {
            **self.j()["plan"], "venv": {}, "instance": {}, "bus": {}, "evals": {}, "origin": {}}}
        mp.write_atomic(mp.journal_path(), json.dumps(j))
        with mock.patch.object(mn, "verify", side_effect=[mn.OK, mn.FAILED]), mock.patch.object(mn, "_ps", return_value={}), \
                mock.patch.object(mn, "_ancestors", return_value=set()), mock.patch.object(mn, "_hub") as hub:
            hub.return_value = subprocess.CompletedProcess([], 0, "", "")
            self.assertEqual(mn.cmd_finish(), mn.FAILED)
        self.assertTrue(self.saved()["finishing"])
        with self.assertRaises(mn.Refuse):
            mn.cmd_rollback()
        with mock.patch.object(mn, "verify", return_value=mn.OK) as v, mock.patch.object(mn, "_ps", return_value={}), \
                mock.patch.object(mn, "_ancestors", return_value=set()), mock.patch.object(mn, "_hub") as hub:
            hub.return_value = subprocess.CompletedProcess([], 0, "", "")
            self.assertEqual(mn.cmd_finish(), mn.OK, "--finish again goes on")
        self.assertEqual(v.call_count, 1, "only the verify after the removals")


class EntryErrors(Base):
    """A coding agent's settings file that can't be read: the dry run refuses up front, verify names it."""
    def test_an_unreadable_claude_json_is_named(self):
        (self.tmp / ".claude.json").write_text("{not json")
        plan = {"checkout": {"old": str(self.tmp / "old"), "new": str(self.tmp / "new")}}
        errs = mn.checkout_entry_errors(plan)
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("claude", errs[0])
        with mock.patch.object(mn, "say"):
            got = mn.entry_errors([{"runtime": "codex", "error": "Invalid value (at line 3, column 5)"}])
        self.assertIn("codex", got[0])

    def test_verify_fails_on_it(self):
        (self.tmp / ".claude.json").write_text("{not json")
        j = {"plan": {"venv": {}, "checkout": {"old": str(self.tmp / "old"), "new": str(self.tmp / "new")}},
             "answers": {"checkout": True}, "done": ["start"]}
        with mock.patch.object(mn.inv, "scan", return_value=[]), mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn, "Units") as U, mock.patch.object(mn, "say"), mock.patch.object(mn, "save"):
            U.return_value.platform.return_value = []
            self.assertEqual(mn.verify(j), mn.FAILED)
        with mock.patch.object(mn.inv, "scan", return_value=[]), mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn, "Units") as U, mock.patch.object(mn, "say"), mock.patch.object(mn, "save"), \
                mock.patch.object(mn.inv, "write_stamp"):
            U.return_value.platform.return_value = []
            (self.tmp / ".claude.json").write_text("{}")
            self.assertEqual(mn.verify(j), mn.OK)

    def test_folder_moved_without_a_list_still_raises(self):
        import runtime_ports
        (self.tmp / ".claude.json").write_text("{not json")
        with self.assertRaises(ValueError):
            runtime_ports.folder_moved(str(self.tmp / "old"), str(self.tmp / "new"), user_files=True, apply=False)


class Undo(Base):
    """The rollback turns the moved paths back in the files as they are now: what changed since the migration stays."""
    def setUp(self):
        super().setUp()
        self.old, self.new = self.tmp / "old-inst", self.tmp / "new-inst"
        self.cfg = self.new / "config"
        self.cfg.mkdir(parents=True)
        self.j = {"plan": {"settings": {"old": str(self.old / "config" / names.old("config_file")),
                                        "new": str(self.old / "config" / names.new("config_file"))}},
                  "rollback_pairs": [[str(self.old), str(self.new)]], "rewrites": {}}
        for p in (mock.patch.object(hubconf, "config_dir", return_value=self.cfg),
                  mock.patch.object(mn, "_commit_config"), mock.patch.object(mn, "say")):
            p.start()
            self.addCleanup(p.stop)

    def test_a_folder_made_again_at_the_old_path_refuses_the_move_back(self):
        """The evals (or the bus) moved; something made at the old path since is never taken for it, and the settings
        aren't pointed at it."""
        old, new = self.tmp / "evals", self.tmp / "evals2"
        old.mkdir()
        new.mkdir()
        (new / "kept").write_text("x")
        settings = self.cfg / names.old("config_file")
        settings.write_text(json.dumps({"evals_dir": str(new)}))
        j = {**self.j, "plan": {**self.j["plan"], "checkout": {"old": "/h/co"},
                                "evals": {"old": str(old), "new": str(new)}}, "done": ["settings"]}
        j["plan"]["settings"] = {"old": str(settings), "new": None}
        with self.assertRaises(mn.Refuse) as cm:
            mn.undo_folder(j, "evals")
        self.assertIn(str(old), str(cm.exception))
        self.assertTrue((new / "kept").exists())
        self.assertEqual(json.loads(settings.read_text()), {"evals_dir": str(new)})

    def test_a_link_left_at_the_old_path_gives_way_to_the_folder(self):
        old, new = self.tmp / "evals", self.tmp / "evals2"
        new.mkdir()
        old.symlink_to(new)
        j = {**self.j, "plan": {**self.j["plan"], "evals": {"old": str(old), "new": str(new)}}, "done": ["settings"]}
        j["plan"]["settings"] = {"old": str(self.cfg / names.old("config_file")), "new": None}
        mn.undo_folder(j, "evals")
        self.assertTrue(old.is_dir() and not old.is_symlink())
        self.assertFalse(new.exists())

    def test_the_settings_keep_an_edit_made_after_the_migration(self):
        (self.cfg / names.new("config_file")).write_text(json.dumps(
            {"bus_dir": f"{self.new}/bus", "llm": {"points": {"librarian": "strong"}}}))   # schedulectl, after
        self.j["rewrites"]["settings"] = json.dumps({"bus_dir": f"{self.old}/bus"})       # what a restore would put
        mn.undo_settings(self.j)
        self.assertFalse((self.cfg / names.new("config_file")).exists())
        doc = json.loads((self.cfg / names.old("config_file")).read_text())
        self.assertEqual(doc, {"bus_dir": f"{self.old}/bus", "llm": {"points": {"librarian": "strong"}}})

    def test_the_settings_step_after_a_stop_keeps_an_edit_made_meanwhile(self):
        """The forward run stopped after the bus step (which rewrote the old file): the owner then changed a model, and
        the --resume's settings step makes the new file from the old one as it is, the edit with it."""
        old = self.cfg / names.old("config_file")
        j = {**self.j, "done": ["stop", "repos", "bus"], "rewrites": {}}
        old.write_text(json.dumps({"bus_dir": f"{self.old}/bus"}))
        with mock.patch.object(mn, "save"):
            mn._rewrite_settings(j, [(f"{self.old}/bus", f"{self.new}/bus")])
        old.write_text(json.dumps({"bus_dir": f"{self.new}/bus", "llm": {"points": {"librarian": "strong"}}}))
        with mock.patch.object(mn, "save"), mock.patch.object(mn.mp, "pairs", return_value=[]):
            mn.do_settings(j)
        doc = json.loads((self.cfg / names.new("config_file")).read_text())
        self.assertEqual(doc["llm"], {"points": {"librarian": "strong"}})
        self.assertFalse(old.exists())

    def owner_file(self, written: str) -> pathlib.Path:
        f = self.new / "workspace" / "CLAUDE.local.md"
        f.parent.mkdir(parents=True)
        f.write_text(written)
        key = str(self.old / "workspace" / "CLAUDE.local.md")
        self.j["rewrites"] = {"owner_files": {key: f"@{self.old}/config/AGENTS.local.md\n"},
                              "owner_written": {key: mn._sha(f"@{self.new}/config/AGENTS.local.md\n")}}
        return f

    def test_an_owners_file_as_the_migration_wrote_it_is_put_back(self):
        f = self.owner_file(f"@{self.new}/config/AGENTS.local.md\n")
        with mock.patch.object(mn, "ask") as ask:
            self.assertEqual(mn.undo_owner_files(self.j), [])
        ask.assert_not_called()
        self.assertEqual(f.read_text(), f"@{self.old}/config/AGENTS.local.md\n")

    def test_an_owners_file_changed_since_keeps_the_change_on_a_yes(self):
        f = self.owner_file(f"@{self.new}/config/AGENTS.local.md\nmy line, added after\n")
        with mock.patch.object(mn, "ask", return_value=True):
            self.assertEqual(mn.undo_owner_files(self.j), [])
        self.assertEqual(f.read_text(), f"@{self.old}/config/AGENTS.local.md\nmy line, added after\n")

    def test_an_owners_file_changed_since_is_left_on_a_no(self):
        text = f"@{self.new}/config/AGENTS.local.md\nmy line, added after\n"
        f = self.owner_file(text)
        with mock.patch.object(mn, "ask", return_value=False):
            left = mn.undo_owner_files(self.j)
        # named where it will be once the rollback has moved everything back (the list is read after that)
        self.assertEqual(left, [str(self.old / "workspace" / "CLAUDE.local.md")])
        self.assertEqual(f.read_text(), text)


class RollbackState(Base):
    """What a rollback keeps in the journal of itself: nothing once it is given up, and nothing before its refusals."""
    def setUp(self):
        super().setUp()
        # the platform's rendered files, looked at again after a rollback (inv.scan's back mode): none by default
        p = mock.patch.object(mn.inv, "scan", return_value=[])
        self.scan = p.start()
        self.addCleanup(p.stop)

    def journal(self, **kw) -> dict:
        j = {"status": "running", "plan": {"checkout": {"old": "/h/co"}}, "done": ["stop", "repos", "bus"],
             "answers": {}, **kw}
        mp.write_atomic(mp.journal_path(), json.dumps(j))
        return j

    def test_open_sessions_refuse_before_the_rollback_is_journalled(self):
        self.journal()
        with mock.patch.object(mn, "sessions_open", return_value=["alpha (pid 1)"]), mock.patch.object(mn, "say"), \
                self.assertRaises(mn.Refuse):
            mn.cmd_rollback()
        j = mp.read_journal()
        self.assertNotIn("rollback", j, "a --resume would be refused")
        self.assertNotIn("rollback_pairs", j)

    def test_a_rollback_whose_stop_is_refused_leaves_nothing_of_itself(self):
        self.journal()
        with mock.patch.object(mn, "sessions_open", return_value=[]), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "do_stop", side_effect=mn.Refuse("still running")), \
                mock.patch.object(mn, "undo_stop"), self.assertRaises(mn.Refuse):
            mn.cmd_rollback()
        j = mp.read_journal()
        self.assertNotIn("rollback", j)
        self.assertNotIn("rollback_pairs", j)

    def refused_stop(self, **kw):
        self.journal(**kw)
        mp.write_atomic(mp.mark_path(), "{}")
        with mock.patch.object(mn, "sessions_open", return_value=[]), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "do_stop", side_effect=mn.Refuse("pid 7 works in /x")), \
                mock.patch.object(mn, "undo_stop") as undo, self.assertRaises(mn.Refuse) as cm:
            mn.cmd_rollback()
        return undo, str(cm.exception), mp.read_journal()

    def test_a_refused_stop_after_an_undo_keeps_the_platform_stopped(self):
        """A first rollback stopped after undoing the settings (they name the bus's old path, the bus is still at the
        new one): a second whose stop is refused starts nothing, which would make a fresh bus at the old path, and
        keeps the rollback and the mark for the next run."""
        undo, said, j = self.refused_stop(rollback="begun", rollback_pairs=[["/o", "/n"]],
                                          rollback_undone=["settings"])
        undo.assert_not_called()
        self.assertIn("pid 7 works in /x", said)
        self.assertIn("settings", said)
        self.assertIn(f"/h/co/bin/{names.current('cli')} migrate-names --rollback", said,
                      "a command that works before the old checkout's code runs again: by its path")
        self.assertEqual(j["rollback"], "begun")
        self.assertEqual(j["rollback_pairs"], [["/o", "/n"]])
        self.assertTrue(mp.mark_path().exists(), "the maintenance mark stays")

    def test_a_refused_stop_after_a_forward_step_left_half_done_keeps_the_platform_stopped(self):
        """The forward run stopped between the bus's rename and the settings' rewrite."""
        undo, said, j = self.refused_stop(done=["stop", "repos"], doing="bus")
        undo.assert_not_called()
        self.assertIn("bus", said)
        self.assertNotIn("rollback", j, "nothing undone: given up, so --resume stays open")
        self.assertIn("--resume", said)
        self.assertTrue(mp.mark_path().exists(), "the maintenance mark stays")

    def test_each_undo_is_journalled_before_it_acts(self):
        self.journal(done=["stop", "repos", "bus", "evals", "settings"], plan={"checkout": {"old": "/h/co"}, "evals": {}})
        seen = []

        def undo_settings(j):
            seen.append(list(mp.read_journal().get("rollback_undone") or []))
            raise KeyboardInterrupt
        with mock.patch.object(mn, "sessions_open", return_value=[]), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "do_stop"), mock.patch.object(mn, "undo_settings", side_effect=undo_settings), \
                self.assertRaises(KeyboardInterrupt):
            mn.cmd_rollback()
        self.assertEqual(seen, [["settings"]])

    def test_a_bus_with_fewer_events_than_the_migration_began_with_is_never_called_rolled_back(self):
        """A rollback that found an empty bus at the old path (the real one left at the new) refuses before its render,
        and starts nothing."""
        db = self.tmp / "bus" / "bus.db"
        db.parent.mkdir()
        import sqlite3
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE events (id INTEGER)")
        con.commit()
        con.close()
        self.journal(rollback="paths-undone", bus_events=5,
                     plan={"checkout": {"old": "/h/co"}, "bus": {"old": str(db.parent), "new": str(self.tmp / "bus2")}})
        with mock.patch.object(hubconf, "bus_db", return_value=db), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "do_render") as render, mock.patch.object(mn, "do_start") as start, \
                self.assertRaises(mn.Refuse) as cm:
            mn.cmd_rollback()
        render.assert_not_called()
        start.assert_not_called()
        self.assertIn("5", str(cm.exception))
        self.assertIn("/h/co/bin/", str(cm.exception))
        self.assertNotEqual(mp.read_journal()["status"], "rolled-back")

    def test_the_records_of_folders_made_after_the_migration_are_said_to_stay(self):
        self.journal(rollback="paths-undone", answers={"checkout": True}, records_moved=[["/h/co", "/h/co2"]],
                     plan={"checkout": {"old": "/h/co", "new": "/h/co2"}})
        said = []
        with mock.patch.object(mn, "say", side_effect=said.append), mock.patch.object(mn, "do_render"), \
                mock.patch.object(mn, "do_start"), mock.patch("runtime_ports.folder_moved", return_value=[]):
            self.assertEqual(mn.cmd_rollback(), mn.OK)
        self.assertTrue(any("/h/co2" in str(x) and "worktree" in str(x) for x in said), said)

    def test_what_was_left_is_never_called_rolled_back(self):
        self.journal(rollback="paths-undone", rollback_left=["/h/co/CLAUDE.local.md"],
                     plan={"checkout": {"old": "/h/co"}, "bus": {}})

        def render(j, back):
            j["left"] = list(dict.fromkeys([*(j.get("rollback_left") or []), "settings.json: not put back"]))
        said = []
        with mock.patch.object(mn, "say", side_effect=said.append), \
                mock.patch.object(mn, "do_render", side_effect=render), mock.patch.object(mn, "do_start"), \
                mock.patch.object(hubconf, "migrated_stamp", return_value=self.tmp / "stamp"):
            self.assertEqual(mn.cmd_rollback(), mn.FAILED)
        j = mp.read_journal()
        self.assertEqual(j["status"], "rolled-back-except")
        self.assertFalse(any("✓" in str(x) for x in said), said)
        self.assertTrue(any("settings.json" in str(x) for x in said) and any("CLAUDE.local.md" in str(x) for x in said))
        self.assertFalse(mp.migration_open(), "the instance runs on the old names again")
        for again in (mn.cmd_rollback, lambda: mn.main(["--verify"])):
            said.clear()
            with mock.patch.object(mn, "say", side_effect=said.append), mock.patch.object(mn, "terminal_check"), \
                    mock.patch.object(mn, "leftovers", return_value=["settings.json names a new path"]):
                self.assertEqual(again(), mn.FAILED)
            self.assertTrue(any("settings.json" in str(x) for x in said), said)
            self.assertEqual(mp.read_journal()["status"], "rolled-back-except")
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "terminal_check"), \
                mock.patch.object(mn, "leftovers", return_value=[]):
            self.assertEqual(mn.main(["--verify"]), mn.OK, "put right by hand: found so")
        self.assertEqual(mp.read_journal()["status"], "rolled-back")

    def test_a_unit_that_didnt_start_and_records_not_moved_are_left(self):
        self.journal(rollback="paths-undone", answers={"checkout": True}, records_moved=[["/h/co", "/h/co2"]],
                     plan={"checkout": {"old": "/h/co", "new": "/h/co2"}, "bus": {}})

        def start(j):
            j["start_failed"] = ["local.x: refused"]

        def moved(n, o, errors):
            errors.append({"runtime": "claude", "error": "unreadable"})
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "do_render"), \
                mock.patch.object(mn, "do_start", side_effect=start), \
                mock.patch("runtime_ports.folder_moved", side_effect=moved), \
                mock.patch.object(hubconf, "migrated_stamp", return_value=self.tmp / "stamp"):
            self.assertEqual(mn.cmd_rollback(), mn.FAILED)
        j = mp.read_journal()
        self.assertEqual(j["status"], "rolled-back-except")
        self.assertTrue(any("local.x" in x for x in j["left"]) and any("unreadable" in x for x in j["left"]), j["left"])

    def test_an_occupied_old_folder_refuses_before_anything_is_undone(self):
        old, new = self.tmp / "evals", self.tmp / "evals2"
        old.mkdir()
        new.mkdir()
        self.journal(done=["stop", "repos", "bus", "evals", "settings"],
                     plan={"checkout": {"old": "/h/co"}, "evals": {"old": str(old), "new": str(new)}})
        with mock.patch.object(mn, "sessions_open", return_value=[]), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "do_stop"), mock.patch.object(mn, "undo_settings") as us, \
                self.assertRaises(mn.Refuse) as cm:
            mn.cmd_rollback()
        us.assert_not_called()
        self.assertIn(str(old), str(cm.exception))
        j = mp.read_journal()
        self.assertFalse(j.get("rollback_undone"), "nothing undone")
        self.assertNotIn("rollback", j, "given up: --resume stays open")
        self.assertIn("--resume", str(cm.exception), "and the refusal says so")

    def test_an_occupied_old_folder_after_a_completed_run_starts_the_units_again(self):
        """The stop has stopped the units of a migration that ran to its end; the folder check refuses with nothing
        undone: they are started again before the rollback is given up (--resume only verifies, it starts nothing)."""
        old, new = self.tmp / "evals", self.tmp / "evals2"
        old.mkdir()
        new.mkdir()
        self.journal(done=["stop", "repos", "bus", "evals", "settings", "instance", "checkout", "venv", "render",
                           "start", "verify"], status="verified",
                     plan={"checkout": {"old": "/h/co"}, "evals": {"old": str(old), "new": str(new)}})
        with mock.patch.object(mn, "sessions_open", return_value=[]), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "do_stop"), mock.patch.object(mn, "undo_stop") as us, \
                self.assertRaises(mn.Refuse) as cm:
            mn.cmd_rollback()
        us.assert_called_once()
        self.assertNotIn("rollback", mp.read_journal())
        self.assertIn("--resume", str(cm.exception))

    def test_an_occupied_old_folder_on_a_half_done_step_keeps_the_units_stopped(self):
        old, new = self.tmp / "evals", self.tmp / "evals2"
        old.mkdir()
        new.mkdir()
        self.journal(done=["stop", "repos", "bus", "evals"], doing="settings",
                     plan={"checkout": {"old": "/h/co"}, "evals": {"old": str(old), "new": str(new)}})
        with mock.patch.object(mn, "sessions_open", return_value=[]), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "do_stop"), mock.patch.object(mn, "undo_stop") as us, \
                self.assertRaises(mn.Refuse):
            mn.cmd_rollback()
        us.assert_not_called()
        self.assertNotIn("rollback", mp.read_journal())

    def test_an_owners_line_that_named_a_new_path_before_isnt_left_or_turned_back(self):
        """An owner's file that already named a new path before the migration: put back as it was, it is clean; changed
        since, its own line is kept as the owner had it and only the migration's lines are turned back."""
        f = self.tmp / "co" / "CLAUDE.local.md"
        f.parent.mkdir()
        before = "see /h/co/docs\nlater at /h/co2/x\n"
        f.write_text(before)
        j = {"status": "rolled-back-except", "plan": {"checkout": {"old": str(f.parent)}},
             "rollback_pairs": [[str(f.parent), "/h/co2"]], "left": ["x"],
             "rewrites": {"owner_files": {str(f): before}}}
        self.assertEqual(self.recheck(j), mn.OK, "as the owner had it: clean")
        f.write_text(before + "mine\n")
        self.assertEqual(self.recheck(j), mn.OK, "a line of the owner's own, no new path")
        f.write_text(before + "and /h/co2/y\n")
        self.assertEqual(self.recheck(j), mn.FAILED)
        # undo_owner_files on a file changed since: the owner's line naming /h/co2 stays
        mig = self.tmp / "m.md"
        mig.write_text("see /h/co2/docs\nlater at /h/co2/x\nmine\n")
        jj = {"rollback_pairs": [["/h/co", "/h/co2"]],
              "rewrites": {"owner_files": {str(mig): before}, "owner_written": {str(mig): "other"}}}
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True):
            self.assertEqual(mn.undo_owner_files(jj), [])
        self.assertEqual(mig.read_text(), "see /h/co/docs\nlater at /h/co2/x\nmine\n")

    def test_a_tool_file_as_it_was_before_is_left_and_any_other_turned_back(self):
        """Back: a journalled file whose hash is its hash before was never rewritten (the run stopped first): left as
        it is. Any other is the migration's, turned back even with no hash after (the run stopped before saving it;
        the preflight made sure none named a new path before). One that is a link now is named, never followed."""
        same, crashed, link = self.tmp / "a.json", self.tmp / "b.json", self.tmp / "c.json"
        same.write_text('{"x": "/h/co/y"}\n')
        crashed.write_text('{"x": "/h/co2/y"}\n')
        link.symlink_to(same)
        j = {"owners": {"tool_files": {str(same): {"before": mn._sha_file(same)},
                                       str(crashed): {"before": mn._sha('{"x": "/h/co/y"}\n')},
                                       str(link): {"before": "h3"}}}}
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True), \
                mock.patch.object(mn, "save"):
            left = mn.project_tool_files(j, [("/h/co2", "/h/co")], back=True)
        self.assertEqual(same.read_text(), '{"x": "/h/co/y"}\n')
        self.assertEqual(crashed.read_text(), '{"x": "/h/co/y"}\n', "the migration's rewrite, turned back")
        self.assertEqual([x for x in left if str(link) in x] != [], True, left)
        self.assertEqual(list(j["owners"]["tool_files"]), [str(link)])

    def test_a_forward_run_stopped_inside_the_tool_files_is_turned_back(self):
        """The forward run rewrote one project's tool file and stopped at the next: the journal it saved says the
        first was rewritten, and the rollback puts it back byte for byte."""
        import copy
        a, b = self.tmp / "a" / "settings.json", self.tmp / "b" / "settings.json"
        for f in (a, b):
            f.parent.mkdir()
            f.write_text('{"x": "/h/co/y"}\n')
        saved = {}
        real, calls = hubconf.write_atomic, []

        def wa(path, text, **kw):
            calls.append(path)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real(path, text, **kw)
        j = {"plan": {"projects": []}, "owners": {}}
        with mock.patch.object(mn.inv, "tool_files", return_value=[(a, False), (b, False)]), \
                mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True), \
                mock.patch.object(mn, "save", side_effect=lambda jj: saved.update(j=copy.deepcopy(jj))), \
                mock.patch.object(hubconf, "write_atomic", side_effect=wa), self.assertRaises(OSError):
            mn.project_tool_files(j, [("/h/co", "/h/co2")], back=False)
        self.assertEqual(a.read_text(), '{"x": "/h/co2/y"}\n')
        jj = saved["j"]
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True), \
                mock.patch.object(mn, "save"):
            left = mn.project_tool_files(jj, [("/h/co2", "/h/co")], back=True)
        self.assertEqual((a.read_text(), b.read_text(), left), ('{"x": "/h/co/y"}\n',) * 2 + ([],))

    def test_an_owners_new_path_line_is_kept_by_position(self):
        """The owner had a line naming a new path, and the migration wrote the same text from an old one elsewhere in
        the file: changed since, each line goes back to what the owner had at its place, whichever comes first, and
        the owner's new lines stay as they are. Two lines the rewrite made alike may still be guessed wrong (an owner
        who deleted one of them, say): the file is named for the owner to check."""
        nd = mn._needles([("/h/co2", "/h/co")])
        for before in ("x /h/co2/a\nx /h/co/a\n", "x /h/co/a\nx /h/co2/a\n",
                       "a:\n  path: /h/co/x\nb:\n  path: /h/co2/x\n", "a:\n  path: /h/co2/x\nb:\n  path: /h/co/x\n"):
            mig = self.tmp / "m.md"
            mig.write_text(mn.mp.rewrite(before, [("/h/co", "/h/co2")]) + "mine\n")
            jj = {"rollback_pairs": [["/h/co", "/h/co2"]],
                  "rewrites": {"owner_files": {str(mig): before}, "owner_written": {str(mig): "other"}}}
            with mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True):
                left = mn.undo_owner_files(jj)
            self.assertEqual(len(left), 1, left)
            self.assertIn(str(mig), left[0])
            self.assertEqual(mig.read_text(), before + "mine\n", before)
            self.assertIsNone(mn._lines_not_had(mig, before, nd), before)
            # the owner's own new line naming a new path: kept, and named
            mig.write_text(mn.mp.rewrite(before, [("/h/co", "/h/co2")]) + "y /h/co2/b\n")
            with mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True):
                left = mn.undo_owner_files(jj)
            self.assertEqual(mig.read_text(), before + "y /h/co2/b\n", before)
            self.assertEqual(len(left), 2, left)
            self.assertTrue(mn._lines_not_had(mig, before, nd).endswith(str(len(before.splitlines()) + 1)))
            # the file as the migration left it, not put back: both lines found
            mig.write_text(mn.mp.rewrite(before, [("/h/co", "/h/co2")]))
            self.assertIsNotNone(mn._lines_not_had(mig, before, nd), before)

    def test_line_endings_dont_count_against_a_line(self):
        """An editor that turned the file's line endings into CRLF since the migration: every line still as written is
        put back (with the file's endings now), and none is taken for the owner's; nor in the look after."""
        nd = mn._needles([("/h/co2", "/h/co")])
        before = "a\nsee /h/co/docs\nz\n"
        mig = self.tmp / "crlf.md"
        mig.write_bytes(mn.mp.rewrite(before, [("/h/co", "/h/co2")]).replace("\n", "\r\n").encode())
        jj = {"rollback_pairs": [["/h/co", "/h/co2"]],
              "rewrites": {"owner_files": {str(mig): before}, "owner_written": {str(mig): "other"}}}
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True):
            self.assertEqual(mn.undo_owner_files(jj), [])
        self.assertEqual(mig.read_bytes(), before.replace("\n", "\r\n").encode())
        self.assertIsNone(mn._lines_not_had(mig, before, nd))

    def test_an_owners_edit_between_a_stop_and_the_resume_survives_the_rollback(self):
        """The forward run wrote an owner's file and stopped; the owner added a line naming an old path; the resume
        rewrites the file again. The journal's text before is then the first one with the owner's line, so the
        rollback (the file as the resume wrote it: by its hash) puts back both."""
        f = self.tmp / "CLAUDE.local.md"
        first = "local\nsee /h/co/docs\n"
        pairs = [("/h/co", "/h/co2")]
        f.write_text(mn.mp.rewrite(first, pairs) + "my own line /h/co/notes\n")
        j = {"plan": {"projects": [], "checkout": {"old": "/h/co", "new": None}}, "answers": {}, "owners": {},
             "rewrites": {"owner_files": {str(f): first}, "owner_written": {str(f): mn._sha(mn.mp.rewrite(first, pairs))}}}
        with mock.patch.object(mn.hubconf, "config_dir", return_value=self.tmp / "cfg"), \
                mock.patch.object(mn.hubconf, "MAIN", str(self.tmp)), mock.patch.object(mn, "_worktrees", return_value=[]), \
                mock.patch.object(mn.runtime_ports, "settings_files", return_value=[]), \
                mock.patch.object(mn.runtime_ports, "rules_file_names", return_value=["CLAUDE.local.md"]), \
                mock.patch.object(mn, "mcp_moves", return_value=[]), \
                mock.patch.object(mn, "project_tool_files", return_value=[]), \
                mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True), mock.patch.object(mn, "save"):
            mn.owners_class(j, pairs, back=False)
        self.assertEqual(f.read_text(), "local\nsee /h/co2/docs\nmy own line /h/co2/notes\n")
        jj = {"rollback_pairs": [["/h/co", "/h/co2"]], "rewrites": j["rewrites"]}
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True):
            self.assertEqual(mn.undo_owner_files(jj), [])
        self.assertEqual(f.read_text(), first + "my own line /h/co/notes\n")

    def test_a_config_files_lines_go_back_with_their_variables_old_spelling(self):
        """A config file the forward run rewrote with the variables' new spelling, changed since: its lines still as
        written are found and put back with the old spelling, whichever name of the config folder the rollback runs
        under (the written text is the one whose hash the journal has)."""
        old_var = names.env_names("PROJECT")[0]
        new_var = names.env_names("PROJECT")[1]
        newcfg = self.tmp / "new" / "config"
        newcfg.mkdir(parents=True)
        f = newcfg / "services.tsv"
        before = f"a\trun {old_var}=x /h/co/bin/a\nb\tkeep\n"
        written = f"a\trun {new_var}=x /h/co2/bin/a\nb\tkeep\n"
        f.write_text(written + "mine\n")
        jj = {"rollback_pairs": [["/h/co", "/h/co2"]],
              "rewrites": {"owner_files": {str(f): before}, "owner_written": {str(f): mn._sha(written)}}}
        with mock.patch.object(mn.hubconf, "config_dir", return_value=self.tmp / "old" / "config"), \
                mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True):
            self.assertEqual(mn.undo_owner_files(jj), [])
        self.assertEqual(f.read_text(), before + "mine\n")

    def recheck(self, j, moved=lambda n, o, errors: None, files=()):
        units = mock.Mock(platform=lambda: [])
        with mock.patch("runtime_ports.settings_files", return_value=list(files)), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch("runtime_ports.folder_moved", side_effect=moved), \
                mock.patch.object(mn, "mcp_moves", return_value=[]), mock.patch.object(mn, "Units", return_value=units), \
                mock.patch.object(mn, "save"), mock.patch.object(mn, "say"):
            return mn.recheck_left(j)

    def test_a_rendered_file_naming_a_new_path_is_found_by_the_rollback_and_again(self):
        """The render back is looked at as --verify looks at the forward render: a link, a repo's config, a rules
        block or a unit the rollback left naming a new path is on the list at its end, and found again after."""
        self.journal(rollback="paths-undone", plan={"checkout": {"old": "/h/co", "new": "/h/co2"}, "bus": {}},
                     rollback_pairs=[["/h/co", "/h/co2"]])
        self.scan.return_value = [{"cls": "rewritten", "where": "/h/co/.git/config", "what": "line 3"}]
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "do_render"), mock.patch.object(mn, "do_start"), \
                mock.patch.object(hubconf, "migrated_stamp", return_value=self.tmp / "stamp"):
            self.assertEqual(mn.cmd_rollback(), mn.FAILED)
        j = mp.read_journal()
        self.assertEqual(j["status"], "rolled-back-except")
        self.assertTrue(any("/h/co/.git/config" in x for x in j["left"]), j["left"])
        self.assertEqual(self.scan.call_args.kwargs.get("back") and self.scan.call_args.kwargs["back"][0][0], "/h/co2")
        self.assertEqual(self.recheck(j), mn.FAILED, "nothing changed: found again")
        self.scan.return_value = []
        self.assertEqual(self.recheck(j), mn.OK)

    def test_a_unit_whose_start_failed_is_found_again_while_it_isnt_running(self):
        j = {"status": "rolled-back-except", "plan": {"checkout": {"old": "/h/co"}}, "rollback_pairs": [],
             "units": ["local.brunna.scheduler"], "start_failed": ["local.agent-hub.scheduler: refused"],
             "left": ["local.agent-hub.scheduler: refused"]}
        self.assertEqual(self.recheck(j), mn.FAILED, "a unit stopped for the migration isn't there: still left")
        self.assertTrue(any("scheduler" in x for x in j["left"]), j["left"])

    def test_records_not_moved_back_are_moved_again_and_kept_while_they_fail(self):
        j = {"status": "rolled-back-except", "plan": {"checkout": {"old": "/h/agent-hub", "new": "/h/brunna"}},
             "rollback_pairs": [["/h/agent-hub", "/h/brunna"]], "records_moved": [["/h/agent-hub", "/h/brunna"]],
             "records_left": True, "left": ["claude: its records weren't moved back: PermissionError"]}

        def fails(n, o, errors):
            errors.append({"runtime": "claude", "error": "PermissionError"})
        self.assertEqual(self.recheck(j, fails), mn.FAILED)
        self.assertEqual(j["status"], "rolled-back-except")
        self.assertTrue(any("PermissionError" in x for x in j["left"]))
        self.assertEqual(self.recheck(j), mn.OK, "moved this time")
        self.assertEqual(j["status"], "rolled-back")

    def test_an_owners_file_is_looked_at_where_the_rollback_put_it(self):
        """Its journal key is where the forward render found it, under the new checkout."""
        old_f = self.tmp / "agent-hub" / "CLAUDE.local.md"
        old_f.parent.mkdir()
        old_f.write_text(f"see {self.tmp / 'brunna'}/docs\n")
        j = {"status": "rolled-back-except", "plan": {"checkout": {"old": str(self.tmp / "agent-hub")}},
             "rollback_pairs": [[str(self.tmp / "agent-hub"), str(self.tmp / "brunna")]],
             "rewrites": {"owner_files": {str(self.tmp / "brunna" / "CLAUDE.local.md"): "x"}}, "left": ["x"]}
        self.assertEqual(self.recheck(j), mn.FAILED)
        self.assertTrue(any(str(old_f) in x for x in j["left"]), j["left"])

    def test_doctor_says_a_journal_it_cant_read(self):
        mp.journal_path().parent.mkdir(parents=True, exist_ok=True)
        mp.journal_path().mkdir()   # a folder where the file should be: reading it is an OSError
        level, what, _fix = mn._agenthub().names_row()
        self.assertEqual(level, "warn")
        self.assertIn(str(mp.journal_path()), what)

    def test_doctor_names_what_the_rollback_left(self):
        self.journal(status="rolled-back-except", left=["settings.json names a new path"])
        level, what, fix = mn._agenthub().names_row()
        self.assertEqual(level, "warn")
        self.assertIn("settings.json", what)
        self.assertIn("--verify", fix)

    def test_the_first_parts_leftovers_reach_the_end(self):
        """The owner's files left in the rollback's first part are kept for its render's list, never overwritten."""
        j = {"rollback_left": ["/h/co/CLAUDE.local.md"], "plan": {"projects": []}, "done": []}
        with mock.patch.object(mn, "take_lock", return_value=None), mock.patch.object(mn, "_render"), \
                mock.patch.object(mn, "Units"), mock.patch.object(mn, "_git_configs"), \
                mock.patch.object(mn, "repoint_links", return_value=[]), \
                mock.patch.object(mn, "rollback_pairs", return_value=[]), \
                mock.patch.object(mn, "owners_class", return_value=(["mcp"], [])), mock.patch.object(mn, "say"):
            mn.do_render(j, back=True)
        self.assertEqual(j["left"], ["/h/co/CLAUDE.local.md", "mcp"])

    def test_pairs_are_made_again_unless_the_rollback_has_begun(self):
        self.journal(rollback_pairs=[["/stale", "/stale-new"]])
        with mock.patch.object(mn, "sessions_open", return_value=[]), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "do_stop", side_effect=mn.Refuse("stop here")), \
                mock.patch.object(mn, "undo_stop"), mock.patch.object(mn, "abandon_rollback") as ab, \
                mock.patch.object(mn.mp, "pairs", return_value=[("/a", "/b")]), self.assertRaises(mn.Refuse):
            mn.cmd_rollback()
        self.assertEqual(ab.call_args[0][0]["rollback_pairs"], [("/a", "/b")])

    def test_resume_clears_what_an_abandoned_rollback_left(self):
        self.journal(rollback_pairs=[["/stale", "/stale-new"]], done=[])
        with mock.patch.object(mn, "run_steps", return_value=mn.OK), mock.patch.object(mn, "say"):
            self.assertEqual(mn.cmd_resume(), mn.OK)
        self.assertNotIn("rollback_pairs", mp.read_journal())


class MaintenanceMark(Base):
    """The mark is held while the run goes on: a run longer than its hour isn't taken for one left half done."""
    def stale(self):
        mp.write_atomic(mp.mark_path(), json.dumps({"until": time.time() - 60}))

    def until(self):
        return json.loads(mp.mark_path().read_text())["until"]

    def test_each_step_refreshes_it(self):
        self.stale()
        mn.begin({"done": ["stop"]}, "repos")
        self.assertGreater(self.until(), time.time() + 1800)

    def test_each_undo_refreshes_it(self):
        self.stale()
        mn.undoing({"done": ["stop"]}, "settings")
        self.assertGreater(self.until(), time.time() + 1800)


class Preflight(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(mn.inv, "tool_files", return_value=[])   # no project's tool folder, unless a test says
        p.start()
        self.addCleanup(p.stop)

    def test_a_user_file_that_names_a_new_path_already_refuses(self):
        """A rollback turns every new path back in the user-level files the migration changed: one naming a new path
        before it would be turned to the old one too."""
        f = self.tmp / "settings.json"
        f.write_text('{"mine": "/h/brunna/x"}\n')
        plan = {"checkout": {"old": "/h/agent-hub", "new": "/h/brunna"}, "settings": {}, "venv": {}}
        with mock.patch.object(mn.owner_terminal, "refusal", return_value=None), \
                mock.patch.object(mn, "_git", return_value=subprocess.CompletedProcess([], 0, "main\n", "")), \
                mock.patch.object(mn.inv, "moving", return_value=[("checkout", "/h/agent-hub", "/h/brunna")]), \
                mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn, "checkout_entry_errors", return_value=[]), \
                mock.patch.object(mn, "sessions_open", return_value=[]), \
                mock.patch.object(mn, "still_running", return_value=[]), \
                mock.patch("runtime_ports.settings_files", return_value=[str(f)]):
            why = mn.preflight(plan, [], fresh=True)
        self.assertTrue(any(str(f) in w for w in why), why)

    def preflight(self, files, behind=()):
        plan = {"checkout": {"old": "/h/agent-hub", "new": "/h/brunna"}, "settings": {}, "venv": {}}
        with mock.patch.object(mn.owner_terminal, "refusal", return_value=None), \
                mock.patch.object(mn, "_git", return_value=subprocess.CompletedProcess([], 0, "main\n", "")), \
                mock.patch.object(mn.inv, "moving", return_value=[("checkout", "/h/agent-hub", "/h/brunna")]), \
                mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn, "checkout_entry_errors", return_value=[]), \
                mock.patch.object(mn, "sessions_open", return_value=[]), \
                mock.patch.object(mn, "still_running", return_value=[]), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=list(behind)), \
                mock.patch("runtime_ports.settings_files", return_value=[str(f) for f in files]):
            return mn.preflight(plan, [], fresh=True)

    def test_the_entries_naming_a_new_path_are_named(self):
        f = self.tmp / ".claude.json"
        f.write_text(json.dumps({"projects": {"/h/brunna/.claude/worktrees/side": {"trust": True}, "/h/x": {}},
                                 "key": "sk-SECRET"}))
        why = self.preflight([f])
        self.assertTrue(any("/h/brunna/.claude/worktrees/side" in w for w in why), why)
        self.assertFalse(any("SECRET" in w for w in why))

    def test_a_projects_own_tool_file_naming_a_new_path_refuses(self):
        """A rollback turns every new path back in a project's own tool file the migration changed (journalled by hash,
        never text): one naming a new path before can't be told from the migration's, so it refuses, named."""
        own = self.tmp / "settings.json"
        own.write_text('{"permissions": {"allow": ["Read(/h/brunna/notes/**)"]}}\n')
        rendered = self.tmp / "config.toml"
        rendered.write_text('x = "/h/brunna/y"\n')
        with mock.patch.object(mn.inv, "tool_files", return_value=[(own, False), (rendered, True)]):
            why = self.preflight([])
        self.assertTrue(any(str(own) in w and "/h/brunna/notes" in w for w in why), why)
        self.assertFalse(any(str(rendered) in w for w in why), "one the platform renders whole is its own")

    def test_a_file_that_cant_be_read_refuses(self):
        hit = {"cls": "owner's", "where": "/w/alpha/CLAUDE.local.md", "what": "not read: a link to /nowhere",
               "unread": True}
        plan = {"checkout": {"old": "/h/agent-hub", "new": "/h/brunna"}, "settings": {}, "venv": {}}
        with mock.patch.object(mn.owner_terminal, "refusal", return_value=None), \
                mock.patch.object(mn, "_git", return_value=subprocess.CompletedProcess([], 0, "main\n", "")), \
                mock.patch.object(mn.inv, "moving", return_value=[("checkout", "/h/agent-hub", "/h/brunna")]), \
                mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn, "checkout_entry_errors", return_value=[]), \
                mock.patch.object(mn, "sessions_open", return_value=[]), \
                mock.patch.object(mn, "still_running", return_value=[]), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch("runtime_ports.settings_files", return_value=[]):
            why = mn.preflight(plan, [hit, {**hit, "cls": "rebuilt", "where": "/w/beta/.codex/config.toml"}],
                               fresh=True)
        self.assertTrue(any("/w/alpha/CLAUDE.local.md" in w and "/nowhere" in w for w in why), why)
        # one the platform writes whole isn't said to be one it couldn't change
        own = next(w for w in why if "/w/alpha/CLAUDE.local.md" in w)
        rebuilt = next(w for w in why if "/w/beta/.codex/config.toml" in w)
        self.assertNotEqual(own.replace("/w/alpha/CLAUDE.local.md", ""), rebuilt.replace("/w/beta/.codex/config.toml", ""))

    def test_a_file_that_isnt_utf8_refuses(self):
        """An owner's file that isn't UTF-8 couldn't be written back as it was: unread, so the preflight names it."""
        f = self.tmp / "notes.md"
        f.write_bytes(b"caf\xe9 /h/agent-hub/bin\n")
        hits = mn.inv._file_hits(f, "owner's", mn._needles([("/h/agent-hub", "/h/brunna")]))
        plan = {"checkout": {"old": "/h/agent-hub", "new": "/h/brunna"}, "settings": {}, "venv": {}}
        with mock.patch.object(mn.owner_terminal, "refusal", return_value=None), \
                mock.patch.object(mn, "_git", return_value=subprocess.CompletedProcess([], 0, "main\n", "")), \
                mock.patch.object(mn.inv, "moving", return_value=[("checkout", "/h/agent-hub", "/h/brunna")]), \
                mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn, "checkout_entry_errors", return_value=[]), \
                mock.patch.object(mn, "sessions_open", return_value=[]), \
                mock.patch.object(mn, "still_running", return_value=[]), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch("runtime_ports.settings_files", return_value=[]):
            why = mn.preflight(plan, hits, fresh=True)
        self.assertTrue(any(str(f) in w and "UTF-8" in w for w in why), why)

    def test_hooks_behind_or_untrusted_refuse_before_anything_moves(self):
        why = self.preflight([], behind=["codex: config.toml is a link"])
        self.assertTrue(any("config.toml is a link" in w for w in why), why)
        # the remedy named reaches a runtime not in runtime.installed (plain --update keeps to those)
        self.assertTrue(any("--every-runtime" in w for w in why), why)


class Verify(Base):
    def test_hooks_not_current_or_untrusted_fail_it(self):
        j = {"done": ["start"], "plan": {"venv": {}, "checkout": {}}, "answers": {}}
        units = mock.Mock(platform=lambda: [], loaded=lambda label: True)
        with mock.patch.object(mn.inv, "scan", return_value=[]), mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn, "Units", return_value=units), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "save"), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=["codex: some hooks aren't trusted"]):
            self.assertEqual(mn.verify(j), mn.FAILED)
        self.assertEqual(j["status"], "verify-failed")


class ConfigHooksPath(Base):
    """The config repo's core.hooksPath: set to the new checkout's hooks, and back to what it was (or to none)."""
    def setUp(self):
        super().setUp()
        self.cfg = self.tmp / "config"
        self.cfg.mkdir()
        subprocess.run(["git", "init", "-q", str(self.cfg)], check=True)
        for p in (mock.patch.object(hubconf, "config_dir", return_value=self.cfg), mock.patch.object(mn, "save")):
            p.start()
            self.addCleanup(p.stop)
        self.j = {"plan": {"platform_repos": []}}

    def hooks_path(self):
        r = mn._git(self.cfg, "config", "--get", "core.hooksPath")
        return r.stdout.strip() if r.returncode == 0 else None

    def round_trip(self):
        with mock.patch.object(hubconf, "MAIN", self.tmp / "new-co"):
            mn._git_configs(self.j, [])
        self.assertEqual(self.hooks_path(), str(self.tmp / "new-co" / "githooks" / "config"))
        with mock.patch.object(hubconf, "MAIN", self.tmp / "old-co"):
            mn._git_configs(self.j, [], back=True)

    def test_a_global_hooks_path_is_never_taken_for_the_repos_own(self):
        glob = self.tmp / "gitconfig"
        glob.write_text("[core]\n\thooksPath = /the/global/hooks\n")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(glob)}):
            self.round_trip()
            r = mn._git(self.cfg, "config", "--local", "--get", "core.hooksPath")
        self.assertNotEqual(r.returncode, 0, "the repo had none of its own: none after")

    def test_a_render_run_again_after_the_rollback_restores_it_again(self):
        mn._git(self.cfg, "config", "core.hooksPath", "/the/owners/hooks")
        self.round_trip()
        mn._git(self.cfg, "config", "core.hooksPath", "/set/by/init")
        with mock.patch.object(hubconf, "MAIN", self.tmp / "old-co"):
            mn._git_configs(self.j, [], back=True)
        self.assertEqual(self.hooks_path(), "/the/owners/hooks")

    def test_a_hooks_path_of_the_owners_comes_back(self):
        mn._git(self.cfg, "config", "core.hooksPath", "/the/owners/hooks")
        self.round_trip()
        self.assertEqual(self.hooks_path(), "/the/owners/hooks")

    def test_none_before_is_none_after(self):
        self.round_trip()
        self.assertIsNone(self.hooks_path())

    def test_the_value_from_before_the_render_is_the_one_kept(self):
        """init, in the render, sets the hooks path before the configs are rewritten: what was there before it is
        what comes back."""
        mn.journal_hooks_path(self.j)
        mn._git(self.cfg, "config", "core.hooksPath", "/set/by/init")
        self.round_trip()
        self.assertIsNone(self.hooks_path())


class ImportsUpFront(unittest.TestCase):
    def test_no_platform_module_is_imported_inside_a_function(self):
        """A step renames the running checkout away: an import afterwards fails (an interrupted --rollback run again)."""
        import ast
        tree = ast.parse((ROOT / "bin" / "migrate_names.py").read_text())
        mods = {f.stem for f in (ROOT / "bin").glob("*.py")}
        late = []
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(fn):
                    if isinstance(node, ast.Import):
                        late += [f"{fn.name}: {a.name}" for a in node.names if a.name.split(".")[0] in mods]
                    elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in mods:
                        late.append(f"{fn.name}: {node.module}")
        # landlock_mounts: Linux only, read by verify and the dry run, each its own fresh process on the checkout
        self.assertEqual([x for x in late if not x.endswith("landlock_mounts")], [])


class Systemd(Base):
    def setUp(self):
        super().setUp()
        for name in ("local.alpha.tick.service", "local.alpha.tick.timer", "local.alpha.web.service"):
            (self.units_dir / name).write_text("x")

    def test_a_timer_pair_is_stopped_whole(self):
        self.units("systemd").stop("local.alpha.tick")
        self.assertEqual(self.calls, [
            ["systemctl", "--user", "disable", "--", "local.alpha.tick.timer"],
            ["systemctl", "--user", "stop", "--", "local.alpha.tick.timer"],
            ["systemctl", "--user", "disable", "--", "local.alpha.tick.service"],
            ["systemctl", "--user", "stop", "--", "local.alpha.tick.service"]])

    def test_a_timer_pair_starts_by_its_timer(self):
        self.units("systemd").start("local.alpha.tick")
        self.assertEqual(self.calls[-1], ["systemctl", "--user", "enable", "--now", "--", "local.alpha.tick.timer"])
        self.calls.clear()
        self.units("systemd").start("local.alpha.web")
        self.assertEqual(self.calls[-1], ["systemctl", "--user", "enable", "--now", "--", "local.alpha.web.service"])


class StopThatCantFinish(Base):
    def test_the_units_come_back_and_the_migration_is_rolled_back(self):
        for label in (self.scheduler, self.watchdog, "local.alpha.web"):
            (self.units_dir / f"{label}.plist").write_text("x")
        j = {"status": "running", "plan": {"checkout": {"old": str(self.tmp / "co"), "new": None}},
             "answers": {}, "done": []}
        mn.save(j)
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "still_running", return_value=["pid 1 works in /x"]), \
                mock.patch.object(mn, "DETACHED_WAIT_S", 0), mock.patch.object(mn, "say"):
            with self.assertRaises(mn.Refuse):
                mn.run_steps(j)
        started = {c[2].rsplit("/", 1)[1] for c in self.calls if c[1] == "enable"}
        self.assertEqual(started, {self.scheduler, "local.alpha.web"})
        self.assertEqual(mp.read_journal()["status"], "rolled-back")
        self.assertFalse(mp.mark_path().exists(), "the mark is cleared")
        self.assertFalse(mp.migration_open())


class FakeAgentHub:
    """bin/agenthub's registration helpers, for a tool whose commands are only recorded."""
    def __init__(self, found=True, fail=None):
        self.found, self.fail, self.ran = found, fail, []

    def agent_presets(self):
        return {"claude": {"mcp_register": ["claude", "mcp", "add", "{server}", "--", "{cli}", "mcp"],
                           "mcp_unregister": ["claude", "mcp", "remove", "{server}"]}}

    def agent_found(self, info):
        return pathlib.Path("/stand-in/claude") if self.found else None

    def agent_env(self, info):
        return {}

    def mcp_argv(self, template, server):
        return [server if a == "{server}" else "cli" if a == "{cli}" else a for a in template]


class McpRegistration(Base):
    def setUp(self):
        super().setUp()
        self.ah = FakeAgentHub()
        cfg = self.tmp / "config"
        cfg.mkdir()
        self.ran = []
        for p in (mock.patch.object(mn, "_agenthub", return_value=self.ah),
                  mock.patch.object(mn, "say"),
                  mock.patch.object(hubconf, "config_dir", return_value=cfg),
                  mock.patch.object(hubconf, "MAIN", self.tmp / "co"),
                  mock.patch("runtime_ports.settings_files", return_value=[]),
                  mock.patch.object(mn.subprocess, "run", side_effect=self.sub)):
            p.start()
            self.addCleanup(p.stop)
        self.j = {"plan": {"checkout": {"old": "/x", "new": None}, "projects": []}, "answers": {}, "done": []}

    def sub(self, argv, **kw):
        self.ran.append(argv)
        bad = self.ah.fail and self.ah.fail in argv
        return subprocess.CompletedProcess(argv, 1 if bad else 0, "", "refused" if bad else "")

    def regs(self, name):
        return mock.patch("runtime_ports.mcp_registrations",
                          return_value={"claude": [{"name": name, "scope": "user"}], "codex": []})

    def test_the_old_name_is_registered_again_under_the_new_one_on_a_yes(self):
        with self.regs(names.old("cli")), mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=False)
        self.assertEqual(left, [])
        self.assertEqual(self.ran, [["claude", "mcp", "add", names.new("cli"), "--", "cli", "mcp"],
                                    ["claude", "mcp", "remove", names.old("cli")]], "the new one first")
        self.assertTrue(self.j["owners"]["mcp"])

    def test_a_no_leaves_it_and_says_so(self):
        with self.regs(names.old("cli")), mock.patch.object(mn, "ask", return_value=False):
            left, _cfg = mn.owners_class(self.j, [], back=False)
        self.assertEqual(self.ran, [])
        self.assertTrue(any(names.old("cli") in x for x in left), left)

    def test_a_failed_registration_keeps_the_old_one(self):
        self.ah.fail = "add"
        with self.regs(names.old("cli")), mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=False)
        self.assertEqual([a[2] for a in self.ran], ["add"], "the old one isn't removed")
        self.assertTrue(left)

    def test_again_after_a_stop_between_the_two_only_what_is_left_is_done(self):
        """Stopped after the registration under the new name and before the old one's removal: the next run removes
        the old one and doesn't register the new one again (the tool refuses a name already there)."""
        both = mock.patch("runtime_ports.mcp_registrations", return_value={
            "claude": [{"name": names.old("cli"), "scope": "user"}, {"name": names.new("cli"), "scope": "user"}]})
        with both, mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=False)
        self.assertEqual((left, self.ran), ([], [["claude", "mcp", "remove", names.old("cli")]]))
        # and a removal of a name already gone isn't run either
        self.ran.clear()
        with self.regs(names.new("cli")):
            self.assertEqual(mn.mcp_register_again(["claude"], names.old("cli"), names.new("cli")), [])
        self.assertEqual(self.ran, [])

    def test_nothing_is_asked_when_it_is_registered_under_the_new_name(self):
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", side_effect=AssertionError("asked")):
            self.assertEqual(mn.owners_class(self.j, [], back=False), ([], []))

    def test_the_rollback_puts_back_only_what_it_moved(self):
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", side_effect=AssertionError("asked")):
            mn.owners_class(self.j, [], back=True)
        self.j["owners"] = {"mcp": ["claude"]}
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=True)
        self.assertEqual([a[2:4] for a in self.ran], [["add", names.old("cli")], ["remove", names.new("cli")]])
        self.assertEqual(self.j["owners"]["mcp"], [], "put back, so out of the journal")

    def test_the_rollback_registers_the_old_name_with_the_owners_own_command(self):
        """Forward, the old registration's command is journalled (its words only); back, the old name is registered
        with that command, not the one this release would give it."""
        own = ["/h/co/bin/py", "/h/co/bin/agenthub", "mcp"]
        old = mock.patch("runtime_ports.mcp_registrations",
                         return_value={"claude": [{"name": names.old("cli"), "scope": "user", "words": own}]})
        with old, mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=False)
        self.assertEqual(self.j["owners"]["mcp_words"], {"claude": own})
        self.ran.clear()
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=True)
        self.assertEqual(self.ran, [["claude", "mcp", "add", names.old("cli"), "--", *own],
                                    ["claude", "mcp", "remove", names.new("cli")]])
        # journalled after the migration's own rewrite of the user-level file (a --resume): its new paths turned back
        self.j["owners"]["mcp"] = ["claude"]
        self.j["owners"]["mcp_words"] = {"claude": [w.replace("/h/co/", "/h/co2/") for w in own]}
        self.ran.clear()
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [("/h/co2", "/h/co")], back=True)
        self.assertEqual(self.ran[0], ["claude", "mcp", "add", names.old("cli"), "--", *own])

    def with_codex(self):
        ah = self.ah

        def presets():
            claude = FakeAgentHub.agent_presets(ah)["claude"]
            return {"claude": claude, "codex": {"mcp_register": ["codex", "mcp", "add", "{server}", "--", "{cli}", "mcp"],
                                                "mcp_unregister": ["codex", "mcp", "remove", "{server}"]}}
        ah.agent_presets = presets

    def test_the_rollback_leaves_a_runtime_registered_under_the_new_name_before_the_migration(self):
        self.with_codex()
        before = {"claude": [{"name": names.old("cli"), "scope": "user"}], "codex": [{"name": names.new("cli"), "scope": "user"}]}
        with mock.patch("runtime_ports.mcp_registrations", return_value=before), \
                mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=False)
        self.assertEqual(self.j["owners"]["mcp"], ["claude"], "only what it moves is journalled")
        self.ran.clear()
        after = {"claude": [{"name": names.new("cli"), "scope": "user"}], "codex": [{"name": names.new("cli"), "scope": "user"}]}
        with mock.patch("runtime_ports.mcp_registrations", return_value=after), \
                mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=True)
        self.assertEqual([a[0] for a in self.ran], ["claude", "claude"], "codex was never moved: left alone")

    def test_a_rollback_that_stops_partway_keeps_what_is_left_to_put_back(self):
        self.with_codex()
        self.j["owners"] = {"mcp": ["claude", "codex"]}
        both = {"claude": [{"name": names.new("cli"), "scope": "user"}], "codex": [{"name": names.new("cli"), "scope": "user"}]}
        self.ah.fail = "codex"
        with mock.patch("runtime_ports.mcp_registrations", return_value=both), \
                mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=True)
        self.assertTrue(left)
        self.assertEqual(self.j["owners"]["mcp"], ["codex"], "claude is back; codex is still to put back")

    def test_a_registration_with_its_own_environment_or_folder_is_named_and_none_of_it_journalled(self):
        """The adapters give an environment's values, never its keys: not journalled, and the registration under the
        other name is made without them, so it is named for the owner both ways."""
        own = {"name": names.old("cli"), "scope": "user", "words": ["/h/co/bin/py", "mcp"],
               "env_values": ["sk-VALUE"], "cwd": "/h/somewhere"}
        with mock.patch("runtime_ports.mcp_registrations", return_value={"claude": [own]}), \
                mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=False)
        self.assertNotIn("sk-VALUE", json.dumps(self.j))
        self.assertNotIn("/h/somewhere", json.dumps(self.j))
        self.assertEqual(self.j["owners"]["mcp_by_hand"], ["claude"])
        self.assertTrue(any("claude" in x and names.old("cli") in x for x in left), left)
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=True)
        self.assertTrue(any("claude" in x and names.new("cli") in x for x in left), left)

    def test_words_that_look_like_a_secret_are_never_journalled(self):
        for words in (["npx", "srv", "--header", "Authorization: Bearer abc"], ["srv", "API_KEY=abc"],
                      ["srv", "--token=abc"], ["srv", "ghp_0123456789abcdefghijklmnopqrstuv"]):
            self.j = {"plan": {"checkout": {"old": "/x", "new": None}, "projects": []}, "answers": {}, "done": []}
            reg = {"name": names.old("cli"), "scope": "user", "words": words}
            with mock.patch("runtime_ports.mcp_registrations", return_value={"claude": [reg]}), \
                    mock.patch.object(mn, "ask", return_value=True):
                mn.owners_class(self.j, [], back=False)
            self.assertEqual(self.j["owners"]["mcp_words"], {"claude": None}, words)
            self.assertEqual(self.j["owners"]["mcp_by_hand"], ["claude"], words)
        # back: registered with this release's command, and named
        self.ran.clear()
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=True)
        self.assertEqual(self.ran[0], ["claude", "mcp", "add", names.old("cli"), "--", "cli", "mcp"])
        self.assertTrue(left)

    def test_the_tools_output_is_said_and_never_journalled(self):
        self.ah.fail = "add"
        said = []
        with self.regs(names.old("cli")), mock.patch.object(mn, "ask", return_value=True), \
                mock.patch.object(mn, "say", side_effect=said.append):
            left, _cfg = mn.owners_class(self.j, [], back=False)
        self.assertFalse(any("refused" in x for x in left), left)
        self.assertTrue(any("exit 1" in x for x in left), left)
        self.assertTrue(any("refused" in x for x in said), said)

    def test_a_registration_of_another_scope_is_neither_moved_nor_made(self):
        """A local (per-folder) registration under the old name: the tool's add and remove act on the user's, so it
        is never asked about, and a rollback never makes one at user scope for it."""
        local = {"claude": [{"name": names.old("cli"), "scope": "local", "folder": "/w/a"}]}
        with mock.patch("runtime_ports.mcp_registrations", return_value=local), \
                mock.patch.object(mn, "ask", side_effect=AssertionError("asked")):
            self.assertEqual(mn.owners_class(self.j, [], back=False), ([], []))
        self.assertEqual(self.ran, [])
        self.j["owners"]["mcp"] = ["claude"]
        both = {"claude": [{"name": names.new("cli"), "scope": "local", "folder": "/w/a"}]}
        with mock.patch("runtime_ports.mcp_registrations", return_value=both), \
                mock.patch.object(mn, "ask", side_effect=AssertionError("asked")):
            mn.owners_class(self.j, [], back=True)
        self.assertEqual(self.ran, [])


class ByteForByte(unittest.TestCase):
    """What the migration changes in a file of the owner's comes back byte for byte: line endings, and bytes that
    aren't UTF-8 (such a file is refused instead: nothing could write it back)."""
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "cfg").mkdir()
        # owners_class forward reads the config folder and the checkout's rules files: never the test's own tree
        for p in (mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True),
                  mock.patch.object(mn, "save"),
                  mock.patch.object(mn.hubconf, "config_dir", return_value=self.tmp / "cfg"),
                  mock.patch.object(mn.hubconf, "MAIN", str(self.tmp)),
                  mock.patch.object(mn, "_worktrees", return_value=[]),
                  mock.patch.object(mn, "_commit_config", side_effect=AssertionError("a commit"))):
            p.start()
            self.addCleanup(p.stop)

    def test_a_crlf_user_or_tool_file_round_trips(self):
        f = self.tmp / "settings.json"
        orig = b'{\r\n  "hooks": {"x": "/old/place/bin/hook"},\r\n  "k": 1\r\n}\r\n'
        f.write_bytes(orig)
        self.assertIsNone(mn.rewrite_user_file(f, [("/old/place", "/new/place")]))
        self.assertEqual(f.read_bytes(), orig.replace(b"/old/place", b"/new/place"))
        self.assertIsNone(mn.rewrite_user_file(f, [("/new/place", "/old/place")]))
        self.assertEqual(f.read_bytes(), orig)

    def test_a_crlf_rules_block_and_settings_keep_their_line_endings(self):
        begin, end = names.block(names.current("marker"))
        rules = self.tmp / "CLAUDE.local.md"
        orig = f"mine\r\n{begin}\r\nsee /old/place/x\r\n{end}\r\n".encode()
        rules.write_bytes(orig)
        with mock.patch.object(mn.runtime_ports, "rules_file_names", return_value=["CLAUDE.local.md"]):
            mn._rewrite_rules_blocks(self.tmp, [("/old/place", "/new/place")])
        self.assertEqual(rules.read_bytes(), orig.replace(b"/old/place", b"/new/place"))
        settings = self.tmp / "hub.json"
        settings.write_bytes(b'{\r\n "x": "/old/place"\r\n}\r\n')
        with mock.patch.object(mn, "_settings_file", return_value=settings):
            mn._rewrite_settings({}, [("/old/place", "/new/place")])
        self.assertEqual(settings.read_bytes(), b'{\r\n "x": "/new/place"\r\n}\r\n')

    def test_a_file_that_isnt_utf8_is_unread(self):
        p = self.tmp / "notes.txt"
        p.write_bytes(b"caf\xe9 /old/place/bin\n")
        self.assertIsInstance(mn.inv._read_or_why(p), mn.inv.Unread)
        hits = mn.inv._file_hits(p, "owner's", mn._needles([("/old/place", "/new/place")]))
        self.assertEqual([h.get("unread") for h in hits], [True])
        with self.assertRaises(UnicodeDecodeError):
            mn.inv.read_owned(p)
        self.assertIsNotNone(mn.rewrite_user_file(p, [("/old/place", "/new/place")]))
        self.assertEqual(p.read_bytes(), b"caf\xe9 /old/place/bin\n")

    def test_a_tool_file_not_back_to_its_bytes_is_named_and_kept(self):
        """As the migration left it, turned back: it must hash to what it was before, or it is named and stays in
        the journal (never popped as done)."""
        f = self.tmp / "settings.json"
        f.write_text('{"x": "/h/co2/y"}\n')
        j = {"owners": {"tool_files": {str(f): {"before": mn._sha('{"x": "/h/co/y"}\r\n'),
                                                "after": mn._sha_file(f)}}}}
        left = mn.project_tool_files(j, [("/h/co2", "/h/co")], back=True)
        self.assertTrue(any(str(f) in x for x in left), left)
        self.assertIn(str(f), j["owners"]["tool_files"])

    def test_an_owners_edit_to_a_tool_file_between_a_stop_and_the_resume_is_what_it_goes_back_to(self):
        """The tool file was rewritten and journalled; the run stopped later, and the owner added a key naming an old
        path. The resume rewrites it again: what it had before is now the owner's text, which the rollback puts back
        byte for byte (not named as changed). Its hash after not journalled yet (stopped right after the write) is the
        same."""
        orig = '{"x": "/h/co/y"}\r\n'
        for after in (True, False):
            f = self.tmp / "settings.json"
            f.write_bytes(mn.mp.rewrite(orig, [("/h/co", "/h/co2")]).encode())
            rec = {"before": mn._sha(orig), **({"after": mn._sha_file(f)} if after else {})}
            j = {"plan": {"projects": []}, "owners": {"tool_files": {str(f): rec}}}
            f.write_bytes(b'{"x": "/h/co2/y", "mine": "/h/co/n"}\r\n')
            with mock.patch.object(mn.inv, "tool_files", return_value=[(f, False)]):
                self.assertEqual(mn.project_tool_files(j, [("/h/co", "/h/co2")], back=False), [])
            self.assertEqual(f.read_bytes(), b'{"x": "/h/co2/y", "mine": "/h/co2/n"}\r\n')
            self.assertEqual(mn.project_tool_files(j, [("/h/co2", "/h/co")], back=True), [], after)
            self.assertEqual(f.read_bytes(), b'{"x": "/h/co/y", "mine": "/h/co/n"}\r\n')
            self.assertEqual(j["owners"]["tool_files"], {})

    def test_a_user_file_not_back_to_its_bytes_is_named_and_kept(self):
        f = self.tmp / "settings.json"
        f.write_text('{"x": "/h/co2/y"}\n')
        j = {"plan": {"checkout": {"old": "/h/co", "new": None}, "projects": []}, "answers": {},
             "owners": {"user_settings": {str(f): {"before": mn._sha('{"x": "/h/co/y"}\r\n'),
                                                    "after": mn._sha_file(f)}}}}
        with mock.patch.object(mn.runtime_ports, "settings_files", return_value=[str(f)]), \
                mock.patch.object(mn, "user_update", return_value=False), \
                mock.patch.object(mn, "mcp_moves", return_value=[]), \
                mock.patch.object(mn, "project_tool_files", return_value=[]):
            left, _cfg = mn.owners_class(j, [("/h/co2", "/h/co")], back=True)
        self.assertEqual(f.read_text(), '{"x": "/h/co/y"}\n')
        self.assertTrue(any(str(f) in x for x in left), left)
        self.assertIn(str(f), j["owners"]["user_settings"])

    def test_a_user_file_the_owner_changed_before_the_resume_isnt_held_to_its_first_bytes(self):
        """The update writes more than paths (Codex's trust), so a user-level file the owner changed between a stop and
        the resume can't have its text before made again: marked, and the rollback turns its paths back and says so
        rather than naming it as not back."""
        f = self.tmp / "config.toml"
        f.write_text('x = "/h/co2/y"\n')
        rec = {"before": mn._sha('x = "/h/co/y"\n'), "after": mn._sha_file(f)}
        f.write_text('x = "/h/co2/y"\nmine = "/h/co/n"\n')
        j = {"plan": {"checkout": {"old": "/h/co", "new": None}, "projects": []}, "answers": {},
             "owners": {"user_settings": {str(f): dict(rec)}}}
        with mock.patch.object(mn.runtime_ports, "settings_files", return_value=[str(f)]), \
                mock.patch.object(mn.runtime_ports, "rules_file_names", return_value=[]), \
                mock.patch.object(mn, "user_update", return_value=False), \
                mock.patch.object(mn, "mcp_moves", return_value=[]), \
                mock.patch.object(mn, "project_tool_files", return_value=[]):
            mn.owners_class(j, [("/h/co", "/h/co2")], back=False)
            self.assertTrue(j["owners"]["user_settings"][str(f)].get("changed"))
            left, _cfg = mn.owners_class(j, [("/h/co2", "/h/co")], back=True)
        self.assertEqual(f.read_text(), 'x = "/h/co/y"\nmine = "/h/co/n"\n')
        self.assertEqual((left, j["owners"]["user_settings"]), ([], {}))

    def test_a_resumes_kept_lines_are_named_by_the_rollback(self):
        """Between a stop and the resume the owner added a line naming an old path and one naming a new path: the
        resume rewrites the file, and what the owner had keeps both. The rollback writes that back whole, so the new
        path line stays, and is named."""
        f = self.tmp / "CLAUDE.local.md"
        first = "local\nsee /h/co/docs\n"
        pairs = [("/h/co", "/h/co2")]
        f.write_text(mn.mp.rewrite(first, pairs) + "my own line /h/co/notes\nand /h/co2/new\n")
        j = {"plan": {"projects": [], "checkout": {"old": "/h/co", "new": None}}, "answers": {}, "owners": {},
             "rewrites": {"owner_files": {str(f): first},
                          "owner_written": {str(f): mn._sha(mn.mp.rewrite(first, pairs))}}}
        with mock.patch.object(mn.runtime_ports, "settings_files", return_value=[]), \
                mock.patch.object(mn.runtime_ports, "rules_file_names", return_value=["CLAUDE.local.md"]), \
                mock.patch.object(mn, "mcp_moves", return_value=[]), \
                mock.patch.object(mn, "project_tool_files", return_value=[]):
            mn.owners_class(j, pairs, back=False)
        left = mn.undo_owner_files({"rollback_pairs": [["/h/co", "/h/co2"]], "rewrites": j["rewrites"]})
        self.assertEqual(f.read_text(), first + "my own line /h/co/notes\nand /h/co2/new\n")
        self.assertTrue(any(str(f) in x and "4" in x for x in left), left)


class AppArmor(unittest.TestCase):
    def setUp(self):
        import landlock_mounts as lm
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.sysctl = self.tmp / "restrict"
        self.sysctl.write_text("1\n")
        self.dir = self.tmp / "apparmor.d"
        self.dir.mkdir()
        self.real = self.tmp / "cpython" / "python3.13"
        self.real.parent.mkdir()
        self.real.write_text("")
        self.venv = self.tmp / "venv" / "bin"
        self.venv.mkdir(parents=True)
        (self.venv / "python3").symlink_to(self.real)
        for p in (mock.patch.object(lm, "SYSCTL", self.sysctl), mock.patch.object(lm, "APPARMOR_DIR", self.dir),
                  mock.patch.object(lm, "apparmor_command", return_value="sudo the-command"),
                  mock.patch.object(sys, "platform", "linux")):
            p.start()
            self.addCleanup(p.stop)

    def profile(self, product, py):
        (self.dir / f"{product}-userns").write_text(f'abi <abi/4.0>,\nprofile {product}-userns "{py}" flags=(unconfined) {{\n}}\n')

    def test_a_profile_for_another_interpreter_gives_the_owners_command(self):
        self.profile(names.old("product"), "/elsewhere/python3.12")
        gap = mn.apparmor_gap(str(self.venv / "python3"))
        self.assertIn("sudo the-command", gap)
        self.assertIn(str(self.real), gap, "the realpath, not the venv's link")

    def test_the_same_interpreter_under_either_name_needs_nothing(self):
        for product in names.all("product"):
            with self.subTest(product=product):
                for f in self.dir.iterdir():
                    f.unlink()
                self.profile(product, str(self.real))
                self.assertIsNone(mn.apparmor_gap(str(self.venv / "python3")))

    def test_no_restriction_no_profile_or_not_linux_needs_nothing(self):
        self.assertIsNone(mn.apparmor_gap(str(self.venv / "python3")), "no profile installed: doctor's to say")
        self.profile(names.old("product"), "/elsewhere/python3.12")
        self.sysctl.write_text("0\n")
        self.assertIsNone(mn.apparmor_gap(str(self.venv / "python3")))
        self.sysctl.write_text("1\n")
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertIsNone(mn.apparmor_gap(str(self.venv / "python3")))

    def test_verify_counts_it(self):
        self.profile(names.old("product"), "/elsewhere/python3.12")
        j = {"plan": {"venv": {"old": "/old", "new": str(self.venv.parent)}}, "units": [], "done": ["start"]}
        with mock.patch.object(mn.inv, "scan", return_value=[]), mock.patch.object(mn.inv, "blocking", return_value=[]), \
                mock.patch.object(mn.inv, "unit_files", return_value=[]), mock.patch.object(mn, "Units") as U, \
                mock.patch.object(mn, "say") as say, mock.patch.object(mn, "save"):
            U.return_value.platform.return_value = []
            self.assertEqual(mn.verify(j), mn.FAILED)
        self.assertEqual(j["status"], "verify-failed")
        self.assertTrue(any("sudo the-command" in str(c) for c in say.call_args_list))


class RunLock(Base):
    def test_a_second_run_is_refused_while_one_holds_the_lock(self):
        import fcntl
        f = mn.run_lock_path()
        f.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(f, os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)   # the other run
        p = mock.patch.object(mn, "RUN_FD", None)
        p.start()
        self.addCleanup(p.stop)
        with self.assertRaises(mn.Refuse) as e:
            mn.take_run_lock(None)
        self.assertIn("migrate-names", str(e.exception))
        with mock.patch.object(mn, "terminal_check"), mock.patch.object(mn.mp, "read_journal", return_value=None):
            self.assertEqual(mn.main(["--resume"]), mn.REFUSED)
        fcntl.flock(fd, fcntl.LOCK_UN)
        mine = mn.take_run_lock(None)
        self.addCleanup(os.close, mine)
        self.assertEqual(mn.RUN_FD, mine)

    def test_the_fd_handed_across_the_exec_is_taken_over(self):
        p = mock.patch.object(mn, "RUN_FD", None)
        p.start()
        self.addCleanup(p.stop)
        fd = mn.take_run_lock(None)
        self.addCleanup(os.close, fd)
        mn.RUN_FD = None   # the exec'd process: the fd is open, the journal names it
        self.assertEqual(mn.take_run_lock({"run_fd": fd}), fd)
        # a number that is some other file here is never taken for it
        other = os.open(self.tmp / "other", os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, other)
        mn.RUN_FD = None
        with self.assertRaises(mn.Refuse):
            mn.take_run_lock({"run_fd": other})


class Overrides(Base):
    def test_a_path_override_in_the_environment_is_refused(self):
        plan = {"checkout": {"old": str(self.tmp)}, "venv": {}, "settings": {}}
        with mock.patch("owner_terminal.refusal", return_value=None), \
                mock.patch.object(mn, "sessions_open", return_value=[]), \
                mock.patch.object(mn, "still_running", return_value=[]):
            self.assertEqual(mn.preflight(plan, [], fresh=False), [])
            for key in mn.PATH_OVERRIDES:
                for var in names.env_names(key):
                    with self.subTest(var=var), mock.patch.dict(os.environ, {var: "/elsewhere"}):
                        why = mn.preflight(plan, [], fresh=False)
                        self.assertTrue(any(var in w for w in why), why)


class UserFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_a_rewrite_that_would_make_a_json_key_twice_is_refused(self):
        f = self.tmp / "agent.json"
        text = json.dumps({"projects": {"/h/old-co": {"a": 1}, "/h/new-co": {"a": 2}}, "hooks": "/h/old-co/bin/x"})
        f.write_text(text)
        why = mn.rewrite_user_file(f, [("/h/old-co", "/h/new-co")])
        self.assertIn(str(f), why, "the file is named")
        self.assertNotIn("/h/new-co", why, "never a key of the user's file: the list it goes in is journalled")
        self.assertEqual(f.read_text(), text, "left as it was")

    def test_a_rewrite_that_would_make_a_toml_table_twice_is_refused(self):
        f = self.tmp / "config.toml"
        text = '[projects."/h/old-co"]\ntrust_level = "trusted"\n\n[projects."/h/new-co"]\ntrust_level = "trusted"\n'
        f.write_text(text)
        self.assertTrue(mn.rewrite_user_file(f, [("/h/old-co", "/h/new-co")]))
        self.assertEqual(f.read_text(), text)

    def test_a_file_written_meanwhile_is_read_again(self):
        f = self.tmp / "agent.json"
        f.write_text(json.dumps({"hooks": "/h/old-inst/x"}))
        real = mn._duplicate
        calls = []

        def writer(path, text):
            if not calls:   # the app writes the file while the new text is being made
                path.write_text(json.dumps({"hooks": "/h/old-inst/x", "theirs": 1}))
            calls.append(1)
            return real(path, text)
        with mock.patch.object(mn, "_duplicate", side_effect=writer):
            self.assertIsNone(mn.rewrite_user_file(f, [("/h/old-inst", "/h/new-inst")]))
        self.assertEqual(json.loads(f.read_text()), {"hooks": "/h/new-inst/x", "theirs": 1})

    def owners(self, f, j, pairs, back, answer=True, hub=None, files=None, behind=lambda: []):
        cfg = self.tmp / "config"
        cfg.mkdir(exist_ok=True)
        self.said = []
        hub = hub or (lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
        with mock.patch("runtime_ports.folder_moved", return_value=[]), \
                mock.patch("runtime_ports.user_hooks_behind", side_effect=behind), \
                mock.patch("runtime_ports.settings_files", return_value=[str(x) for x in (files or [f])]), \
                mock.patch("runtime_ports.mcp_registrations", return_value={}), \
                mock.patch.object(mn, "ask", return_value=answer), \
                mock.patch.object(mn, "say", side_effect=self.said.append), \
                mock.patch.object(mn, "_hub", side_effect=hub), mock.patch.object(mn, "save"), \
                mock.patch.object(mn, "_worktrees", return_value=[]), \
                mock.patch.object(hubconf, "config_dir", return_value=cfg), \
                mock.patch.object(hubconf, "MAIN", self.tmp / "co"):
            return mn.owners_class(j, pairs, back=back)

    @staticmethod
    def claude_settings(hub: str) -> str:
        """The platform's worktree hooks as Claude Code's settings hold them: SessionEnd and PreCompact run the same
        command."""
        s = f"{hub}/bin/worktree-memory.sh"
        wt = f"[ -x {s} ] && {s}"
        hooks = {"SessionStart": [{"hooks": [{"type": "command", "command": f"{wt} start || true"}]}],
                 "SessionEnd": [{"hooks": [{"type": "command", "command": f"{wt} end || true"}]}],
                 "PreCompact": [{"hooks": [{"type": "command", "command": f"{wt} end || true"}]}]}
        return json.dumps({"model": "opus", "hooks": hooks}, indent=2) + "\n"

    def plan(self):
        return {"plan": {"checkout": {"old": "/h/agent-hub", "new": "/h/brunna"}, "projects": []},
                "answers": {"checkout": True}, "done": []}

    def test_the_same_hook_command_twice_is_put_back(self):
        old, new = "/h/agent-hub", "/h/brunna"
        f = self.tmp / "settings.json"
        f.write_text(self.claude_settings(old))
        j = self.plan()
        self.owners(f, j, [(old, new)], back=False)
        self.assertEqual(f.read_text(), self.claude_settings(new))
        left, _c = self.owners(f, j, [(new, old)], back=True)
        self.assertEqual(left, [])
        self.assertEqual(f.read_text(), self.claude_settings(old))
        self.assertEqual(j["owners"]["user_settings"], {}, "put back, so out of the journal")

    def test_a_run_stopped_inside_the_update_is_put_back_whole(self):
        """Stopped after --update had changed the file, before its hash after was journalled: the resumed pass keeps the
        first hash, and the rollback turns every new path back, --update's included."""
        old, new = "/h/agent-hub", "/h/brunna"
        f = self.tmp / "settings.json"
        f.write_text(self.claude_settings(old).replace('"model": "opus"', f'"model": "opus",\n  "mk": "{old}/mk"'))
        first = mn._sha_file(f)
        f.write_text(self.claude_settings(new).replace('"model": "opus"', f'"model": "opus",\n  "mk": "{old}/mk"'))
        j = {**self.plan(), "owners": {"user_settings": {str(f): {"before": first}}}}
        self.owners(f, j, [(old, new)], back=False)
        self.assertEqual(j["owners"]["user_settings"][str(f)]["before"], first)
        self.owners(f, j, [(new, old)], back=True)
        self.assertNotIn(new, f.read_text())
        self.assertIn(f"{old}/bin/worktree-memory.sh", f.read_text())

    def test_the_journal_holds_no_text_of_the_users_files(self):
        """Only hashes: a key in the file beside a changed line, or a file --update writes again whole (another
        indent), never reaches the journal."""
        old, new = "/h/agent-hub", "/h/brunna"
        f, cfg = self.tmp / "settings.json", self.tmp / "config.toml"
        f.write_text(json.dumps({"env": {"ANTHROPIC_API_KEY": "sk-ant-SECRET"}, "hooks": f"{old}/bin/x"}, indent=4))
        cfg.write_text('[mcp_servers.x.env]\nAPI_TOKEN = "sk-live-SECRET"\n')

        def update(*a, **k):   # --update: settings.json written again at another indent, a trust table appended
            f.write_text(json.dumps(json.loads(f.read_text()), indent=2) + "\n")
            cfg.write_text(cfg.read_text() + '\n[hooks.state."k"]\ntrusted_hash = "h"\n')
            return subprocess.CompletedProcess(a, 0, "", "")
        j = self.plan()
        self.owners(f, j, [(old, new)], back=False, hub=update, files=[f, cfg])
        self.assertEqual(sorted(j["owners"]["user_settings"]), sorted([str(f), str(cfg)]))
        self.assertNotIn("SECRET", json.dumps(j))

    def test_a_file_changed_since_is_put_back_all_the_same_and_named(self):
        f = self.tmp / "agent.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        j = self.plan()
        self.owners(f, j, [("/h/agent-hub", "/h/brunna")], back=False)
        f.write_text('{"hooks": "/h/brunna/bin/y"}\n')
        left, _cfg = self.owners(f, j, [("/h/brunna", "/h/agent-hub")], back=True)
        self.assertEqual(f.read_text(), '{"hooks": "/h/agent-hub/bin/y"}\n')
        self.assertEqual(left, [])
        named = [x for x in self.said if str(f) in str(x) and str(x).strip() != str(f)]
        self.assertTrue(named, f"the file is named as changed since: {self.said}")

    def codex(self):
        import runtime_codex
        home = self.tmp / "codex"
        home.mkdir()
        p = mock.patch.object(runtime_codex, "codex_home", lambda: home)
        p.start()
        self.addCleanup(p.stop)
        return runtime_codex, home / "hooks.json", home / "config.toml"

    def codex_behind(self, rc, main):
        def behind():
            with mock.patch.object(hubconf, "MAIN", main):
                return [w for w in (*rc.user_refresh(False), rc.user_untrusted()) if w]
        return behind

    def codex_update(self, rc, main, calls=None):
        def run(*a, **k):
            (calls if calls is not None else []).append(a)
            with mock.patch.object(hubconf, "MAIN", main):
                rc.user_refresh(True)
            return subprocess.CompletedProcess(a, 0, "", "")
        return run

    def test_a_run_killed_between_the_hooks_and_their_trust_is_trusted_after_the_resume(self):
        """--update wrote hooks.json, and the run died before config.toml: the resume finds no old path left, and
        runs the update again from the journal (the owner's yes is there)."""
        rc, hooks, cfg = self.codex()
        old, new = self.tmp / "agent-hub", self.tmp / "brunna"
        with mock.patch.object(hubconf, "MAIN", old):
            rc.user_install(True)

        class Killed(BaseException):
            pass

        def killed(*a, **k):
            with mock.patch.object(hubconf, "MAIN", new):
                plan = rc._plan()
            rc._write(hooks, plan[1])
            raise Killed()
        j = {"plan": {"checkout": {"old": str(old), "new": str(new)}, "projects": []}, "answers": {"checkout": True},
             "done": []}
        with self.assertRaises(Killed):
            self.owners(hooks, j, [(str(old), str(new))], back=False, hub=killed, files=[cfg, hooks])
        calls = []
        left, _c = self.owners(hooks, j, [(str(old), str(new))], back=False, hub=self.codex_update(rc, new, calls),
                               files=[cfg, hooks], behind=self.codex_behind(rc, new), answer=False)
        self.assertTrue(calls, "the update ran again")
        self.assertEqual(left, [])
        self.assertEqual(self.codex_behind(rc, new)(), [], "the hooks are current and trusted")
        self.assertTrue(all("after" in r for r in j["owners"]["user_settings"].values()))

    def test_an_update_that_fails_is_said_and_done_again_on_resume(self):
        f = self.tmp / "agent.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        j = self.plan()
        left, _c = self.owners(f, j, [("/h/agent-hub", "/h/brunna")], back=False,
                               hub=lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "refused"))
        self.assertTrue(any("refused" in x for x in left), left)
        self.assertNotIn("after", j["owners"]["user_settings"][str(f)], "not done: a --resume runs it again")

    def test_hooks_left_behind_by_the_rollbacks_update_keep_the_journal(self):
        f = self.tmp / "agent.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        j = self.plan()
        self.owners(f, j, [("/h/agent-hub", "/h/brunna")], back=False)
        left, _c = self.owners(f, j, [("/h/brunna", "/h/agent-hub")], back=True,
                               behind=lambda: ["codex: some hooks aren't trusted"])
        self.assertTrue(left)
        self.assertIn(str(f), j["owners"]["user_settings"], "not done: kept")

    def test_a_file_the_update_stopped_inside_isnt_called_changed_since(self):
        f = self.tmp / "agent.json"
        f.write_text('{"hooks": "/h/brunna/bin/x"}\n')
        j = {**self.plan(), "owners": {"user_settings": {str(f): {"before": "h0"}}}}
        self.owners(f, j, [("/h/brunna", "/h/agent-hub")], back=True)
        said = [str(x) for x in self.said if str(f) in str(x) and str(x).strip() != str(f)]
        self.assertEqual(len(said), 1, self.said)
        self.assertNotEqual(said[0], mn._("  {file} changed since the migration: its paths are turned back all the "
                                          "same", file=str(f)))
        self.assertEqual(f.read_text(), '{"hooks": "/h/agent-hub/bin/x"}\n')

    def test_codex_hooks_not_in_runtime_installed_are_checked_too(self):
        """The migration rewrites every runtime's user files; their hooks' trust is checked wherever they are
        installed, in runtime.installed or not."""
        import runtime_ports
        rc, hooks, cfg = self.codex()
        old, new = self.tmp / "agent-hub", self.tmp / "brunna"
        with mock.patch.object(hubconf, "MAIN", old):
            rc.user_install(True)
        j = {"plan": {"checkout": {"old": str(old), "new": str(new)}, "projects": []}, "answers": {"checkout": True},
             "done": []}
        real = runtime_ports.user_hooks_behind

        def behind():
            with mock.patch.object(hubconf, "MAIN", new), \
                    mock.patch.object(runtime_ports, "installed", return_value=["claude"]), \
                    mock.patch("runtime_claude.user_refresh", return_value=[]):
                return real()
        left, _c = self.owners(hooks, j, [(str(old), str(new))], back=False, files=[cfg, hooks], behind=behind)
        self.assertTrue(any("codex" in x for x in left), left)
        self.assertFalse(all("after" in r for r in j["owners"]["user_settings"].values()), "not done")

    def test_codex_trusts_its_hooks_again_after_the_rollback(self):
        """Codex trusts a hook by a hash of its command: after the paths are turned back, the rollback's --update (from
        the old checkout) makes the trust again."""
        import runtime_codex
        home = self.tmp / "codex"
        home.mkdir()
        old, new = self.tmp / "agent-hub", self.tmp / "brunna"
        hooks, cfg = home / "hooks.json", home / "config.toml"

        def update(main):
            def run(*a, **k):
                with mock.patch.object(hubconf, "MAIN", main):
                    runtime_codex.user_refresh(True)
                return subprocess.CompletedProcess(a, 0, "", "")
            return run
        with mock.patch.object(runtime_codex, "codex_home", lambda: home):
            with mock.patch.object(hubconf, "MAIN", old):
                runtime_codex.user_install(True)
            j = {"plan": {"checkout": {"old": str(old), "new": str(new)}, "projects": []}, "answers": {"checkout": True},
                 "done": []}
            self.owners(hooks, j, [(str(old), str(new))], back=False, hub=update(new), files=[cfg, hooks])
            self.assertIn(str(new), hooks.read_text())
            self.owners(hooks, j, [(str(new), str(old))], back=True, hub=update(old), files=[cfg, hooks])
            self.assertNotIn(str(new), hooks.read_text())
            with mock.patch.object(hubconf, "MAIN", old):
                plan = runtime_codex._plan()
        self.assertEqual(plan[0], plan[1], "the hooks are this checkout's")
        self.assertEqual(plan[2], plan[3], "and every one of them trusted")

    def test_a_no_to_the_per_folder_entries_holds_in_the_settings_rewrite(self):
        """The per-folder entries are their own question: its no isn't overridden by the user settings' yes."""
        f = self.tmp / "agent.json"
        co_old, co_new, inst_old, inst_new = "/h/co", "/h/co2", "/h/.inst", "/h/.inst2"
        f.write_text(json.dumps({"projects": {co_old: {}}, "hooks": inst_old + "/bin/x"}))
        cfg = self.tmp / "config"
        cfg.mkdir()
        j = {"plan": {"checkout": {"old": co_old, "new": co_new}, "projects": []}, "answers": {"checkout": True},
             "done": []}
        answers = iter([False, True])   # "move them?" no, "update them?" yes
        pending = [{"runtime": "x", "file": str(f), "from": co_old, "to": co_new}]
        with mock.patch("runtime_ports.folder_moved", return_value=pending), \
                mock.patch("runtime_ports.settings_files", return_value=[str(f)]), \
                mock.patch("runtime_ports.mcp_registrations", return_value={}), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch.object(mn, "ask", side_effect=lambda q: next(answers)), \
                mock.patch.object(mn, "say"), mock.patch.object(mn, "save"), \
                mock.patch.object(mn, "_hub", return_value=subprocess.CompletedProcess([], 0, "", "")), \
                mock.patch.object(mn, "_worktrees", return_value=[]), \
                mock.patch.object(hubconf, "config_dir", return_value=cfg), \
                mock.patch.object(hubconf, "MAIN", self.tmp / "co2"):
            left, _cfg = mn.owners_class(j, [(co_old, co_new), (inst_old, inst_new)], back=False)
        doc = json.loads(f.read_text())
        self.assertEqual(list(doc["projects"]), [co_old], "the checkout's entry stays: the owner said no")
        self.assertEqual(doc["hooks"], inst_new + "/bin/x", "the rest is rewritten")
        self.assertEqual(len(left), 1, "the per-folder entries are said to be left")


class Render(Base):
    def render(self, projects, changed):
        hub_calls = []
        ran = []
        with mock.patch.object(mn, "take_lock", return_value=0), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "save"), mock.patch.object(mn, "_rewrite_settings"), \
                mock.patch.object(mn, "_commit_config"), mock.patch.object(mn, "_git_configs"), \
                mock.patch.object(mn, "repoint_links", return_value=[]), \
                mock.patch.object(mn, "_settings_file", return_value=self.tmp / "brunna.json"), \
                mock.patch.object(mn, "owners_class",
                                  side_effect=lambda *a: hub_calls.append(("owners",)) or ([], changed)), \
                mock.patch.object(mn, "_hub", side_effect=lambda *a, **k: hub_calls.append(a)
                                  or subprocess.CompletedProcess(a, 0, "", "")), \
                mock.patch.object(mn.subprocess, "run", side_effect=lambda argv, **k: ran.append(argv)
                                  or subprocess.CompletedProcess(argv, 0, "", "")):
            mn.do_render({"plan": {"projects": projects}, "done": [], "answers": {}})
        return hub_calls, ran

    def test_a_config_file_the_owner_changed_is_rendered_again_before_the_start(self):
        calls, _ran = self.render([], ["services.tsv"])
        self.assertEqual(calls[calls.index(("owners",)) + 1:], [("config", "apply")])
        calls, _ran = self.render([], [])
        self.assertEqual(calls[-1], ("owners",), "nothing changed: nothing rendered again")

    def test_a_sandboxed_projects_repo_is_never_run_in_as_the_owner(self):
        ws = self.tmp / "ws"
        ws.mkdir()
        block = names.block(names.old("marker"))
        (ws / "CLAUDE.local.md").write_text(f"mine: /h/.old\n{block[0]}\nsee /h/.old/config\n{block[1]}\n")
        with mock.patch.object(mn.mp, "pairs", return_value=[("/h/.old", "/h/.new")]):
            _calls, ran = self.render([{"name": "beta", "workspace": str(ws), "sandboxed": True},
                                       {"name": "alpha", "workspace": str(self.tmp), "sandboxed": False}], [])
        synced = [argv[1] for argv in ran if str(argv[0]).endswith("sync-local-setup.sh")]
        self.assertEqual(synced, [str(self.tmp)], "only the project that isn't sandboxed")
        self.assertEqual((ws / "CLAUDE.local.md").read_text(),
                         f"mine: /h/.old\n{block[0]}\nsee /h/.new/config\n{block[1]}\n",
                         "the platform's block rewritten as text; the owner's line is the owner's question")


class FirstStopRefused(Base):
    def test_a_unit_that_doesnt_start_again_keeps_the_migration_open(self):
        """The first stop refused (something still runs) and a unit it stopped doesn't start again: said, and the
        journal isn't closed as rolled back while the unit is down; --rollback starts it."""
        j = {"status": "running", "plan": {"checkout": {"old": "/h/co"}}, "done": [], "answers": {},
             "units": ["local.alpha.web"]}
        mp.write_atomic(mp.journal_path(), json.dumps(j))
        units = mock.Mock(start=lambda label: "exit 5", _files=lambda label: ["x.service"])
        said = []
        with mock.patch.object(mn, "do_stop", side_effect=mn.Refuse("still running")), \
                mock.patch.object(mn, "Units", return_value=units), mock.patch.object(mn, "begin"), \
                mock.patch.object(mn, "release"), mock.patch.object(mn, "say", side_effect=said.append), \
                self.assertRaises(mn.Refuse) as e:
            mn.run_steps(j)
        self.assertIn("local.alpha.web", str(e.exception))
        self.assertNotEqual(mp.read_journal().get("status"), "rolled-back")
        self.assertTrue(any("exit 5" in x for x in said), said)


class RenderBack(Base):
    def test_a_sync_local_setup_that_fails_in_the_render_back_is_left(self):
        """Back, an unsandboxed project's setup that couldn't be rendered again may still name the new paths (its
        tool settings, its rules block): on the list of what the rollback left, never only said."""
        j = {"plan": {"projects": [{"name": "alpha", "workspace": str(self.tmp)}]}, "done": [], "answers": {},
             "rollback_pairs": [["/h/co", "/h/co2"]], "rollback_left": ["earlier"]}
        with mock.patch.object(mn, "take_lock", return_value=0), mock.patch.object(mn, "say"), \
                mock.patch.object(mn, "save"), mock.patch.object(mn, "_render"), \
                mock.patch.object(mn, "_git_configs"), mock.patch.object(mn, "repoint_links", return_value=[]), \
                mock.patch.object(mn, "owners_class", return_value=([], [])), \
                mock.patch.object(mn.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], 1, "", "no disk")):
            mn.do_render(j, back=True)
        self.assertEqual(j["left"][0], "earlier")
        self.assertTrue(len(j["left"]) == 2 and "alpha" in j["left"][1] and "1" in j["left"][1], j["left"])
        self.assertNotIn("no disk", json.dumps(j), "its output is said, never journalled")


class WorktreePointers(unittest.TestCase):
    def test_both_pointers_follow_whatever_git_repair_left(self):
        """A git that still reaches the old path through its link (Linux's) leaves the pointers: they are written."""
        tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        old, new = tmp / "co", tmp / "co2"
        admin = new / ".git" / "worktrees" / "side"
        admin.mkdir(parents=True)
        (new / ".worktrees" / "side").mkdir(parents=True)
        (admin / "gitdir").write_text(f"{old}/.worktrees/side/.git\n")
        (new / ".worktrees" / "side" / ".git").write_text(f"gitdir: {old}/.git/worktrees/side\n")
        outside = tmp / "elsewhere"
        outside.mkdir()
        admin2 = new / ".git" / "worktrees" / "out"
        admin2.mkdir()
        (admin2 / "gitdir").write_text(f"{outside}/.git\n")
        (outside / ".git").write_text(f"gitdir: {old}/.git/worktrees/out\n")
        mn._point_worktrees(str(new), str(old), str(new))
        self.assertEqual((admin / "gitdir").read_text(), f"{new}/.worktrees/side/.git\n")
        self.assertEqual((new / ".worktrees" / "side" / ".git").read_text(), f"gitdir: {new}/.git/worktrees/side\n")
        self.assertEqual((admin2 / "gitdir").read_text(), f"{outside}/.git\n", "a worktree outside keeps its path")
        self.assertEqual((outside / ".git").read_text(), f"gitdir: {new}/.git/worktrees/out\n")


class ServiceManagerMissing(unittest.TestCase):
    """The service manager's command missing or hanging: never a crash, and the preflight spares nothing."""
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "units").mkdir()
        (self.tmp / "state").mkdir()
        (self.tmp / "units" / "local.alpha.web.plist").write_text("x")
        (self.tmp / "units" / "local.alpha.web.service").write_text("x")
        (self.tmp / "state" / "service-units.json").write_text('{"local.alpha.web": {}}')
        for p in (mock.patch.object(mn.inv, "unit_folder", return_value=self.tmp / "units"),
                  mock.patch.object(hubconf, "home_is_the_accounts", return_value=True),
                  mock.patch.object(hubconf, "STATE", self.tmp / "state")):
            p.start()
            self.addCleanup(p.stop)

    def test_a_missing_or_hanging_command_spares_nothing(self):
        for err in (FileNotFoundError(2, "No such file", "launchctl"), subprocess.TimeoutExpired(["launchctl"], 1)):
            for kind in ("launchd", "systemd"):
                u = mn.Units()
                u.kind = kind
                with mock.patch.object(mn.subprocess, "run", side_effect=err):
                    self.assertEqual(u._run("launchctl", "print", "x").returncode, -1)
                    self.assertEqual(u.pids(), set(), (kind, err))

    def run_hanging(self, verbs):
        cmds = []

        def run(cmd, **kw):
            cmds.append(cmd)
            if any(v in cmd for v in verbs):
                raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return cmds, mock.patch.object(mn.subprocess, "run", side_effect=run)

    def test_a_manager_that_doesnt_answer_at_the_first_stop_is_no_owners_stop(self):
        """launchctl print / systemctl show hanging: never read as "not loaded" (every unit the owner's stopped one,
        none stopped, none started again): refused before units_off is journalled."""
        for kind, verb in (("launchd", "print"), ("systemd", "show")):
            u = mn.Units()
            u.kind = kind
            j = {"plan": {}, "done": []}
            cmds, run = self.run_hanging([verb])
            with run, mock.patch.object(mn, "Units", return_value=u), \
                    mock.patch.object(u, "watchdog", return_value=set()), \
                    mock.patch.object(u, "platform", return_value=["local.alpha.web"]), \
                    mock.patch.object(mn, "write_mark"), mock.patch.object(mn, "take_lock"), \
                    mock.patch.object(mn, "save"), mock.patch.object(mn, "say"), \
                    mock.patch.object(mn, "still_running", return_value=[]), self.assertRaises(mn.Refuse):
                mn.do_stop(j)
            self.assertNotIn("units_off", j, kind)
            self.assertFalse([c for c in cmds if "disable" in c or "bootout" in c or "stop" in c], kind)
            # and a unit it can't say runs is never counted as running
            with run, mock.patch.object(mn, "Units", return_value=u), \
                    mock.patch.object(u, "platform", return_value=["local.alpha.web"]):
                self.assertEqual([x for x, _w in mn.units_not_running({"units_off": []})], ["local.alpha.web"], kind)

    def test_a_stop_the_manager_doesnt_answer_is_refused(self):
        for kind, verb in (("launchd", "bootout"), ("launchd", "disable"), ("systemd", "stop"),
                           ("systemd", "disable")):
            u = mn.Units()
            u.kind = kind
            _cmds, run = self.run_hanging([verb])
            with run, self.assertRaises(mn.Refuse, msg=(kind, verb)):
                u.stop("local.alpha.web")

    def test_a_file_that_cant_be_read_isnt_a_crash_of_the_rewrite(self):
        f = self.tmp / "settings.json"
        f.write_text("{}")
        with mock.patch.object(pathlib.Path, "read_bytes", side_effect=PermissionError(13, "Permission denied")):
            why = mn.rewrite_user_file(f, [("/a", "/b")])
        self.assertIn(str(f), why)


if __name__ == "__main__":
    unittest.main()
