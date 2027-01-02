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

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_a_folder_that_cannot_be_reached_is_one_problem_and_the_rest_are_checked(self):
        cd = load_check()
        for n in ("shut/in", "open"):
            (self.home / "voice" / n).mkdir(parents=True)
        shut = self.home / "voice" / "shut"
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o700)
        projects = {"voice": self.doc(data=[{"path": "~/voice/shut/in", "what": "a"}, {"path": "~/voice/open", "what": "b"}])}
        got, sizes = [], []
        with mock.patch.object(cd.hubconf, "projects", return_value=projects), \
                mock.patch.object(cd.backup, "owner_included", return_value=[]), \
                mock.patch.object(cd, "STATE", self.tmp / "check-data.json"), \
                mock.patch.object(cd, "candidates", return_value=[]), \
                mock.patch.object(cd.project_data, "size", side_effect=lambda p, *a, **k: sizes.append(p) or 1), \
                mock.patch.object(cd.alert, "once", side_effect=lambda key, probs, *a, **k: got.append((key, probs)) or True):
            cd.main([])
        said = [p for _k, probs in got for p in probs if "shut/in" in p]
        self.assertEqual(len(said), 1)
        self.assertEqual(sizes, [(self.home / "voice" / "open").resolve()])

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

    def test_a_folder_not_backed_up_may_be_absent(self):
        cd = load_check()
        projects = {"voice": self.doc(data=[{"path": "~/voice-data/voice/kept", "what": "rec"},
                                            {"path": "~/voice-data/voice/made", "what": "a drill's", "backup": False, "why": "made by the drill"}])}
        calls = []
        with mock.patch.object(cd, "STATE", self.tmp / "state.json"), mock.patch.object(cd.hubconf, "projects", return_value=projects), \
                mock.patch.object(cd.backup, "owner_included", return_value=[]), mock.patch.object(cd, "candidates", return_value=[]), \
                mock.patch.object(cd.alert, "open_keys", return_value=[]), \
                mock.patch.object(cd.alert, "once", side_effect=lambda *a, **k: calls.append((a, k)) or True):
            cd.main([])
        self.assertEqual([k["ids"] for _a, k in calls], [["missing:~/voice-data/voice/kept"]])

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


