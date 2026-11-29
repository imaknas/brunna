"""A project's declared data outside its folder (bin/project_data.py, bin/check-data.py, the backup's use of them;
docs/design/project-data.md)."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import project_data as pd  # noqa: E402
import registry  # noqa: E402


def load_check():
    spec = importlib.util.spec_from_file_location("check_data", ROOT / "bin" / "check-data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # home reached through a link, as macOS's /var is /private/var (CI's temp folder): what is resolved and what
        # isn't must still agree on what is under home
        (self.tmp / "real").mkdir()
        (self.tmp / "linked").symlink_to(self.tmp / "real")
        self.home = self.tmp / "linked" / "home"
        (self.home / "workspace").mkdir(parents=True)
        (self.home / "services").mkdir()
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        cfg = {"workspace_root": "~/workspace", "services_root": "~/services"}
        get = mock.patch.object(hubconf, "get", side_effect=lambda k, d=None: cfg.get(k, d))
        get.start()
        self.addCleanup(get.stop)
        roots = mock.patch.object(pd, "_platform_roots", return_value=[self.home / ".brunna", self.home / "hub"])
        roots.start()
        self.addCleanup(roots.stop)

    def doc(self, name="voice", **kw):
        return {"name": name, "paths": {"workspace": f"~/workspace/{name}"}, **kw}

    def problem(self, raw, name="voice", doc=None):
        return pd.place_problem(name, doc or self.doc(name), pd.expand(raw))


class Places(Base):
    def test_a_folder_named_after_the_project_or_inside_its_own(self):
        for ok in ("~/voice-data/voice", "~/.cache/voice", "~/workspace/voice/data", "/Volumes/disk/voice"):
            self.assertIsNone(self.problem(ok), ok)
        self.assertIsNone(self.problem("~/services/voice/models", doc=self.doc(runtime={})))

    def test_what_a_project_may_not_point_the_backup_at(self):
        for bad in ("~/data", "~/.claude/voice", "~/.codex/x/voice", "~/.ollama/voice", "~/.ssh/voice", "~/Library/voice", "~/.config/voice/x", "~/workspace/voice",
                    "~/workspace/other/voice", "~/services/other/voice", "~/.brunna/voice", "/tmp/voice",
                    "/Volumes/voice"):
            self.assertIsNotNone(self.problem(bad), bad)

    def test_a_project_named_like_the_home_folder_gets_nothing_from_that(self):
        """The name rule counts only folders below home: a project named like the account isn't given all of home."""
        name = self.home.name
        self.assertIsNotNone(self.problem("~/Pictures", name=name))
        self.assertIsNone(self.problem(f"~/data/{name}", name=name))

    def test_the_text_rules(self):
        self.assertIsNone(pd.expand("~/a/../voice"))
        self.assertIsNone(pd.expand("~/voice*"))
        self.assertIsNone(pd.expand("voice"))
        doc = self.doc(data=[{"path": "~/voice-data/voice", "what": "x", "exclude": ["../y"]},
                             {"path": "~/.cache/voice", "what": "y", "backup": False},
                             {"path": "~/voice-data/voice/sub", "what": "z", "colour": 1}])
        errs = pd.text_problems("voice", doc)
        # matched on what each message names, not its wording (the run's language may be either)
        self.assertTrue(any("../y" in e for e in errs), errs)
        self.assertTrue(any(e.startswith("data[1]") and "why" in e for e in errs), errs)
        self.assertTrue(any("~/voice-data/voice/sub" in e for e in errs), errs)
        self.assertTrue(any("colour" in e for e in errs), errs)
        self.assertEqual(pd.text_problems("voice", self.doc(data=[{"path": "~/voice-data/voice", "what": "rec",
                                                                    "exclude": ["models/", "**/*.wav"]}])), [])

    def test_the_registry_validates_it(self):
        doc = {"v": 2, "name": "voice", "paths": {"workspace": "~/workspace/voice"},
               "data": [{"path": "~/.ssh/voice", "what": "x"}]}
        self.assertTrue(any("data[0]" in e for e in registry.validate(doc, "voice")))


