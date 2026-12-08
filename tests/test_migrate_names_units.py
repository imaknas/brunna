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
sys.path.insert(0, str(ROOT / "tests"))
import hubconf  # noqa: E402
import migrate_guard  # noqa: E402
import migrate_names as mn  # noqa: E402
import migrate_paths as mp  # noqa: E402
import names  # noqa: E402

UID = os.getuid()
_MODULE: dict = {}


def setUpModule():
    """Every test here runs the migration in process: the config folder and the checkout are a temporary folder's
    unless a test pins its own, and the guard fails a test that writes into this tree or runs git, commit-hub-files.sh
    or sync-local-setup.sh on it (a test that reached the real checkout rewrote it once)."""
    tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
    (tmp / "config").mkdir()
    (tmp / "checkout").mkdir()
    pins = [mock.patch.object(hubconf, "config_dir", return_value=tmp / "config"),
            mock.patch.object(hubconf, "MAIN", tmp / "checkout")]
    for p in pins:
        p.start()
    _MODULE.update(tmp=tmp, pins=pins)
    migrate_guard.on()


def tearDownModule():
    hits = migrate_guard.off()
    for p in reversed(_MODULE.get("pins") or []):
        p.stop()
    shutil.rmtree(_MODULE.get("tmp") or "/nonexistent", ignore_errors=True)
    if hits:
        raise AssertionError(f"tests reached the worktree: {hits[:5]}")


def reg(name: str) -> dict:
    """A user-scope MCP registration as the platform makes it: the CLI's wrapper under that name, then mcp."""
    return {"name": name, "scope": "user", "words": [str(pathlib.Path.home() / ".local" / "bin" / name), "mcp"]}



def ev(regs: dict) -> dict:
    """{runtime: list | why it can't be read} as the migration's reader returns it: (records, unreadable)."""
    return {rt: (got, []) if isinstance(got, list) else ([], [{"file": None, "why": got, "scope": "user"}])
            for rt, got in regs.items()}


def regs_patch(return_value=None, side_effect=None):
    """The migration's MCP reader patched with what a test gives in the old shape (ev)."""
    def read(folders=()):
        if isinstance(side_effect, BaseException):
            raise side_effect
        return ev(side_effect(folders) if side_effect is not None else return_value)
    return mock.patch("runtime_ports.mcp_registrations_everywhere", side_effect=read)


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
                mock.patch.object(mn, "mcp_moves", return_value=(["claude"], {})), \
                regs_patch(
                                  return_value={"claude": [reg(names.old("cli"))]}), \
                mock.patch.object(mn, "mcp_register_again", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            mn.owners_class(self.j(), [(self.o, self.n)], False)
        self.assertTrue(self.saved()["owners"]["mcp"])

    def test_the_mcp_move_checks_the_record_whole_before_moving_it(self):
        """A registration with a variable (or a key it would lose) that got past the preflight: left, never moved
        (the env would be lost), whatever its words."""
        cfg = self.tmp / "cfg"
        cfg.mkdir()
        for extra in ({"env": True, "env_values": ["s3cret"]}, {"other_keys": ["enabled"]}, {"plain": False}):
            mn.say.reset_mock()
            # stopped at the registration step, as the other steps' tests are: nothing after it runs (the owner's files
            # step walks the config folder and the checkout's rules files, pinned here too)
            with mock.patch.object(mn.runtime_ports, "folder_moved", return_value=[]), \
                    mock.patch.object(mn.runtime_ports, "settings_files", return_value=[]), \
                    mock.patch.object(hubconf, "config_dir", return_value=cfg), \
                    mock.patch.object(hubconf, "MAIN", self.o), \
                    mock.patch.object(mn.inv, "tool_files", return_value=[]), \
                    mock.patch.object(mn, "mcp_moves", return_value=(["claude"], {})), \
                    regs_patch(
                                      return_value={"claude": [{**reg(names.old("cli")), **extra}]}), \
                    mock.patch.object(mn, "mcp_register_again", side_effect=KeyboardInterrupt) as again, \
                    self.assertRaises(KeyboardInterrupt):
                mn.owners_class(self.j(), [(self.o, self.n)], False)
            again.assert_called_once()
            self.assertEqual(again.call_args[0][0], [], extra)
            said = " ".join(str(c) for c in mn.say.call_args_list)
            self.assertIn(mn._("{tool}: the MCP server registered as {name} isn't the platform's own registration (its "
                               "command, environment or folder differ); remove it first, then register the platform's "
                               "own with {cli} init --register-mcp", tool="claude", name=names.old("cli"),
                               cli=names.current("cli")), said, extra)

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

    def test_a_render_back_refused_says_the_platform_is_stopped_and_how_to_go_on(self):
        """After the moves are undone (the old checkout's code), a render back that refuses: the platform stays
        stopped, and the rollback's own command, by its full path, is what to run again."""
        self.journal(rollback="paths-undone", done=["stop"])
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "write_mark"), \
                mock.patch.object(mn, "do_render", side_effect=mn.Refuse("init refused")), \
                self.assertRaises(mn.Refuse) as cm:
            mn.cmd_rollback()
        self.assertIn("init refused", str(cm.exception))
        self.assertIn("stays stopped", str(cm.exception))
        self.assertIn(mn.rollback_cmd(mp.read_journal()) + " again", str(cm.exception))

    def test_a_resumes_stop_refused_says_the_platform_is_stopped_and_how_to_go_on(self):
        """A resume whose process is gone stops again first; refused there, it says so with both ways on."""
        self.journal(done=["stop", "repos"])
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "holds_lock", return_value=False), \
                mock.patch.object(mn, "sessions_open", return_value=[]), \
                mock.patch.object(mn, "do_stop", side_effect=mn.Refuse("pid 7 works in /x")), \
                self.assertRaises(mn.Refuse) as cm:
            mn.cmd_resume()
        msg = str(cm.exception)
        self.assertIn("pid 7 works in /x", msg)
        self.assertIn("stays stopped (step stop not done)", msg)
        self.assertIn("migrate-names --resume", msg)
        self.assertIn("migrate-names --rollback", msg)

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

    def test_a_file_the_first_pass_left_and_the_look_again_put_back_isnt_left(self):
        """The rollback's first pass couldn't put a file back; the look again in the same run did: rolled back, the
        first pass's reason not carried. A project whose setup couldn't be rendered, which the look can't find again,
        is."""
        self.journal(rollback="paths-undone", plan={"checkout": {"old": "/h/co"}, "bus": {}})

        def render(j, back):
            j["left"] = ["settings.json: not put back"]
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "do_render", side_effect=render), \
                mock.patch.object(mn, "do_start"), mock.patch.object(mn, "leftovers", return_value=[]), \
                mock.patch.object(hubconf, "migrated_stamp", return_value=self.tmp / "stamp"):
            self.assertEqual(mn.cmd_rollback(), mn.OK)
        self.assertEqual(mp.read_journal()["status"], "rolled-back")
        self.journal(rollback="paths-undone", plan={"checkout": {"old": "/h/co"}, "bus": {}})

        def render2(j, back):
            j["left"] = ["sync-local-setup alpha: exit 1"]
            j["sync_failed"] = ["sync-local-setup alpha: exit 1"]
        with mock.patch.object(mn, "say"), mock.patch.object(mn, "do_render", side_effect=render2), \
                mock.patch.object(mn, "do_start"), mock.patch.object(mn, "leftovers", return_value=[]), \
                mock.patch.object(hubconf, "migrated_stamp", return_value=self.tmp / "stamp"):
            self.assertEqual(mn.cmd_rollback(), mn.FAILED)
        self.assertEqual(mp.read_journal()["left"], ["sync-local-setup alpha: exit 1"])

    def test_what_was_left_is_never_called_rolled_back(self):
        self.journal(rollback="paths-undone", rollback_left=["/h/co/CLAUDE.local.md"],
                     plan={"checkout": {"old": "/h/co"}, "bus": {}})

        def render(j, back):
            j["left"] = list(dict.fromkeys([*(j.get("rollback_left") or []), "settings.json: not put back"]))
        said = []
        # the look again finds both still there (it is what decides: a reason of the first pass it finds put right
        # isn't kept, test below)
        with mock.patch.object(mn, "say", side_effect=said.append), \
                mock.patch.object(mn, "do_render", side_effect=render), mock.patch.object(mn, "do_start"), \
                mock.patch.object(mn, "leftovers", return_value=["/h/co/CLAUDE.local.md: not put back",
                                                                  "settings.json: not put back"]), \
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

    def recheck(self, j, moved=lambda n, o, errors: None, files=()):
        units = mock.Mock(platform=lambda: [])
        with mock.patch("runtime_ports.settings_files", return_value=list(files)), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch("runtime_ports.folder_moved", side_effect=moved), \
                mock.patch.object(mn, "mcp_moves", return_value=([], {})), mock.patch.object(mn, "Units", return_value=units), \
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