def load_job():
    spec = importlib.util.spec_from_file_location("project_git_job", ROOT / "bin" / "project-git-job.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Size(unittest.TestCase):
    """What the backup takes under an entry, and what it can't read (check-data's alert)."""
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_an_entry_that_is_one_file_is_read_as_the_file(self):
        f = self.tmp / "team.db"
        f.write_bytes(b"x" * 10)
        f.chmod(0o600)
        unreadable = []
        self.assertEqual(pd.size(f, [], unreadable=unreadable), 10)
        self.assertEqual(unreadable, [])

    def test_a_file_entry_excluded_or_a_link_is_nothing(self):
        f = self.tmp / "a.db"
        f.write_bytes(b"x")
        (self.tmp / "l").symlink_to(f)
        self.assertEqual(pd.size(f, ["a.db"]), 0)
        self.assertEqual(pd.size(self.tmp / "l", []), 0)
        self.assertEqual(pd.size(self.tmp / "gone", []), 0)

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_a_file_entry_the_owner_cannot_read_is_said(self):
        f = self.tmp / "b.db"
        f.write_bytes(b"x")
        f.chmod(0)
        self.addCleanup(f.chmod, 0o600)
        unreadable = []
        pd.size(f, [], unreadable=unreadable)
        self.assertEqual(unreadable, [str(f)])

class IgnoredSizes(unittest.TestCase):
    """The project's own job (project-git-job.py ignored-sizes): what git ignores, grouped by folder, measured as the
    project, links never followed."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        self.git = lambda *a: subprocess.run(["git", "-C", str(self.ws), *a], env=env, check=True, capture_output=True)
        self.git("init", "-q")

    def put(self, rel, n=10):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * n)

    def answer(self, least=15, start=0, ws=None, cap=None, skip=()):
        import io
        import contextlib
        import json
        job = load_job()
        if cap is not None:
            job.IGNORED_ENTRIES = cap
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(job.op_ignored_sizes(str(ws or self.ws), str(least),
                                                  json.dumps(["node_modules", ".venv", "dist"]),
                                                  r"(^|[._-])(cache|tmp)([._-]|$)", str(start), json.dumps(list(skip))), 0)
        return json.loads(buf.getvalue())

    def sizes(self, least=15, start=0):
        return {x["path"]: x["bytes"] for x in self.answer(least, start)["found"]}

    def test_files_beside_a_tracked_one_count_once_for_their_folder(self):
        """A folder with a tracked .gitkeep lists its ignored files one by one: one entry per folder, not per file
        (else one letter per checkpoint, and a new one each night)."""
        (self.ws / ".gitignore").write_text("*.pt\nlogs/\n")
        self.put("ck/.gitkeep", 0)
        self.git("add", ".gitignore", "ck/.gitkeep")
        self.put("ck/a.pt")
        self.put("ck/b.pt")
        self.put("logs/x.log", 20)
        self.assertEqual(self.sizes(), {"ck": 20, "logs": 20})

    def test_many_small_files_add_up(self):
        (self.ws / ".gitignore").write_text("*.wav\n")
        self.put("README", 1)
        self.git("add", ".gitignore", "README")
        for i in range(4):
            self.put(f"rec/{i}.wav", 5)
        self.assertEqual(self.sizes(), {"rec": 20})

    def test_made_again_and_links_are_left_out(self):
        (self.ws / ".gitignore").write_text("node_modules/\nexp/\nimg_cache/\nlink\n*.mp4\n")
        self.put("out/pexels_cache/.keep", 0)
        self.git("add", ".gitignore", "out/pexels_cache/.keep")
        self.put("out/pexels_cache/a.mp4", 100)   # beside a tracked file: its group is the folder, which is a cache
        self.put("node_modules/a.js", 100)
        self.put("exp/.venv/lib.so", 100)   # a folder made again inside an ignored one doesn't count
        self.put("exp/result.bin", 10)
        self.put("img_cache/a.png", 100)
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "big").write_bytes(b"x" * 100)
        (self.ws / "link").symlink_to(outside)
        self.assertEqual(self.sizes(least=5), {"exp": 10})

    def test_a_folder_inside_a_bigger_repo_says_nothing(self):
        """git names paths from the repo's top: without the check, sub/sub/a.bin would be measured as sub's."""
        (self.ws / ".gitignore").write_text("*.bin\n")
        self.git("add", ".gitignore")
        self.put("sub/a.bin", 100)
        self.put("sub/sub/a.bin", 100)
        self.assertEqual(self.answer(least=5, ws=self.ws / "sub"), {"found": [], "capped": False})

    def test_new_run_folders_join_their_top_folders_group(self):
        """runs/r1/ and runs/r2/ beside a tracked file: one group, so a new run is no new letter; a file at the top is
        its own."""
        (self.ws / ".gitignore").write_text("runs/*/\n*.pt\n")
        self.put("runs/README", 1)
        self.git("add", ".gitignore", "runs/README")
        self.put("runs/r1/a.bin")
        self.put("runs/r2/a.bin")
        self.put("a.pt", 20)
        self.assertEqual(self.sizes(), {"runs": 20, "a.pt": 20})

    def test_the_group_never_moves_as_files_are_added(self):
        """git lists a folder whole or file by file depending on what else is in it: the group stays the top folder."""
        (self.ws / ".gitignore").write_text("*.pt\n")
        self.put("models/x.txt", 1)
        self.git("add", ".gitignore", "models/x.txt")
        self.put("models/ck/a.pt", 20)
        self.assertEqual(self.sizes(), {"models": 20})
        self.put("models/ck/notes.md", 1)   # untracked: git now lists models/ck/a.pt on its own
        self.assertEqual(self.sizes(), {"models": 20})

    def test_runs_that_each_track_a_config_are_one_group_and_add_up(self):
        (self.ws / ".gitignore").write_text("*.pt\n")
        self.put("exp/r1/config.yaml", 1)
        self.put("exp/r2/config.yaml", 1)
        self.git("add", ".gitignore", "exp")
        self.put("exp/r1/a.pt", 10)
        self.put("exp/r2/a.pt", 10)
        self.assertEqual(self.sizes(least=15), {"exp": 20}, "each run under the threshold, together over it")

    def test_the_cap_holds_inside_a_group_listed_file_by_file(self):
        (self.ws / ".gitignore").write_text("*.pt\n")
        self.put("ck/.gitkeep", 0)
        self.git("add", ".gitignore", "ck/.gitkeep")
        for i in range(50):
            self.put(f"ck/{i}.pt", 1)
        got = self.answer(least=0, cap=5)
        self.assertTrue(got["capped"])
        self.assertLess(got["found"][0]["bytes"], 50)

    def test_a_folder_made_again_higher_up_leaves_its_entries_out(self):
        (self.ws / ".gitignore").write_text("dist/assets/\n")
        self.put("dist/.gitkeep", 0)
        self.git("add", ".gitignore", "dist/.gitkeep")
        self.put("dist/assets/big.js", 100)
        self.assertEqual(self.sizes(least=5), {})

    def test_folders_count_toward_the_cap_and_a_cap_is_said(self):
        (self.ws / ".gitignore").write_text("empty/\n")
        self.git("add", ".gitignore")
        for i in range(50):
            (self.ws / "empty" / f"d{i}").mkdir(parents=True)
        (self.ws / "empty" / "d0" / "f").write_bytes(b"x")
        self.assertTrue(self.answer(least=0, cap=5)["capped"])

    def test_what_the_platform_names_is_left_out_before_grouping(self):
        """Declared data, another project's or the tools' folder: not counted for the folder that holds it."""
        (self.ws / ".gitignore").write_text("data/*/\n")
        self.put("data/README", 1)
        self.git("add", ".gitignore", "data/README")
        self.put("data/raw/a.bin", 100)
        self.put("data/new/a.bin", 20)
        self.assertEqual(self.answer(skip=["data/raw"])["found"], [{"path": "data", "bytes": 20}])
        (self.ws / ".gitignore").write_text("data/\n")
        self.assertEqual(self.answer(least=5, skip=["data/raw", "data/new"])["found"], [], "a folder ignored whole")

    def test_a_declared_file_is_not_counted(self):
        (self.ws / ".gitignore").write_text("data/\n")
        self.git("add", ".gitignore")
        self.put("data/db.sqlite", 100)
        self.put("data/other.bin", 20)
        self.put("data/x.tmp", 100)   # a name made again, met in the walk
        self.assertEqual(self.answer(skip=["data/db.sqlite"])["found"], [{"path": "data", "bytes": 20}])

    def test_the_first_group_turns_each_night(self):
        (self.ws / ".gitignore").write_text("a/\nb/\n")
        self.git("add", ".gitignore")
        self.put("a/x", 20)
        self.put("b/x", 20)
        self.assertEqual([x["path"] for x in self.answer(start=0)["found"]], ["a", "b"])
        self.assertEqual([x["path"] for x in self.answer(start=1)["found"]], ["b", "a"])


class Ignored(Base):
    """The platform's side: the job's answer read as data, the tools', other projects' and declared folders left out,
    one letter per path."""

    def setUp(self):
        super().setUp()
        self.ws = self.home / "workspace" / "voice"
        self.ws.mkdir(parents=True)

    def found(self, answer, projects=None, entries=(), tools=()):
        cd = load_check()
        projects = projects or {"voice": self.doc()}
        with mock.patch("project_git.data", side_effect=lambda project, *a: answer if project == "voice" else []) as job, \
                mock.patch("policy.protect", return_value=[{"name": t, "tree": True} for t in tools]), \
                mock.patch("worktrees._agent_folders", return_value=[]):
            out = cd.ignored_candidates(projects, list(entries))
        return out, job

    def test_what_the_job_found_is_asked_about(self):
        out, job = self.found({"found": [{"path": "results", "bytes": 60 << 20}, {"path": "rates.db", "bytes": 70 << 20}],
                               "capped": False})
        self.assertEqual(out, [("voice", self.ws.resolve() / "results"), ("voice", self.ws.resolve() / "rates.db")])
        self.assertEqual((job.call_args.args[0], job.call_args.args[2]), ("voice", "ignored-sizes"))

    def test_tools_other_projects_and_declared_ones_are_not(self):
        projects = {"voice": self.doc(data=[{"path": "~/workspace/voice/kept", "what": "results"}]),
                    "inner": {"name": "inner", "paths": {"workspace": "~/workspace/voice/inner"}}}
        (self.ws / "inner").mkdir()
        declared = pd.entries({"voice": projects["voice"]})
        answer = [{"path": p, "bytes": 60 << 20} for p in (".tool", ".hub-run", "inner", ".tool/worktrees/x", "inner/data", "kept",
                                                            "kept/sub")]
        answer += [{"path": "small", "bytes": 1}, {"path": "../escape", "bytes": 60 << 20}, {"path": "/abs", "bytes": 60 << 20},
                   "junk", {"path": 3, "bytes": 1}]
        answer += [{"path": ".", "bytes": 60 << 20}, {"path": "a/b", "bytes": 60 << 20}]   # the job answers top names only
        out, job = self.found({"found": answer}, projects=projects, entries=declared, tools=(".tool",))
        self.assertEqual(out, [])
        import json
        sent_skip = json.loads(next(c.args[-1] for c in job.call_args_list if c.args[0] == "voice"))
        self.assertTrue({".tool", ".hub-run", "inner", "kept"} <= set(sent_skip), sent_skip)
        self.assertEqual(self.found(answer)[0], [], "an answer that isn't the job's shape is nothing")

    def test_a_folder_holding_a_declared_one_is_still_asked_about(self):
        projects = {"voice": self.doc(data=[{"path": "~/workspace/voice/runs/kept", "what": "results"}])}
        declared = pd.entries(projects)
        out, _job = self.found({"found": [{"path": "runs", "bytes": 60 << 20}]}, projects=projects, entries=declared)
        self.assertEqual(out, [("voice", self.ws.resolve() / "runs")])

    def test_a_project_whose_job_fails_is_skipped_and_said(self):
        import io
        import contextlib
        import project_git
        cd = load_check()
        buf = io.StringIO()
        with mock.patch("project_git.data", side_effect=project_git.Unavailable("refused")), \
                mock.patch("worktrees._agent_folders", return_value=[]), contextlib.redirect_stdout(buf):
            self.assertEqual(cd.ignored_candidates({"voice": self.doc()}, []), [])
        self.assertIn("refused", buf.getvalue())

    def test_the_platforms_own_project_is_never_scanned(self):
        cd = load_check()
        with mock.patch("project_git.data", return_value=[]) as job, \
                mock.patch.object(cd.hubconf, "hub_project", return_value="voice"):
            cd.ignored_candidates({"voice": self.doc()}, [])
        job.assert_not_called()

    def test_main_sends_the_ignored_text_once_per_path(self):
        import json
        cd = load_check()
        state = self.tmp / "state.json"
        sent = []
        path = self.ws.resolve() / "results"
        with mock.patch.object(cd, "STATE", state), mock.patch.object(cd.hubconf, "projects", return_value={"voice": self.doc()}), \
                mock.patch.object(cd.backup, "owner_included", return_value=[]), \
                mock.patch.object(cd, "candidates", return_value=[]), \
                mock.patch.object(cd, "ignored_candidates", return_value=[("voice", path)]), \
                mock.patch.object(cd.alert, "open_keys", return_value=[]), \
                mock.patch.object(cd.alert, "_hubbus", side_effect=lambda *a: sent.append(a) or True):
            cd.main([])
            cd.main([])
        self.assertEqual(len(sent), 1, "asked once")
        self.assertIn(cd.ask_ignored_text("voice", path), sent[0])
        self.assertIn(str(path), json.loads(state.read_text())["asked"])

    def test_at_most_a_few_new_letters_a_night_per_project(self):
        cd = load_check()
        sent = []
        many = [("voice", self.ws.resolve() / f"r{i}") for i in range(10)]
        with mock.patch.object(cd, "STATE", self.tmp / "state.json"), \
                mock.patch.object(cd.hubconf, "projects", return_value={"voice": self.doc()}), \
                mock.patch.object(cd.backup, "owner_included", return_value=[]), \
                mock.patch.object(cd, "candidates", return_value=[]), \
                mock.patch.object(cd, "ignored_candidates", return_value=many), \
                mock.patch.object(cd.alert, "open_keys", return_value=[]), \
                mock.patch.object(cd.alert, "_hubbus", side_effect=lambda *a: sent.append(a) or True):
            cd.main([])
            self.assertEqual(len(sent), cd.ASK_PER_NIGHT)
            cd.main([])
            self.assertEqual(len(sent), 2 * cd.ASK_PER_NIGHT, "the rest on the next nights")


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
            self.assertEqual([x for x in backup.excludes() if x not in backup.switch_excludes()], [f"{d.resolve()}/models"])
            self.assertTrue(backup.covers(d / "rec.wav"))
            self.assertFalse(backup.covers(d / "models" / "m.pt"))


if __name__ == "__main__":
    unittest.main()