class Entries(Base):
    def test_resolved_overlaps_and_symlinks(self):
        real = self.home / "voice-data" / "voice"
        real.mkdir(parents=True)
        (self.home / "link").symlink_to(self.home / ".ssh", target_is_directory=True)
        (self.home / ".ssh").mkdir()
        (self.home / "vlink").mkdir()
        (self.home / "vlink" / "voice").symlink_to(self.home / ".ssh", target_is_directory=True)
        projects = {
            "voice": self.doc(data=[{"path": "~/voice-data/voice", "what": "rec", "exclude": ["models/"]},
                                    {"path": "~/vlink/voice", "what": "sneaky"}]),
            "other": self.doc("other", data=[{"path": "~/voice-data/voice/other", "what": "x"}]),
        }
        got = {(e.project, e.raw): e for e in pd.entries(projects)}
        self.assertIsNotNone(got[("voice", "~/vlink/voice")].problem, "a symlink into ~/.ssh is refused once resolved")
        self.assertIsNotNone(got[("other", "~/voice-data/voice/other")].problem)
        self.assertIsNone(got[("voice", "~/voice-data/voice")].problem,
                          "a project declaring a folder inside another's never knocks the outer one out (review 11-26)")
        alone = pd.entries({"voice": projects["voice"]})
        ok = [e for e in alone if e.path]
        self.assertEqual([e.path for e in ok], [real.resolve()])
        self.assertEqual(ok[0].patterns(), [f"{real.resolve()}/models"])
        inc = pd.entries({"voice": projects["voice"]}, include=[self.home / "voice-data"])
        self.assertTrue(all(e.path is None for e in inc), "an entry overlapping the owner's include is skipped")