class WorktreeLinks(Base):
    def test_a_worktrees_tool_link_is_repointed_journalled_and_turned_back(self):
        """worktree-memory.sh's link in a linked worktree's .claude to the main checkout's settings file names the old
        checkout's path: the render points it at the new one (journalled first, with the target it had), the rollback's
        render back again; the inventory sees it, so --verify never passes over one left dangling."""
        old, new = self.tmp / "co-old", self.tmp / "co-new"
        top = old / ".claude" / "worktrees" / "w"
        (top / ".claude").mkdir(parents=True)
        (old / ".claude" / "settings.local.json").write_text("{}\n")
        admin = old / ".git" / "worktrees" / "w"
        admin.mkdir(parents=True)
        (admin / "gitdir").write_text(f"{top}/.git\n")
        link = top / ".claude" / "settings.local.json"
        link.symlink_to(old / ".claude" / "settings.local.json")
        j = {"plan": {"checkout": {"old": str(old), "new": str(new)}, "projects": []}}
        with mock.patch.object(hubconf, "MAIN", old):
            hits = mn.inv._worktree_tool_links(top, mn._needles([(str(old), str(new))]))
            self.assertEqual([h["where"] for h in hits], [str(link)])
            self.assertEqual(mn.repoint_links(j, [(str(old), str(new))]), [str(link)])
            self.assertEqual(os.readlink(link), str(new / ".claude" / "settings.local.json"))
            self.assertEqual(mp.read_journal()["links"], {str(link): str(old / ".claude" / "settings.local.json")})
            mn.repoint_links(j, [(str(new), str(old))])
        self.assertEqual(os.readlink(link), str(old / ".claude" / "settings.local.json"))


