"""brunna migrate-names end to end (docs/design/rename-migrate.md, "Release"): a v0.7 instance with the old names in a
fake HOME (tests/migrate_fixture.py) migrated, verified and finished; and stopped after step 5 started the units with
--verify failing, then rolled back. Stopping at each other step: tests/test_migrate_names_resume*.py and
test_migrate_names_rollback*.py (one module each half, so they run side by side). Units are only recorded (the HOME isn't the account's), never the account's.

    bin/py -m unittest tests.test_migrate_names_e2e
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import sqlite3
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import migrate_fixture as mf  # noqa: E402

OLD, NEW = mf.OLD, mf.NEW


def unit_folder(home: pathlib.Path) -> pathlib.Path:
    return home / "Library" / "LaunchAgents" if sys.platform == "darwin" else home / ".config" / "systemd" / "user"


def unit_texts(home: pathlib.Path) -> dict[str, str]:
    d = unit_folder(home)
    return {f.name: f.read_text(errors="replace") for f in sorted(d.iterdir())} if d.is_dir() else {}


def bus_text(db: pathlib.Path) -> str:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return "\n".join(map(str, con.execute("SELECT * FROM events").fetchall()))
    finally:
        con.close()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = mf.new_base()
        cls.i = mf.Instance(cls.base)
        try:
            cls.i.build()
        except BaseException:
            shutil.rmtree(cls.base, ignore_errors=True)
            raise

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def setUp(self):
        self.i.restore()
        self.home = self.i.home

    def migrate(self, *flags, **kw):
        rc, out = self.i.migrate(*flags, **kw)
        return rc, out

    def journal(self) -> dict:
        p = self.home / ".local" / "state" / NEW / "migrate-names.json"
        raw = p.read_bytes()
        try:
            return json.loads(raw)
        except ValueError:
            listing = sorted(f"{f.name} {f.stat().st_size}" for f in p.parent.iterdir())
            raise AssertionError(f"the journal can't be read ({len(raw)} bytes): {raw[:400]!r}\n{listing}") from None

    def pointer(self, checkout: str) -> pathlib.Path:
        text = (self.home / checkout / ".hub-home").read_text().strip()
        return self.home / text[2:] if text.startswith("~/") else pathlib.Path(text)

    def assertMigrated(self):
        h = self.home
        self.assertTrue((h / NEW).is_dir() and not (h / NEW).is_symlink())
        self.assertTrue((h / OLD).is_symlink(), "the old checkout's path is a link until --finish")
        self.assertTrue((h / f".{NEW}" / "config" / "brunna.json").is_file())
        self.assertFalse((h / f".{NEW}" / "config" / "hub.json").exists(), "no link is left at the settings' old name")
        self.assertEqual(self.pointer(NEW), h / f".{NEW}")
        for p in ("alpha", "beta"):
            g = h / "workspace" / p / ".git"
            self.assertTrue((g / NEW).is_dir() and not (g / OLD).exists(), p)
            self.assertTrue((g / "refs" / NEW / "base").is_file() and not (g / "refs" / OLD).exists(), p)
            self.assertFalse((h / "workspace" / p / f".{OLD}").exists(), p)
        if self.i.fenced:
            self.assertTrue((h / "workspace" / "gamma" / ".git" / NEW).is_dir())
            self.assertTrue((h / "workspace" / "gamma" / f".{NEW}" / "outbox" / "note.json").is_file())
        self.assertUntouched()
        self.assertTrue((h / "workspace" / "alpha-wt" / f".{NEW}").is_dir(), "a linked worktree's folder too")
        self.assertIn(str(h / NEW / ".worktrees" / "side"),
                      (h / NEW / ".git" / "worktrees" / "side" / "gitdir").read_text(), "worktree repaired")
        self.assertEqual((h / NEW / ".worktrees" / "side" / ".git").read_text().strip(),
                         f"gitdir: {h / NEW / '.git' / 'worktrees' / 'side'}", "its .git file too")
        # every open letter, read at the new bus path; the owner's task still there
        text = bus_text(h / ".local" / "state" / f"{NEW}-bus" / "bus.db")
        self.assertIn("a letter before the move", text)
        self.assertIn("an owner task before the move", text)
        # today's scheduler state came along: no daily job runs twice
        self.assertIn("brunna/todo", (h / NEW / ".state" / "scheduler-last-run.json").read_text())
        units = unit_texts(h)
        sched = [n for n in units if n.split(".")[0:2] and n.rsplit(".", 1)[0].endswith(mf.names.CORE_UNITS[0])
                 and (n.endswith(".plist") or n.endswith(".service"))]
        self.assertEqual(len(sched), 1, f"exactly one scheduler unit: {sorted(units)}")
        # the service manager runs every unit of the platform's that is there (the simulated one: started)
        sim = json.loads((h / ".local" / "state" / NEW / "units-simulated.json").read_text())
        there = {n.rsplit(".", 1)[0] for n in units}
        self.assertEqual(sorted(x for x in there if sim.get(x) != "started"), [], "units the start left down")
        old_py = str(h / ".local" / "share" / mf.names.old("share_dir") / "python") + "/"
        self.assertEqual([n for n, t in units.items() if old_py in t], [], "no unit names the old venv")
        self.assertEqual([n for n, t in units.items() if str(h / OLD) + "/" in t], [], "no unit names the old checkout")
        # the sandboxed project's outbox is where its re-rendered sandbox lets it write
        if self.i.sandboxed:
            settings = (h / "workspace" / "beta" / ".claude" / "settings.local.json").read_text()
            self.assertIn(str(h / "workspace" / "beta"), settings)
            self.assertNotIn(str(h / f".{OLD}") + "/", settings)
        self.assertIn(f"~/.{NEW}/config/AGENTS.local.md", (h / "workspace" / "alpha" / "CLAUDE.local.md").read_text())

    def assertRolledBack(self):
        h = self.home
        self.assertEqual(self.journal()["status"], "rolled-back")
        self.assertTrue((h / OLD).is_dir() and not (h / OLD).is_symlink())
        self.assertFalse(os.path.lexists(h / NEW))
        self.assertTrue((h / f".{OLD}").is_dir() and not (h / f".{OLD}").is_symlink())
        self.assertFalse(os.path.lexists(h / f".{NEW}"))
        self.assertTrue((h / f".{OLD}" / "config" / "hub.json").is_file())
        self.assertFalse((h / f".{OLD}" / "config" / "brunna.json").exists())
        self.assertTrue((h / ".local" / "state" / f"{OLD}-bus" / "bus.db").is_file())
        self.assertFalse((h / ".local" / "share" / mf.names.new("share_dir") / "python").exists(), "the new venv deleted")
        self.assertEqual(self.pointer(OLD), h / f".{OLD}")
        for p in ("alpha", "beta"):
            g = h / "workspace" / p / ".git"
            self.assertTrue((g / OLD).is_dir() and not (g / NEW).exists(), p)
        self.assertUntouched()
        if self.i.fenced:
            ws = h / "workspace" / "gamma"
            self.assertTrue((ws / ".git" / OLD).is_dir() and not (ws / ".git" / NEW).exists())
            self.assertTrue((ws / f".{NEW}" / "outbox" / "note.json").is_file(), "its live folder stays where it was")
            self.assertFalse(os.path.lexists(ws / f".{OLD}"))
        self.assertIn("a letter before the move", bus_text(h / ".local" / "state" / f"{OLD}-bus" / "bus.db"))
        units = unit_texts(h)
        self.assertEqual([n for n, t in units.items() if str(h / NEW) + "/" in t], [], "no unit names the new checkout")
        self.assertTrue((self.i.pristine / "home" / OLD / ".state" / "scheduler-last-run.json").read_text()
                        == (h / OLD / ".state" / "scheduler-last-run.json").read_text())
        self.assertLinksBack()
        self.assertUserFilesBack()

    def assertUntouched(self):
        """A project on the new names before the migration: neither the move nor a rollback touches it."""
        ws = self.home / "workspace" / "delta"
        self.assertTrue((ws / ".git" / NEW / "state.json").is_file())
        self.assertTrue((ws / ".git" / "refs" / NEW / "base").is_file())
        self.assertTrue((ws / f".{NEW}" / "outbox" / "note.json").is_file())
        self.assertFalse(os.path.lexists(ws / ".git" / OLD) or os.path.lexists(ws / ".git" / "refs" / OLD)
                         or os.path.lexists(ws / f".{OLD}"))
        self.assertIn(f".{NEW}/", (ws / ".git" / "info" / "exclude").read_text())

    def assertLinksBack(self):
        h = self.home
        for link in (h / OLD / ".logs" / "hubbus.log", h / OLD / ".state" / "status" / "reflect",
                     h / OLD / ".worktrees" / "side" / ".agent-memory",
                     h / OLD / ".worktrees" / "side" / "CLAUDE.local.md"):
            target = os.readlink(link)
            # only below the test's home: the folder the test runs in may itself carry the new name
            below = target.removeprefix(str(h)) if os.path.isabs(target) else target
            self.assertNotIn(f"/{NEW}", below.replace(f"/{NEW}-", "/x-").replace(f"/.{NEW}", f"/{NEW}"),
                             f"{link} -> {target}")
            self.assertTrue(os.path.exists(os.path.dirname(os.path.join(os.path.dirname(link), target))),
                            f"{link} -> {target}")

    def assertUserFilesBack(self):
        h = self.home
        cfg = (h / OLD / ".git" / "config").read_text()
        self.assertIn(str(h / "git-origin" / f"{OLD}.git"), cfg, "the checkout's origin")
        self.assertNotIn(str(h / NEW) + "/", cfg)
        mk = json.loads((h / ".claude" / "plugins" / "known_marketplaces.json").read_text())
        self.assertEqual(mk["hub"]["source"]["path"], str(h / OLD), "the folder marketplace")
        self.assertIn(str(h / OLD), json.loads((h / ".claude.json").read_text())["projects"])
        self.assertIn(f"~/.{OLD}/config/AGENTS.local.md", (h / "workspace" / "alpha" / "CLAUDE.local.md").read_text())


# where a run is interrupted (each step's end, and inside the instance and venv steps)
POINTS = ("stop", "repos", "bus", "evals", "settings", "instance:renamed", "instance:link", "instance",
          "checkout:renamed", "checkout", "origin", "venv:built", "venv", "render")
EARLY, LATE = POINTS[:7], POINTS[7:]


class Resume:
    """Interrupted at each of POINTS, then --resume: verified."""
    points: tuple = ()

    def test_resume(self):
        for point in self.points:
            with self.subTest(point=point):
                self.i.restore()
                rc, out = self.migrate("--apply", stop_at=point)
                self.assertEqual(rc, 75, out)
                rc, out = self.migrate("--resume")
                self.assertEqual(rc, 0, out)
                self.assertEqual(self.journal()["status"], "verified", out)
                self.assertMigrated()


class Rollback:
    """Interrupted at each of POINTS, then --rollback: everything where it was."""
    points: tuple = ()

    def test_rollback(self):
        for point in self.points:
            with self.subTest(point=point):
                self.i.restore()
                rc, out = self.migrate("--apply", stop_at=point)
                self.assertEqual(rc, 75, out)
                rc, out = self.migrate("--rollback")
                self.assertEqual(rc, 0, out)
                self.assertRolledBack()


class Migrate(Base):
    def test_migrate_verify_finish(self):
        rc, out = self.migrate()
        self.assertEqual(rc, 0, out)
        self.assertIn("--apply", out, "the dry run says how to go on")
        self.assertFalse((self.home / NEW).exists(), "the dry run changes nothing")
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.journal()["status"], "verified")
        self.assertMigrated()
        self.assertTrue((self.home / NEW / ".state" / "names-migrated.json").is_file(), "the migrated stamp")
        sim = json.loads((self.home / ".local" / "state" / NEW / "units-simulated.json").read_text())
        old_label = mf.names.unit_label(mf.names.CORE_UNITS[0], mf.names.old("unit"))
        self.assertEqual(sim.pop(old_label), "stopped", "the old spelling's scheduler is removed, never started")
        self.assertTrue(sim and all(v == "started" for v in sim.values()), sim)
        self.assertNotIn(old_label, " ".join(unit_texts(self.home)))
        rc, out = self.migrate("--verify")
        self.assertEqual(rc, 0, out)
        rc, out = self.migrate("--finish")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.lexists(self.home / OLD), "the links are gone after --finish")
        self.assertFalse(os.path.lexists(self.home / f".{OLD}"))
        self.assertFalse((self.home / ".local" / "share" / mf.names.old("share_dir")).joinpath("python").exists())
        self.assertEqual(self.journal()["status"], "finished")

    def test_verify_failing_after_the_start_then_rollback(self):
        rc, out = self.migrate("--apply", stop_at="start")
        self.assertEqual(rc, 75, out)
        # the owner's file, written meanwhile with an old path: --verify must fail on it
        (self.home / f".{NEW}" / "config" / "notes.md").write_text(f"see ~/.{OLD}/data\n")
        rc, out = self.migrate("--resume")
        self.assertEqual(rc, 2, out)
        self.assertIn("notes.md", out)
        self.assertEqual(self.journal()["status"], "verify-failed")
        rc, out = self.migrate("--rollback")
        self.assertEqual(rc, 0, out)
        self.assertRolledBack()
        sim = json.loads((self.home / ".local" / "state" / NEW / "units-simulated.json").read_text())
        sim.pop(mf.names.unit_label(mf.names.CORE_UNITS[0], mf.names.old("unit")))
        self.assertTrue(all(v == "started" for v in sim.values()), sim)


if __name__ == "__main__":
    unittest.main()