class Excludes(unittest.TestCase):
    CASES = [("/a/b/models/x.pt", "/a/b/models", True), ("/a/b/models/x.pt", "/a/b/models/", True),
             ("/a/b/fpo/t/1.wav", "/a/b/fpo/**/*.wav", True), ("/a/b/fpo/1.wav", "/a/b/fpo/**/*.wav", True),
             ("/a/b/fpo/1.txt", "/a/b/fpo/**/*.wav", False), ("/a/b/x/node_modules/y", "node_modules", True),
             ("/a/b/c.db-wal", "*.db-wal", True), ("/a/b/f/runs/r/step0010/llm.pt", "/a/b/f/runs/*/step*", True),
             ("/a/b/f/runs/r/history.json", "/a/b/f/runs/*/step*", False), ("/a/bc/x", "/a/b", False),
             ("/a/b/x/y.pt", "/a/*.pt", False)]

    def test_restics_rules(self):
        for path, pat, want in self.CASES:
            self.assertEqual(pd.excluded(path, pat), want, (path, pat))

    @unittest.skipUnless(shutil.which("restic"), "restic not installed")
    def test_against_restic(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        src = tmp / "src"
        files = ["models/x.pt", "fpo/t/1.wav", "fpo/1.wav", "fpo/1.txt", "x/node_modules/y", "c.db-wal",
                 "f/runs/r/step0010/llm.pt", "f/runs/r/history.json", "keep.txt"]
        for f in files:
            (src / f).parent.mkdir(parents=True, exist_ok=True)
            (src / f).write_text("x")
        pats = [f"{src}/models/", f"{src}/fpo/**/*.wav", "node_modules", "*.db-wal", f"{src}/f/runs/*/step*"]
        env = dict(os.environ, RESTIC_PASSWORD="test", RESTIC_REPOSITORY=str(tmp / "repo"), RESTIC_CACHE_DIR=str(tmp / "cache"))
        subprocess.run(["restic", "init", "-q"], env=env, check=True, capture_output=True)
        args = ["restic", "backup", "-q", str(src)] + [a for p in pats for a in ("--exclude", p)]
        subprocess.run(args, env=env, check=True, capture_output=True)
        listed = subprocess.run(["restic", "ls", "latest"], env=env, check=True, capture_output=True, text=True).stdout
        for f in files:
            full = f"{src}/{f}"
            self.assertEqual(full in listed.splitlines(), not any(pd.excluded(full, p) for p in pats), f)


class Check(Base):
    def test_unreadable_files_are_found(self):
        d = self.home / "voice-data" / "voice"
        d.mkdir(parents=True)
        (d / "ok").write_text("x")
        locked = d / "locked"
        locked.write_text("x")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        found: list[str] = []
        pd.size(d, [], unreadable=found)
        self.assertEqual(found, [str(locked)])
        found = []
        pd.size(d, [f"{d}/locked"], unreadable=found)
        self.assertEqual(found, [], "an excluded one is not the backup's problem")

    def test_a_ballooned_folder_stays_one_problem_until_dealt_with(self):
        """The growth warning carries a stable id (its size changes daily) and the ballooned size never becomes the
        baseline, so it is neither re-sent as new each day nor called fixed a week later (code review, 11-26)."""
        import datetime
        cd = load_check()
        d = self.home / "voice-data" / "voice"
        d.mkdir(parents=True)
        projects = {"voice": self.doc(data=[{"path": "~/voice-data/voice", "what": "rec"}])}
        key = f"voice:{d.resolve()}"
        calls = []
        sizes = iter([6 << 30, 7 << 30])
        now = [datetime.date(2026, 11, 18)]

        class Day(datetime.date):
            @classmethod
            def today(cls):
                return now[0]
        state = self.tmp / "state.json"
        state.write_text('{"sizes": {"%s": {"2026-11-10": %d}}}' % (key, 2 << 30))
        with mock.patch.object(cd, "STATE", state), mock.patch.object(cd.hubconf, "projects", return_value=projects), \
                mock.patch.object(cd.backup, "owner_included", return_value=[]), \
                mock.patch.object(cd, "candidates", return_value=[]), \
                mock.patch.object(cd.project_data, "size", side_effect=lambda *a, **k: next(sizes)), \
                mock.patch.object(cd.alert, "open_keys", return_value=[]), \
                mock.patch.object(cd.alert, "once", side_effect=lambda *a, **k: calls.append((a, k)) or True), \
                mock.patch.object(cd.datetime, "date", Day):
            cd.main([])
            now[0] = datetime.date(2026, 11, 19)
            cd.main([])
        self.assertEqual([k["ids"] for _a, k in calls], [["grew:~/voice-data/voice"]] * 2)
        import json
        self.assertEqual(list(json.loads(state.read_text())["sizes"][key]), ["2026-11-10"])

    def test_growth(self):
        cd = load_check()
        hist = {"2026-11-10": 2 << 30}
        self.assertTrue(cd.grew(hist, "2026-11-18", 5 << 30))
        self.assertFalse(cd.grew(hist, "2026-11-18", 3 << 30), "not double")
        self.assertFalse(cd.grew({"2026-11-10": 100}, "2026-11-18", 1000), "not over 1 GB more")
        self.assertFalse(cd.grew({"2026-11-15": 1}, "2026-11-18", 5 << 30), "nothing a week old yet")

    def test_undeclared_folder_named_like_a_project(self):
        cd = load_check()
        big = self.home / "rec" / "voice"
        big.mkdir(parents=True)
        (big / "a.bin").write_bytes(b"x" * 10)
        (self.home / "rec" / "short").mkdir()   # a name under four characters is never matched
        (self.home / ".cache" / "huggingface" / "voice").mkdir(parents=True)
        projects = {"voice": self.doc(), "short": self.doc("short")}
        with mock.patch.object(cd, "ASK_MIN", 5), mock.patch.object(cd.backup, "owner_included", return_value=[]):
            found = cd.candidates(projects, [])
            self.assertEqual(found, [("voice", big.resolve())])
            declared = pd.entries({"voice": self.doc(data=[{"path": "~/rec/voice", "what": "x"}])})
            self.assertEqual(cd.candidates(projects, declared), [], "a declared folder isn't asked about")


class Ignored(Base):
    """What git ignores inside a workspace, over the threshold and not rebuilt, is asked about (e3 11-29: agents with the
    full rules declared none of it)."""

    def setUp(self):
        super().setUp()
        self.ws = self.home / "workspace" / "voice"
        self.ws.mkdir(parents=True)

    def big(self, rel, n=10):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * n)
        return f

    def found(self, ignored, projects=None, entries=()):
        cd = load_check()
        projects = projects or {"voice": self.doc()}
        with mock.patch.object(cd, "ASK_MIN", 5), \
                mock.patch("project_git.data", return_value=ignored) as job:
            out = cd.ignored_candidates(projects, list(entries))
        return out, job

    def test_an_ignored_results_folder_and_a_big_file_are_asked_about(self):
        self.big("results/run1.json")
        self.big("rates.db")
        out, job = self.found(["results", "rates.db"])
        self.assertEqual(sorted(out), sorted([("voice", (self.ws / "results").resolve()),
                                              ("voice", (self.ws / "rates.db").resolve())]))
        self.assertEqual(job.call_args.args[0], "voice", "the list comes from the project's own job")

    def test_rebuilt_small_linked_escaping_and_declared_ones_are_not(self):
        self.big("node_modules/x/a.js")
        self.big("backend/.venv/lib/a.so")
        self.big("small/a", n=2)
        for scratch in ("output/pexels_cache/a.mp4", ".transcribe-tmp/a.wav", "frontend/.next-e2e/a.js", "game/.godot/a.bin"):
            self.big(scratch)
        self.big("kept/a.bin")
        outside = self.home / "elsewhere"
        outside.mkdir()
        (outside / "a.bin").write_bytes(b"x" * 10)
        (self.ws / "linked").symlink_to(outside)
        declared = pd.entries({"voice": self.doc(data=[{"path": "~/workspace/voice/kept", "what": "results"}])})
        out, _job = self.found(["node_modules", "backend/.venv", "small", "linked", "../elsewhere", "kept",
                                "output/pexels_cache", ".transcribe-tmp", "frontend/.next-e2e", "game/.godot"],
                               projects={"voice": self.doc(data=[{"path": "~/workspace/voice/kept", "what": "results"}])},
                               entries=declared)
        self.assertEqual(out, [])

    def test_a_project_whose_job_fails_is_skipped_and_said(self):
        import project_git
        cd = load_check()
        with mock.patch("project_git.data", side_effect=project_git.Unavailable("refused")):
            self.assertEqual(cd.ignored_candidates({"voice": self.doc()}, []), [])

    def test_the_platforms_own_project_is_never_scanned(self):
        cd = load_check()
        with mock.patch("project_git.data", return_value=[]) as job, \
                mock.patch.object(cd.hubconf, "hub_project", return_value="voice"):
            cd.ignored_candidates({"voice": self.doc()}, [])
        job.assert_not_called()