class Guard(unittest.TestCase):
    def test_a_write_or_a_git_run_in_this_tree_is_refused_before_it_happens(self):
        """The module's guard (setUpModule): a write into this tree, a commit run on it, or sync-local-setup.sh
        aimed at it fails the test and never happens; this tree's .state and a temporary folder are written freely."""
        probe = ROOT / "bin" / "guard-probe.txt"
        with self.assertRaises(migrate_guard.TreeWrite):
            probe.write_text("x")
        self.assertFalse(probe.exists())
        with self.assertRaises(migrate_guard.TreeWrite):
            subprocess.run(["git", "-C", str(ROOT), "commit", "--allow-empty", "-m", "x"], capture_output=True)
        with self.assertRaises(migrate_guard.TreeWrite):
            subprocess.run([str(ROOT / "bin" / "sync-local-setup.sh"), str(ROOT)], capture_output=True)
        migrate_guard._state["hits"].clear()   # these three were this test's own
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "x").write_text("x")
        subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True)   # a read: not refused
        self.assertEqual(migrate_guard._state["hits"], [])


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
        self.cfg = self.tmp / "cfg"
        self.cfg.mkdir()
        self.regs = {}
        for p in (mock.patch.object(mn.inv, "tool_files", return_value=[]),   # no project's tool folder, unless said
                  mock.patch.object(hubconf, "config_dir", return_value=self.cfg),
                  mock.patch.object(hubconf, "MAIN", self.tmp / "co"),
                  mock.patch.object(mn, "_worktrees", return_value=[]),
                  regs_patch(side_effect=lambda folders=(): self.regs)):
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

    def preflight(self, files, behind=(), blocking=()):
        plan = {"checkout": {"old": "/h/agent-hub", "new": "/h/brunna"}, "settings": {}, "venv": {}}
        with mock.patch.object(mn.owner_terminal, "refusal", return_value=None), \
                mock.patch.object(mn, "_git", return_value=subprocess.CompletedProcess([], 0, "main\n", "")), \
                mock.patch.object(mn.inv, "moving", return_value=[("checkout", "/h/agent-hub", "/h/brunna")]), \
                mock.patch.object(mn.inv, "blocking", return_value=list(blocking)), \
                mock.patch.object(mn, "checkout_entry_errors", return_value=[]), \
                mock.patch.object(mn, "sessions_open", return_value=[]), \
                mock.patch.object(mn, "still_running", return_value=[]), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=list(behind)), \
                mock.patch("runtime_ports.settings_files", return_value=[str(f) for f in files]):
            return mn.preflight(plan, [], fresh=True)

    def test_a_file_of_someone_elses_at_the_old_commands_place_refuses(self):
        """The forward render removes the old command's wrapper from ~/.local/bin: only install-cli's own (the
        contract, 6). Anything else there, a link too, is refused by name before anything moves."""
        w = pathlib.Path.home() / ".local" / "bin" / names.old("cli")
        w.parent.mkdir(parents=True)
        w.write_text('#!/bin/sh\n# the CLI (written by agenthub install-cli)\n'
                     'exec "/h/agent-hub/bin/py" "/h/agent-hub/bin/agenthub" "$@"\n')
        self.assertEqual(mn.old_wrappers()[:1], [w])
        self.assertFalse([x for x in self.preflight([]) if str(w) in x])
        for other in ("#!/bin/sh\necho mine\n", None):
            w.unlink()
            if other is None:
                w.symlink_to(self.tmp / "elsewhere")
            else:
                w.write_text(other)
            self.assertTrue([x for x in self.preflight([]) if str(w) in x], other)
            self.assertNotIn(w, mn.old_wrappers())

    def test_a_migration_left_rolled_back_except_refuses_a_new_one(self):
        """Its leftovers are still journalled with their copies: refused (the dry run says so too) until --verify
        turns it into rolled-back."""
        mp.write_atomic(mp.journal_path(), json.dumps({"status": "rolled-back-except", "files": {}}))
        self.assertTrue([x for x in self.preflight([]) if "--verify" in x])
        mp.write_atomic(mp.journal_path(), json.dumps({"status": "rolled-back"}))
        self.assertFalse([x for x in self.preflight([]) if "--verify" in x])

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

    def test_a_linked_user_owner_or_tool_file_refuses_by_name(self):
        """A file the platform doesn't own that is a link isn't written through (nor replaced by a copy of what it
        names): the preflight names each one."""
        target = self.tmp / "dotfiles"
        target.mkdir()
        for n in ("settings.json", "services.tsv", "tool.json"):
            (target / n).write_text("{}\n")
        user, owner, tool = self.tmp / "settings.json", self.cfg / "services.tsv", self.tmp / "tool.json"
        for link, n in ((user, "settings.json"), (owner, "services.tsv"), (tool, "tool.json")):
            link.symlink_to(target / n)
        folder = self.tmp / "ws-claude"
        folder.symlink_to(target)
        with mock.patch.object(mn.inv, "tool_files", return_value=[(tool, False), (folder, False)]):
            why = self.preflight([user])
        for f in (user, owner, tool, folder):
            self.assertTrue(any(str(f) in w and "link" in w for w in why), (f, why))
        self.assertTrue(any(str(folder) in w and "folder" in w for w in why), why)

    def test_an_owners_file_that_isnt_utf8_refuses_by_name_only_when_it_names_an_old_path(self):
        """Found in the config folder by itself (the contract, 5): one naming an old path, as UTF-8 or UTF-16 bytes,
        is refused (it couldn't be checked or turned back); one naming none (a .DS_Store) isn't the migration's."""
        f = self.cfg / "notes.md"
        f.write_bytes(b"caf\xe9\n")
        self.assertFalse([w for w in self.preflight([]) if str(f) in w])
        for data in (b"caf\xe9 /h/agent-hub/bin\n", "\ufeffsee /h/agent-hub/bin\n".encode("utf-16-le"),
                     "see /h/agent-hub/bin\n".encode("utf-16-be")):
            f.write_bytes(data)
            why = self.preflight([])
            self.assertTrue(any(str(f) in w and "UTF-8" in w for w in why), (data, why))
        # UTF-8 with a NUL in it is text: read, and found naming the old path like any other
        f.write_bytes(b"a\0b /h/agent-hub/bin\n")
        self.assertFalse([w for w in self.preflight([]) if str(f) in w and "UTF-8" in w])
        self.assertIsInstance(mn.inv._read_or_why(f), str)

    def test_an_mcp_registration_that_isnt_the_platforms_own_refuses_by_name(self):
        """The old name registered with a token of its own: refused by tool and name, the token said nowhere (and no
        journal begun to hold it). The platform's own form passes."""
        wrapper = str(pathlib.Path.home() / ".local" / "bin" / names.old("cli"))
        self.regs = {"claude": [{"name": names.old("cli"), "scope": "user",
                                 "words": [wrapper, "mcp", "--token", "sk-SECRET123"]}]}
        why = self.preflight([])
        mine = [w for w in why if names.old("cli") in w and "claude" in w and "MCP" in w]
        self.assertEqual(len(mine), 1, why)
        self.assertFalse(any("SECRET" in w for w in why), why)
        self.assertFalse(mp.journal_path().exists())
        self.regs = {"claude": [{"name": names.old("cli"), "scope": "user", "words": [wrapper, "mcp"]}]}
        self.assertFalse([w for w in self.preflight([]) if "MCP" in w])
        self.regs = {"claude": [{"name": names.old("cli"), "scope": "user", "words": [wrapper, "mcp"],
                                 "env_values": {"K": "v"}}]}
        self.assertTrue([w for w in self.preflight([]) if "MCP" in w])
        # what the adapters drop from words: any variable, a key they don't read, words not exactly the command's
        for extra in ({"env": True}, {"other_keys": ["enabled"]}, {"other_keys": ["env_vars"]}, {"plain": False}):
            self.regs = {"codex": [{"name": names.old("cli"), "scope": "user", "words": [wrapper, "mcp"], **extra}]}
            self.assertTrue([w for w in self.preflight([]) if "MCP" in w], extra)
        # the old name in any scope: a folder's own registration isn't moved, so it is refused too
        self.regs = {"claude": [{"name": names.old("cli"), "scope": "local", "folder": "/w/alpha",
                                 "words": [wrapper, "mcp"]}]}
        self.assertTrue([w for w in self.preflight([]) if "MCP" in w and "/w/alpha" in w])

    def test_registrations_that_cant_be_read_refuse_by_runtime(self):
        """One file a runtime can't read hides all of its registrations, the user's too: refused, by runtime and file,
        never passed over."""
        self.regs = {"claude": "cannot read /w/alpha/.mcp.json: not a JSON object", "codex": []}
        why = self.preflight([])
        self.assertTrue([w for w in why if w.startswith("claude") and "/w/alpha/.mcp.json" in w], why)
        with regs_patch(side_effect=OSError("boom")):
            self.assertTrue([w for w in self.preflight([]) if "MCP" in w and "boom" in w])

    def test_a_profiles_registration_and_a_folders_unreadable_config_refuse_by_name(self):
        """Codex: the old name in a profile is refused naming the profile (never a folder); a trusted folder's config
        that can't be read is refused naming its file, while the user's own is read."""
        regs = {"codex": ([{"name": names.old("cli"), "scope": "profile", "folder": None, "profile": "work",
                            "words": ["x"]}],
                          [{"file": "/w/t/.codex/config.toml", "why": "cannot read /w/t/.codex/config.toml: bad",
                            "scope": "project"}])}
        with mock.patch("runtime_ports.mcp_registrations_everywhere", return_value=regs):
            why = self.preflight([])
        self.assertTrue([w for w in why if w.startswith("codex") and "work" in w and "profile" in w], why)
        self.assertTrue([w for w in why if w.startswith("codex") and "/w/t/.codex/config.toml" in w], why)
        # the inventory's unknown hit for the same file (it blocks --verify): said once, by the line above
        seen = {"cls": "unknown", "where": "/w/t/.codex/config.toml", "what": "codex: can't be read", "mcp": True}
        with mock.patch("runtime_ports.mcp_registrations_everywhere", return_value=regs):
            why = self.preflight([], blocking=[seen])
        self.assertEqual(len([w for w in why if "/w/t/.codex/config.toml" in w]), 1, why)

    def test_the_folders_above_the_checkout_and_workspaces_are_read_up_to_home(self):
        home = pathlib.Path.home()
        plan = {"checkout": {"old": str(home / "agent-hub")},
                "projects": [{"workspace": str(home / "workspace" / "alpha")}, {"workspace": "/srv/beta"}]}
        got = mn.mcp_folders(plan)
        for f in (home / "agent-hub", home, home / "workspace", home / "workspace" / "alpha", pathlib.Path("/srv/beta")):
            self.assertIn(str(f), got)
        self.assertNotIn(str(home.parent), got)
        self.assertNotIn("/srv", got)
        # and the linked worktrees of the checkout and of each project, read from their git dirs
        for common, top in ((home / "agent-hub" / ".git", home / "agent-hub" / ".claude" / "worktrees" / "w"),
                            (home / "workspace" / "alpha" / ".git", home / "elsewhere" / "alpha-w")):
            admin = common / "worktrees" / top.name
            admin.mkdir(parents=True)
            (admin / "gitdir").write_text(f"{top}/.git\n")
        plan["projects"][0]["common"] = str(home / "workspace" / "alpha" / ".git")
        with mock.patch.object(mn, "_worktrees", side_effect=lambda c: [t for _a, t in mn.repo_names.worktree_tops(c)]):
            got = mn.mcp_folders(plan)
        for f in (home / "agent-hub" / ".claude" / "worktrees" / "w", home / "elsewhere" / "alpha-w", home / "elsewhere"):
            self.assertIn(str(f), got)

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
        return regs_patch(
                          return_value={"claude": [reg(name)], "codex": []})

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
        both = regs_patch(return_value={
            "claude": [reg(names.old("cli")), reg(names.new("cli"))]})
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
        """Forward, which of the platform's own forms the old registration had is journalled (never its words); back,
        the old name is registered in that form, from the old checkout, not the one this release would give it."""
        self.j["plan"]["checkout"]["old"] = "/h/co"
        own = ["/h/co/bin/py", "/h/co/bin/agenthub", "mcp"]
        old = regs_patch(
                         return_value={"claude": [{"name": names.old("cli"), "scope": "user", "words": own}]})
        with old, mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=False)
        self.assertEqual(self.j["owners"]["mcp_form"], {"claude": "script"})
        self.assertNotIn("/h/co/bin/py", json.dumps(self.j))
        self.ran.clear()
        with self.regs(names.new("cli")), mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=True)
        self.assertEqual(self.ran, [["claude", "mcp", "add", names.old("cli"), "--", *own],
                                    ["claude", "mcp", "remove", names.new("cli")]])
        # the checkout's script already under the new checkout's path (the per-folder entries' step rewrote the file
        # first): still the platform's own script form, never a guessed wrapper
        self.assertEqual(mn.mcp_form(["/h/co2/bin/py", "/h/co2/bin/agenthub", "mcp"], "/h/co2"), "script")
        self.assertIsNone(mn.mcp_form(["/h/co2/bin/py", "/h/co2/bin/agenthub", "mcp"], "/h/co"))
        # the wrapper form: the old CLI's wrapper in ~/.local/bin, by name
        wrapper = [str(pathlib.Path.home() / ".local" / "bin" / names.old("cli")), "mcp"]
        self.assertEqual(mn.mcp_form(wrapper, "/h/co"), f"wrapper:{names.old('cli')}")
        self.assertEqual(mn.mcp_cli_words(mn.mcp_form(wrapper, "/h/co"), "/h/co"), wrapper[:1])

    def test_settings_that_cant_be_read_are_never_taken_for_nothing_registered(self):
        """The migration's reader says a runtime's user settings can't be read: forward, said so (not "isn't the
        platform's own") and nothing run; back, a runtime the migration moved is left by name, nothing run and kept
        in the journal; the look again leaves it too, so the rollback never ends rolled-back over it."""
        unread = regs_patch(return_value={"claude": "cannot read /h/.claude.json: bad", "codex": []})
        with unread, mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=False)
        self.assertEqual(self.ran, [])
        self.assertEqual([x for x in left if "MCP" in x], [mn.mcp_unread("claude", "cannot read /h/.claude.json: bad")])
        # forward, the registration read again for its move: the same, never "isn't the platform's own"
        both = mock.patch.object(mn, "mcp_moves", return_value=(["claude"], {}))
        with unread, both, mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=False)
        self.assertEqual(self.ran, [])
        self.assertTrue(left and all("can't be read" in x for x in left if "MCP" in x), left)
        self.j["owners"] = {"mcp": ["claude"]}
        with unread, mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=True)
        self.assertEqual(self.ran, [])
        self.assertEqual(self.j["owners"]["mcp"], ["claude"])
        self.assertTrue([x for x in left if x.startswith("claude") and "can't be read" in x], left)
        self.j.update({"status": "rolled-back-except", "rollback_pairs": []})
        with unread, mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch.object(mn.inv, "scan", return_value=[]), \
                mock.patch.object(mn, "units_not_running", return_value=[]):
            self.assertEqual(mn.recheck_left(self.j), mn.FAILED)
        self.assertTrue([x for x in self.j["left"] if x.startswith("claude") and "can't be read" in x], self.j["left"])
        # and the tool's commands, asked for one that can't be read: none run
        with unread:
            self.assertTrue(mn.mcp_register_again(["claude"], names.new("cli"), names.old("cli")))
        self.assertEqual(self.ran, [])

    def with_codex(self):
        ah = self.ah

        def presets():
            claude = FakeAgentHub.agent_presets(ah)["claude"]
            return {"claude": claude, "codex": {"mcp_register": ["codex", "mcp", "add", "{server}", "--", "{cli}", "mcp"],
                                                "mcp_unregister": ["codex", "mcp", "remove", "{server}"]}}
        ah.agent_presets = presets

    def test_the_rollback_leaves_a_runtime_registered_under_the_new_name_before_the_migration(self):
        self.with_codex()
        before = {"claude": [reg(names.old("cli"))], "codex": [reg(names.new("cli"))]}
        with regs_patch(return_value=before), \
                mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=False)
        self.assertEqual(self.j["owners"]["mcp"], ["claude"], "only what it moves is journalled")
        self.ran.clear()
        after = {"claude": [reg(names.new("cli"))], "codex": [reg(names.new("cli"))]}
        with regs_patch(return_value=after), \
                mock.patch.object(mn, "ask", return_value=True):
            mn.owners_class(self.j, [], back=True)
        self.assertEqual([a[0] for a in self.ran], ["claude", "claude"], "codex was never moved: left alone")

    def test_a_rollback_that_stops_partway_keeps_what_is_left_to_put_back(self):
        self.with_codex()
        self.j["owners"] = {"mcp": ["claude", "codex"]}
        both = {"claude": [reg(names.new("cli"))], "codex": [reg(names.new("cli"))]}
        self.ah.fail = "codex"
        with regs_patch(return_value=both), \
                mock.patch.object(mn, "ask", return_value=True):
            left, _cfg = mn.owners_class(self.j, [], back=True)
        self.assertTrue(left)
        self.assertEqual(self.j["owners"]["mcp"], ["codex"], "claude is back; codex is still to put back")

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
        with regs_patch(return_value=local), \
                mock.patch.object(mn, "ask", side_effect=AssertionError("asked")):
            self.assertEqual(mn.owners_class(self.j, [], back=False), ([], []))
        self.assertEqual(self.ran, [])
        self.j["owners"]["mcp"] = ["claude"]
        both = {"claude": [{"name": names.new("cli"), "scope": "local", "folder": "/w/a"}]}
        with regs_patch(return_value=both), \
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
        # owners_class forward reads the config folder and the checkout's rules files: never the test's own tree; the
        # private copies go under the test's HOME
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.tmp)}), mock.patch.object(mn, "say"), mock.patch.object(mn, "ask", return_value=True),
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
        self.assertIsInstance(mn.inv._read_or_why(p), mn.inv.Undecoded)
        hits = mn.inv._file_hits(p, "owner's", mn._needles([("/old/place", "/new/place")]))
        self.assertEqual([h.get("unread") for h in hits], [True])
        with self.assertRaises(UnicodeDecodeError):
            mn.inv.read_owned(p)
        self.assertIsNotNone(mn.rewrite_user_file(p, [("/old/place", "/new/place")]))
        self.assertEqual(p.read_bytes(), b"caf\xe9 /old/place/bin\n")