class Scan(Base):
    def test_guarded_home_folders_are_never_read(self):
        """macOS blocks a job reading ~/Documents & co. on its access check (the first scheduled runs hung, 11-26)."""
        cd = load_check()
        for d in ("Documents/voice", "Pictures/voice", "Library/voice"):
            (self.home / d).mkdir(parents=True)
        read = []
        real = pathlib.Path.iterdir

        def spy(self):
            read.append(self.name)
            return real(self)
        with mock.patch.object(pathlib.Path, "iterdir", spy), \
                mock.patch.object(cd.backup, "owner_included", return_value=[]):
            self.assertEqual(cd.candidates({"voice": self.doc()}, []), [])
        self.assertFalse({"Documents", "Pictures", "Library"} & set(read), read)


class Backup(Base):
    def test_the_backup_takes_declared_data_with_its_excludes(self):
        import backup
        d = self.home / "voice-data" / "voice"
        (d / "models").mkdir(parents=True)
        (d / "rec.wav").write_text("x")
        (d / "models" / "m.pt").write_text("x")
        projects = {"voice": self.doc(data=[{"path": "~/voice-data/voice", "what": "rec", "exclude": ["models/"]},
                                            {"path": "~/.cache/voice", "what": "dl", "backup": False, "why": "dl"}])}
        with mock.patch.object(hubconf, "projects", return_value=projects), \
                mock.patch.object(backup, "CFG", {"include": [], "exclude": []}), \
                mock.patch.object(backup, "owner_included", return_value=[]):
            self.assertEqual(backup.included(), [d.resolve()])
            self.assertEqual(backup.excludes(), [f"{d.resolve()}/models"])
            self.assertTrue(backup.covers(d / "rec.wav"))
            self.assertFalse(backup.covers(d / "models" / "m.pt"))


if __name__ == "__main__":
    unittest.main()