class Contract(unittest.TestCase):
    """The files the platform doesn't own (docs/design/rename-migrate.md, "the contract"): a private copy before the
    first touch, and back by the file's hash: as the migration wrote it, the copy byte for byte; changed by anyone
    else, its paths turned back in place and a note; a link, gone, or without its copy, left."""
    PAIRS = [("/h/agent-hub", "/h/brunna")]

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "home").mkdir()
        self.said = []
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.tmp / "home")}),
                  mock.patch.object(mn, "say", side_effect=self.said.append)):
            p.start()
            self.addCleanup(p.stop)
        self.j = {"plan": {"checkout": {"old": "/h/agent-hub"}}}

    def forward(self, f, kind="user", data=None):
        """The migration's own write of f, as owners_class makes it: copied, intent, written, its hash kept."""
        mn.own(self.j, f, kind, self.PAIRS)
        data = data if data is not None else mn.mp.rewrite(f.read_bytes().decode(), self.PAIRS).encode()
        mp._intend(f, data)
        f.write_bytes(data)
        mn.wrote(self.j, f)
        mn.save(self.j)

    def back(self, kinds=("user", "tool", "owner")):
        return mn.put_back_all(self.j, kinds, pathlib.Path)

    def test_a_file_as_written_comes_back_byte_for_byte_whatever_its_layout(self):
        """Four spaces, no final newline, CRLF, non-ASCII: the copy goes back as it was (the user-settings update may
        write it again at another layout: still the migration's write)."""
        f = self.tmp / "settings.json"
        orig = '{\r\n    "hooks": "/h/agent-hub/bin/x",\r\n    "naïve Ω": "café"\r\n}'.encode()
        f.write_bytes(orig)
        self.forward(f, data=json.dumps({"hooks": "/h/brunna/bin/x", "naïve Ω": "café"}, indent=2).encode() + b"\n")
        self.assertEqual(self.back(), [])
        self.assertEqual(f.read_bytes(), orig)
        self.assertEqual(self.j["files"], {})
        self.assertFalse(self.j.get("notes"))

    def test_a_file_changed_since_is_turned_back_in_place_with_a_note(self):
        f = self.tmp / "settings.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        self.forward(f)
        f.write_text('{"hooks": "/h/brunna/bin/x", "mine": 1}\n')   # the owner's edit since
        self.assertEqual(self.back(), [])
        self.assertEqual(f.read_text(), '{"hooks": "/h/agent-hub/bin/x", "mine": 1}\n')
        self.assertEqual(len(self.j["notes"]), 1, self.j)
        self.assertIn(str(f), self.j["notes"][0])

    def test_changed_is_for_good(self):
        """Found changed by someone else once, a later write of the migration's (with its intent) doesn't make the
        file the migration's again: its copy would undo the owner's edit."""
        f = self.tmp / "settings.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        self.forward(f)
        f.write_text('{"hooks": "/h/brunna/bin/x", "mine": 1}\n')
        self.forward(f, data=b'{"hooks": "/h/brunna/bin/x", "mine": 1, "x": 2}\n')
        self.assertTrue(self.j["files"][str(f)]["changed"])
        self.back()
        self.assertIn('"mine": 1', f.read_text())

    def test_an_owners_file_that_named_a_new_path_before_and_changed_since_is_left(self):
        f = self.tmp / "CLAUDE.local.md"
        f.write_text("see /h/agent-hub/docs\nlater /h/brunna/x\n")
        self.forward(f, kind="owner")
        f.write_text(f.read_text() + "mine\n")
        left = self.back()
        self.assertEqual(len(left), 1, left)
        self.assertIn(str(f), left[0])
        self.assertIn(str(f), self.j["files"], "kept, with its copy, for the look again")

    def test_a_link_now_a_gone_file_or_a_gone_copy_is_left(self):
        a, b, c = (self.tmp / n for n in ("a.json", "b.json", "c.json"))
        for f in (a, b, c):
            f.write_text('{"x": "/h/agent-hub/y"}\n')
            self.forward(f)
        a.unlink()
        a.symlink_to(b)
        b.unlink()
        mn._copy_of(c).unlink()
        left = self.back()
        self.assertEqual(len(left), 3, left)
        self.assertTrue(a.is_symlink())
        self.assertEqual(c.read_text(), '{"x": "/h/brunna/y"}\n')

    def test_a_file_left_is_marked_changed_so_a_later_intent_never_writes_the_copy_over_it(self):
        """A rollback left the file (a link then); the owner made it a file of their own again, and something recorded
        an intent for its next write: the look again turns its paths back in place (a note) and never writes the
        pre-migration copy over the owner's file."""
        f = self.tmp / "settings.json"
        f.write_text('{"orig": "/h/agent-hub/x"}\n')
        self.forward(f)
        f.unlink()
        f.symlink_to(self.tmp / "nowhere")
        self.assertEqual(len(self.back()), 1)
        self.assertTrue(self.j["files"][str(f)].get("changed"), "a file left is marked changed, for good")
        f.unlink()
        mine = '{"owner": "my own /h/brunna/y"}\n'
        mp._intend(f, mine.encode())
        f.write_text(mine)
        self.assertEqual(self.back(), [])
        self.assertEqual(f.read_text(), '{"owner": "my own /h/agent-hub/y"}\n')
        self.assertEqual(len(self.j["notes"]), 1)

    def test_intents_pile_up_until_the_journal_takes_the_hash(self):
        """Two writes of the migration's between its journal saves: a stop after the first still finds the file at a
        hash of its own (the first intent is kept), and wrote() clears them only once the journal holds the hash."""
        f = self.tmp / "settings.json"
        f.write_text('{"x": "/h/agent-hub/y"}\n')
        mn.own(self.j, f, "user", self.PAIRS)
        one, two = b'{"x": "/h/brunna/y"}\n', b'{"x": "/h/brunna/y", "z": 1}\n'
        mp._intend(f, one)
        f.write_bytes(one)
        mp._intend(f, two)   # recorded; the stop comes before this second write
        self.assertEqual(mn._intents(f), {mn._sha_bytes(one), mn._sha_bytes(two)})
        self.assertEqual(self.back(), [])
        self.assertEqual(f.read_text(), '{"x": "/h/agent-hub/y"}\n')
        self.assertFalse(self.j.get("notes"))
        f.write_text('{"x": "/h/agent-hub/y"}\n')
        mn.own(self.j, f, "user", self.PAIRS)
        mp._intend(f, one)
        f.write_bytes(one)
        mn.wrote(self.j, f)
        self.assertEqual(mn._intents(f), set())
        self.assertEqual(self.j["files"][str(f)]["last"], mn._sha_bytes(one))

    def test_an_unknown_hash_is_never_taken_for_the_migrations_own(self):
        """wrote() after a step: the file at a hash no intent recorded (another app wrote it in between) is marked
        changed, not taken as the migration's; so is a file a tool's own command (which records no intent) changed."""
        f, g = self.tmp / "settings.json", self.tmp / ".claude.json"
        for x in (f, g):
            x.write_text('{"x": "/h/agent-hub/y"}\n')
            mn.own(self.j, x, "user", self.PAIRS)
        f.write_text('{"x": "/h/brunna/y", "app": 1}\n')
        mn.wrote(self.j, f)
        self.assertTrue(self.j["files"][str(f)].get("changed"))
        before = mn._sha_file(g)
        mn.changed_unless_same(self.j, g, before)
        self.assertFalse(self.j["files"][str(g)].get("changed"), "nothing changed it")
        g.write_text('{"x": "/h/brunna/y", "mcpServers": {}}\n')   # what the tool's command wrote
        mn.changed_unless_same(self.j, g, before)
        self.assertTrue(self.j["files"][str(g)].get("changed"))
        self.assertEqual(self.back(), [])
        self.assertEqual(g.read_text(), '{"x": "/h/agent-hub/y", "mcpServers": {}}\n')
        self.assertEqual(len(self.j["notes"]), 2)

    def test_a_file_the_migration_made_records_its_intents_and_goes_again(self):
        f = self.tmp / "new.json"
        mn.own(self.j, f, "user")
        self.assertTrue(mp.tracked(f))
        mp._intend(f, b"{}")
        f.write_bytes(b"{}")
        mn.wrote(self.j, f)
        self.assertFalse(self.j["files"][str(f)].get("changed"))
        self.assertEqual(self.back(), [])
        self.assertFalse(f.exists())

    def test_the_copy_is_written_only_over_the_file_it_looked_at(self):
        """The file changed between the look and the copy's write: looked at again, never the copy written over the
        change."""
        f = self.tmp / "settings.json"
        f.write_text('{"x": "/h/agent-hub/y"}\n')
        self.forward(f)
        real, n = mn._sha_file, [0]

        def sha(p):
            n[0] += 1
            if n[0] == 2:   # the re-read just before the write: the owner's edit lands
                pathlib.Path(p).write_text('{"x": "/h/brunna/y", "mine": 1}\n')
            return real(p)
        with mock.patch.object(mn, "_sha_file", side_effect=sha):
            self.assertEqual(self.back(), [])
        self.assertEqual(f.read_text(), '{"x": "/h/agent-hub/y", "mine": 1}\n')
        self.assertEqual(len(self.j["notes"]), 1)

    def test_only_the_migrations_child_records_intents(self):
        """user-settings --update --every-runtime records intents only when the migration runs it (its variable):
        the owner's own run of it, after a rollback that left something, never does."""
        code = ("import sys, os, importlib.machinery, importlib.util; sys.path.insert(0, %r); "
                "l = importlib.machinery.SourceFileLoader('ah', %r); s = importlib.util.spec_from_loader('ah', l); "
                "ah = importlib.util.module_from_spec(s); l.exec_module(ah); import runtime_ports; "
                "runtime_ports.RUNTIMES = []; runtime_ports.user_hooks_behind = lambda: []; "
                "ah.cmd_user_settings(['--update', '--every-runtime']); "
                "print(bool(getattr(os.replace, 'intends', False)))" % (str(ROOT / "bin"), str(ROOT / "bin" / "agenthub")))
        env = names.env_unset(dict(os.environ), mp.INTENTS_ENV)
        got = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(got.stdout.strip().splitlines()[-1:], ["False"], got.stderr[-800:])
        got = subprocess.run([sys.executable, "-c", code], env=names.env_set(env, mp.INTENTS_ENV, "1"),
                             capture_output=True, text=True)
        self.assertEqual(got.stdout.strip().splitlines()[-1:], ["True"], got.stderr[-800:])

    def test_the_old_wrapper_left_for_a_file_of_someone_elses_comes_back_once_its_place_is_empty(self):
        """The render back skipped it (someone else's file was there): left while that file is; once the owner removed
        it, the look again writes the copy back in its mode, never a status left for good."""
        w = self.tmp / "agenthub"
        orig = b'#!/bin/sh\n# the CLI (written by agenthub install-cli)\nexec "/h/agent-hub/bin/brunna" "$@"\n'
        w.write_bytes(orig)
        w.chmod(0o750)
        mn.own(self.j, w, "wrapper")
        w.unlink()
        w.write_text("#!/bin/sh\necho mine\n")
        self.assertEqual(len(self.back(("wrapper",))), 1)
        self.assertEqual(w.read_text(), "#!/bin/sh\necho mine\n")
        w.unlink()
        self.assertEqual(self.back(("wrapper",)), [])
        self.assertEqual((w.read_bytes(), w.stat().st_mode & 0o7777), (orig, 0o750))

    def look(self, j):
        with mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch.object(mn.inv, "scan", return_value=[]), \
                mock.patch.object(mn, "mcp_moves", return_value=([], {})), \
                mock.patch.object(mn, "units_not_running", return_value=[]):
            return mn.recheck_left(j)

    def test_the_look_agains_config_commit_survives_a_stop(self):
        """Journalled before its write: a look stopped after writing an owner's config file and before its commit
        commits it, and renders from it, on the next look, then clears the list."""
        cfg = self.tmp / "cfg"
        cfg.mkdir()
        f = cfg / "services.tsv"
        f.write_text("x\t/h/agent-hub/bin/x\n")
        self.forward(f, kind="owner")
        f.write_text(f.read_text() + "mine\n")
        j = {**self.j, "status": "rolled-back-except", "rollback_pairs": [list(x) for x in self.PAIRS]}
        commits, applies = [], []

        def commit(msg, *paths):
            commits.append(paths)
        stop = [True]

        def hub(*a, **k):
            if stop[0]:
                raise KeyboardInterrupt   # the stop, between the write and the commit's apply
            applies.append(a)
            return subprocess.CompletedProcess(a, 0, "", "")
        with mock.patch.object(hubconf, "config_dir", return_value=cfg), \
                mock.patch("runtime_ports.settings_files", return_value=[]), \
                mock.patch.object(mn, "_commit_config", side_effect=commit), mock.patch.object(mn, "_hub", side_effect=hub):
            with self.assertRaises(KeyboardInterrupt):
                self.look(j)
            self.assertEqual(mp.read_journal()["recheck_cfg"], ["services.tsv"])
            stop[0] = False
            j = mp.read_journal()
            # committed and applied first: before any other file is put back (one that fails here, say)
            j["files"]["/elsewhere/x"] = {"kind": "user"}
            with mock.patch.object(mn, "put_back", side_effect=RuntimeError("stop")), self.assertRaises(RuntimeError):
                self.look(j)
            self.assertEqual(commits[-1], ("services.tsv",))
            self.assertEqual(mp.read_journal()["recheck_cfg"], [])
            j["files"].pop("/elsewhere/x")
            self.assertEqual(self.look(j), mn.OK)
        self.assertEqual(commits[-1], ("services.tsv",))
        self.assertTrue(applies)
        self.assertEqual(j["recheck_cfg"], [])
        self.assertEqual(f.read_text(), "x\t/h/agent-hub/bin/x\nmine\n")

    def test_the_look_agains_config_file_is_journalled_before_it_is_written(self):
        """A stop right after the write (nothing saved since): the journal already names the file, so the next look
        commits it."""
        cfg = self.tmp / "cfg"
        cfg.mkdir()
        f = cfg / "services.tsv"
        f.write_text("x\t/h/agent-hub/bin/x\n")
        self.forward(f, kind="owner")
        j = {**self.j, "status": "rolled-back-except", "rollback_pairs": [list(x) for x in self.PAIRS]}
        real = mn.put_back

        def put_back(*a, **k):
            real(*a, **k)
            raise KeyboardInterrupt
        with mock.patch.object(hubconf, "config_dir", return_value=cfg), \
                mock.patch("runtime_ports.settings_files", return_value=[]), \
                mock.patch.object(mn, "_commit_config"), \
                mock.patch.object(mn, "_hub", return_value=subprocess.CompletedProcess([], 0, "", "")), \
                mock.patch.object(mn, "put_back", side_effect=put_back), self.assertRaises(KeyboardInterrupt):
            self.look(j)
        self.assertEqual(f.read_text(), "x\t/h/agent-hub/bin/x\n")
        self.assertEqual(mp.read_journal()["recheck_cfg"], ["services.tsv"])

    def test_entries_an_app_made_under_the_new_checkout_after_the_migration_are_a_note(self):
        """~/.claude.json's per-folder entries keyed under the new checkout (sessions opened there after the
        migration) stay under that path, as the rollback says: a note, not left. Any other new path is left."""
        f = self.tmp / ".claude.json"
        f.write_text('{\n  "projects": {\n    "/h/brunna/.claude/worktrees/side": {"a": 1}\n  }\n}\n')
        j = {**self.j, "plan": {"checkout": {"old": "/h/agent-hub", "new": "/h/brunna"}}, "status": "rolled-back-except",
             "rollback_pairs": [list(x) for x in self.PAIRS]}
        moved = [{"runtime": "claude", "file": str(f), "from": "/h/brunna/.claude/worktrees/side",
                  "to": "/h/agent-hub/.claude/worktrees/side"}]
        with mock.patch("runtime_ports.settings_files", return_value=[str(f)]), \
                mock.patch("runtime_ports.folder_moved", return_value=moved):
            self.assertEqual(self.look(j), mn.OK)
            self.assertTrue([n for n in j["notes"] if str(f) in n])
            f.write_text(f.read_text().replace('{"a": 1}', '{"cwd": "/h/brunna/x"}'))
            j["status"] = "rolled-back-except"
            self.assertEqual(self.look(j), mn.FAILED)

    def test_the_look_again_renders_a_projects_setup_again(self):
        """sync-local-setup that failed at the rollback: run again by the look, kept only while it fails."""
        j = {**self.j, "status": "rolled-back-except", "rollback_pairs": [list(x) for x in self.PAIRS],
             "plan": {"checkout": {"old": "/h/agent-hub"}, "projects": [{"name": "alpha", "workspace": str(self.tmp)}]},
             "sync_failed": ["sync-local-setup alpha: exit 1"], "sync_failed_projects": ["alpha"]}
        codes = [1, 0]
        with mock.patch("runtime_ports.settings_files", return_value=[]), \
                mock.patch.object(mn, "_child", side_effect=lambda *a, **k: subprocess.CompletedProcess(a, codes.pop(0),
                                                                                                         "", "")):
            self.assertEqual(self.look(j), mn.FAILED)
            self.assertEqual(j["left"], [mn._("sync-local-setup {project}: exit {code}", project="alpha", code=1)])
            self.assertEqual(self.look(j), mn.OK)
        self.assertEqual(j["sync_failed_projects"], [])

    def test_a_turn_back_that_would_make_a_key_twice_is_left(self):
        """Claude Code made an entry under the old path since (a session opened through the old path's link): turning
        the moved one back would make the key twice, a silently lost entry. Left, named, the file as it is."""
        f = self.tmp / ".claude.json"
        f.write_text('{"projects": {"/h/agent-hub": {"a": 1}}}\n')
        self.forward(f)
        changed = '{"projects": {"/h/brunna": {"a": 1}, "/h/agent-hub": {"b": 2}}}\n'
        f.write_text(changed)
        left = self.back()
        self.assertEqual(len(left), 1, left)
        self.assertIn(str(f), left[0])
        self.assertEqual(f.read_text(), changed)

    def test_the_look_again_finds_a_gone_file_still_left(self):
        """One classifier for the rollback and the look again: a file gone stays left while nothing changes, and is
        done once it is there again (put back like any other)."""
        f = self.tmp / "settings.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        self.forward(f)
        f.unlink()
        self.assertEqual(len(self.back()), 1)
        j = {**self.j, "status": "rolled-back-except", "rollback_pairs": [list(x) for x in self.PAIRS]}
        with mock.patch("runtime_ports.settings_files", return_value=[]), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch.object(mn.inv, "scan", return_value=[]), \
                mock.patch.object(mn, "mcp_moves", return_value=([], {})), \
                mock.patch.object(mn, "units_not_running", return_value=[]):
            self.assertEqual(mn.recheck_left(j), mn.FAILED)
            self.assertEqual(mn.recheck_left(j), mn.FAILED, "nothing changed: still left")
            f.write_text('{"hooks": "/h/brunna/bin/x"}\n')
            self.assertEqual(mn.recheck_left(j), mn.OK)
        self.assertEqual(f.read_text(), '{"hooks": "/h/agent-hub/bin/x"}\n')

    def test_a_rollback_stopped_after_its_own_turn_back_keeps_the_owners_change(self):
        """The turn-back is a write like any other (its intent recorded): a rollback killed after it, before the file
        left the journal, must not take the file for the migration's own and write the copy over the change."""
        f = self.tmp / "settings.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        self.forward(f)
        f.write_text('{"hooks": "/h/brunna/bin/x", "mine": 1}\n')
        note, why = mn.put_back(self.j, str(f), f)
        self.assertTrue(note and not why)
        self.assertTrue(mp.read_journal()["files"][str(f)]["changed"], "marked, and saved, before the write")
        mp._intend(f, f.read_bytes())   # as record_intents leaves it for the write just made
        self.j = mp.read_journal()      # the run killed here: the next one reads the journal
        self.assertEqual(self.back(), [])
        self.assertEqual(f.read_text(), '{"hooks": "/h/agent-hub/bin/x", "mine": 1}\n')

    def test_an_owners_file_without_its_copy_is_done_once_it_names_no_new_path(self):
        f = self.tmp / "CLAUDE.local.md"
        f.write_text("see /h/agent-hub/docs\n")
        self.forward(f, kind="owner")
        mn._copy_of(f).unlink()
        self.assertEqual(len(self.back()), 1, "the copy gone, the migration's write still there: left")
        f.write_text("see /h/agent-hub/docs\nmine\n")   # the owner put it right by hand
        self.assertEqual(self.back(), [])

    def test_a_file_the_migration_made_is_removed(self):
        f = self.tmp / "made.json"
        mn.own(self.j, f, "user", self.PAIRS)
        self.assertIsNone(self.j["files"][str(f)]["orig"])
        mp._intend(f, b"{}")   # no copy: no intent either; the hash kept after the write is enough
        f.write_bytes(b"{}")
        mn.wrote(self.j, f)
        self.assertEqual(self.back(), [])
        self.assertFalse(f.exists())

    def test_the_journal_and_the_copies_are_the_owners_alone(self):
        f = self.tmp / "settings.json"
        f.write_text('{"env": {"KEY": "sk-SECRET"}, "hooks": "/h/agent-hub/bin/x"}\n')
        self.forward(f)
        self.assertEqual(os.stat(mp.journal_path()).st_mode & 0o777, 0o600)
        self.assertNotIn("SECRET", mp.journal_path().read_text())
        self.assertEqual(os.stat(mp.files_dir()).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(mn._copy_of(f)).st_mode & 0o777, 0o600)
        mn.drop_copies()
        self.assertFalse(mp.files_dir().exists())

    def test_a_write_meeting_a_link_refuses_it(self):
        target = self.tmp / "real.json"
        target.write_text("{}")
        link = self.tmp / "link.json"
        link.symlink_to(target)
        with self.assertRaises(OSError):
            mn.inv.write_owned(link, "x")
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(), "{}")
        with self.assertRaises(mn.Refuse):
            mn.own(self.j, link, "user")

    def test_intents_are_recorded_only_for_files_with_a_copy(self):
        """In a process of its own (record_intents wraps os.replace and the write functions for good)."""
        f, other = self.tmp / "settings.json", self.tmp / "other.json"
        for x in (f, other):
            x.write_text("{}")
        mn.own(self.j, f, "user")
        code = ("import sys, os, pathlib; sys.path.insert(0, %r); import hubconf, migrate_paths as mp; "
                "mp.record_intents(); hubconf.write_atomic(pathlib.Path(%r), b'one'); "
                "t = pathlib.Path(%r + '.t'); t.write_bytes(b'two'); os.replace(t, %r)"
                % (str(ROOT / "bin"), str(f), str(other), str(other)))
        subprocess.run([sys.executable, "-c", code], check=True, env=os.environ)
        self.assertEqual(mn._intents(f), {mn._sha_bytes(b"one")})
        self.assertEqual(sorted(x.suffix for x in mp.files_dir().iterdir()), [".copy", ".next"])
        # found at the intent on the next touch: the migration's own write
        mn.own(self.j, f, "user")
        self.assertNotIn("changed", self.j["files"][str(f)])

    def test_the_look_again_drops_a_file_put_right_and_keeps_one_naming_a_new_path(self):
        f = self.tmp / "CLAUDE.local.md"
        f.write_text("see /h/agent-hub/docs\nlater /h/brunna/x\n")
        self.forward(f, kind="owner")
        f.write_text(f.read_text() + "mine\n")
        self.back()
        j = {**self.j, "status": "rolled-back-except", "rollback_pairs": [list(x) for x in self.PAIRS]}
        with mock.patch("runtime_ports.settings_files", return_value=[]), \
                mock.patch("runtime_ports.user_hooks_behind", return_value=[]), \
                mock.patch.object(mn.inv, "scan", return_value=[]), \
                mock.patch.object(mn, "mcp_moves", return_value=([], {})), \
                mock.patch.object(mn, "units_not_running", return_value=[]):
            self.assertEqual(mn.recheck_left(j), mn.FAILED)
            self.assertTrue(mp.files_dir().exists())
            f.write_text("see /h/agent-hub/docs\nmine\n")   # the owner's own fix
            self.assertEqual(mn.recheck_left(j), mn.OK)
        self.assertEqual(j["status"], "rolled-back")
        self.assertFalse(mp.files_dir().exists(), "rolled back: the copies are gone")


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
        # the private copies go beside the journal, under HOME: the test's own (beside the files, not above them: a
        # path under HOME is written as ~/… by the runtimes' hooks)
        (self.tmp / "home").mkdir()
        p = mock.patch.dict(os.environ, {"HOME": str(self.tmp / "home")})
        p.start()
        self.addCleanup(p.stop)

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
                regs_patch(return_value={}), \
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
        self.assertEqual(j.get("files"), {}, "put back from its copy, so out of the journal")

    def test_a_run_stopped_inside_the_update_is_put_back_whole(self):
        """Stopped after --update had changed the file (its intent recorded before the write), before its hash after
        was journalled: the resume takes the write for the migration's, and the rollback puts the copy back byte for
        byte, with no note."""
        old, new = "/h/agent-hub", "/h/brunna"
        f = self.tmp / "settings.json"
        orig = self.claude_settings(old).replace('"model": "opus"', f'"model": "opus",\n  "mk": "{old}/mk"')
        f.write_text(orig)
        j = self.plan()
        # this process records its writes' intents as the migration's does (main): its resume rewrites the file too
        for owner, name in ((hubconf, "write_atomic"), (mp, "write_atomic"), (os, "replace"), (os, "rename")):
            self.addCleanup(setattr, owner, name, getattr(owner, name))
        mp.record_intents()
        with mock.patch.object(mn, "save"):
            mn.own(j, f, "user", [(old, new)])
        j["owners"] = {"user_settings": "begun"}
        written = self.claude_settings(new).replace('"model": "opus"', f'"model": "opus",\n  "mk": "{old}/mk"').encode()
        mp._intend(f, written)
        f.write_bytes(written)
        self.owners(f, j, [(old, new)], back=False)
        self.assertNotIn("changed", j["files"][str(f)])
        self.owners(f, j, [(new, old)], back=True)
        self.assertEqual(f.read_text(), orig)
        self.assertFalse([x for x in self.said if "note" in str(x)], self.said)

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
        self.assertEqual(sorted(j["files"]), sorted([str(f), str(cfg)]))
        self.assertNotIn("SECRET", json.dumps(j))
        # the bytes are in the private copies only: a folder of the owner's alone, each copy too
        self.assertEqual(os.stat(mp.files_dir()).st_mode & 0o777, 0o700)
        for c in mp.files_dir().iterdir():
            self.assertEqual(os.stat(c).st_mode & 0o777, 0o600, c)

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
        self.assertEqual(j["owners"]["user_settings"], "done")

    def test_an_update_that_fails_is_said_and_done_again_on_resume(self):
        f = self.tmp / "agent.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        j = self.plan()
        left, _c = self.owners(f, j, [("/h/agent-hub", "/h/brunna")], back=False,
                               hub=lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "refused"))
        self.assertTrue(any("refused" in x for x in left), left)
        self.assertEqual(j["owners"]["user_settings"], "begun", "not done: a --resume runs it again")

    def test_hooks_left_behind_by_the_rollbacks_update_keep_the_journal(self):
        f = self.tmp / "agent.json"
        f.write_text('{"hooks": "/h/agent-hub/bin/x"}\n')
        j = self.plan()
        self.owners(f, j, [("/h/agent-hub", "/h/brunna")], back=False)
        left, _c = self.owners(f, j, [("/h/brunna", "/h/agent-hub")], back=True,
                               behind=lambda: ["codex: some hooks aren't trusted"])
        self.assertTrue(left)
        self.assertIn("user_settings", j["owners"], "kept: a look again runs the update again")

    def test_a_file_the_update_stopped_inside_isnt_called_changed_since(self):
        """The write the migration was making when it stopped (its intent recorded first) is the migration's: put back
        from the copy, no note."""
        f = self.tmp / "agent.json"
        f.write_bytes(b'{"hooks": "/h/agent-hub/bin/x"}')
        j = self.plan()
        with mock.patch.object(mn, "save"):
            mn.own(j, f, "user", [("/h/agent-hub", "/h/brunna")])
        mp._intend(f, b'{"hooks": "/h/brunna/bin/x"}\n')
        f.write_bytes(b'{"hooks": "/h/brunna/bin/x"}\n')
        self.owners(f, j, [("/h/brunna", "/h/agent-hub")], back=True)
        self.assertEqual(f.read_bytes(), b'{"hooks": "/h/agent-hub/bin/x"}')
        self.assertFalse(j.get("notes"), j.get("notes"))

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
        self.assertNotEqual(j["owners"]["user_settings"], "done")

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
                regs_patch(return_value={}), \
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
