"""A project's packages lent to its branch calls (bin/delegate_setup.py; docs/design/delegated-branches.md, "The
project's packages in an export"), on a scratch repo with a stand-in for uv: what is fetched and kept, the copy a run
gets, and on macOS the environment built under the real test profile.

    bin/py -m unittest tests.test_delegate_setup
"""
import fcntl
import os
import pathlib
import shutil
import subprocess
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
import delegate  # noqa: E402
import delegate_chain as dc  # noqa: E402
import delegate_setup as ds  # noqa: E402
import delegate_tests as dt  # noqa: E402
import hubconf  # noqa: E402
import isolation  # noqa: E402
import policy  # noqa: E402
from test_delegate import PROJECT, Base  # noqa: E402

DECLARED = ds.declared
# as uv leaves its cache: an empty .git marker, absolute links; and an environment whose tool runs from the cache
UV = r'''#!/bin/sh
echo run >> "$UV_CACHE_DIR/../runs" 2>/dev/null || { mkdir -p "$UV_CACHE_DIR"; echo run >> "$UV_CACHE_DIR/../runs"; }
[ -e fail ] && { echo no such package; exit 3; }
[ -e evil ] && { mv "$UV_CACHE_DIR/.." "$TMPDIR/was"; ln -s "$(cat evil)" "$TMPDIR/setup"; exit 0; }
mkdir -p "$UV_CACHE_DIR/archive/a" "$UV_CACHE_DIR/sdists" "$UV_PYTHON_INSTALL_DIR"
: > "$UV_CACHE_DIR/sdists/.git"
[ -e "$UV_CACHE_DIR/link" ] || ln -s "$UV_CACHE_DIR/archive/a" "$UV_CACHE_DIR/link"
[ -e repo ] && mkdir -p "$UV_CACHE_DIR/r/objects" "$UV_CACHE_DIR/r/refs" && : > "$UV_CACHE_DIR/r/HEAD"
mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"
printf '#!/bin/sh\necho "tool $* $UV_OFFLINE"\n' > "$UV_PYTHON_INSTALL_DIR/tool"
chmod +x "$UV_PYTHON_INSTALL_DIR/tool"
ln -sf "$UV_PYTHON_INSTALL_DIR/tool" "$UV_PROJECT_ENVIRONMENT/bin/tool"
'''


class SetupBase(Base):
    def extra(self):
        (self.repo / "pyproject.toml").write_text("[project]\n")

    def setUp(self):
        super().setUp()
        self.tmp = self.tmp.resolve()
        self.uv = self.tmp / "tools" / "uv"
        self.uv.parent.mkdir()
        self.uv.write_text(UV)
        self.uv.chmod(0o755)
        self.command = "uv sync --frozen"
        for target, attr, value in ((ds, "root", lambda p: self.tmp / "cache" / p), (ds, "_uv", lambda: self.uv),
                                    (ds, "declared", lambda p: self.command), (ds, "FREE_MIN", 0)):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.top = ds.root(PROJECT)

    def prepare(self, **kw):
        return ds.prepare(PROJECT, self.repo, **kw)

    def commit(self, **files):
        for rel, text in files.items():
            (self.repo / rel).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "c")


class Prepare(SetupBase):
    def test_nothing_declared_nothing_lent(self):
        self.command = None
        self.assertIsNone(self.prepare())
        self.assertFalse(self.top.exists())

    def test_the_command_is_the_registrys(self):
        import registry
        with mock.patch.object(registry, "refresh", lambda: {"projects": {"p": {"test_setup": "uv sync"}, "q": {}}}):
            self.assertEqual([DECLARED(p) for p in ("p", "q", "r")], ["uv sync", None, None])

    def test_fetched_once_and_fit_to_lend(self):
        got = self.prepare()
        self.assertEqual((got.why, got.commit), (None, self.base))
        folder = self.top / got.name
        self.assertEqual(delegate.problems(folder), [], "no .git, no absolute link")
        self.assertEqual(os.readlink(folder / "uv" / "link"), "archive/a")
        self.assertTrue((folder / "bin" / "uv").is_file())
        self.assertEqual(self.prepare().name, got.name)
        self.commit(**{"top.txt": "other\n"})
        self.assertEqual(self.prepare().name, got.name, "a commit that changes no package")
        self.assertEqual((folder / "runs").read_text(), "run\n")
        self.commit(**{"pyproject.toml": "[project]\nx = 1\n"})
        self.assertNotEqual(self.prepare().name, got.name)

    def test_what_the_command_names_is_in_the_key(self):
        def key():
            return self.prepare().name.split("-")[0]
        self.commit(**{"tool.sh": "true\n", "requirements-dev.txt": "a\n"})
        self.command = "uv sync && sh ./tool.sh"
        seen = [key()]
        for f in ("tool.sh", "requirements-dev.txt"):
            self.commit(**{f: "true\ntrue\n"})
            seen.append(key())
        self.assertEqual(len(set(seen)), 3)

    def test_those_of_a_project_that_declares_none_any_more_go(self):
        with mock.patch.object(hubconf, "test_setup_base", lambda: self.top.parent):
            name = self.prepare().name
            ds.tidy()
            self.assertTrue((self.top / name).is_dir())
            self.command = None
            fd = ds.hold(PROJECT, name)
            ds.tidy()
            self.assertTrue((self.top / name).is_dir(), "a call holds it")
            os.close(fd)
            ds.tidy()
            self.assertFalse(self.top.exists())

    def test_the_commit_a_call_began_with(self):
        first = self.prepare()
        self.commit(**{"pyproject.toml": "[project]\nx = 1\n"})
        self.assertEqual(self.prepare(commit=first.commit).name, first.name)

    def test_what_fails_says_why_and_leaves_nothing(self):
        for name, word in (("fail", "no such package"), ("repo", "uv/r")):
            self.commit(**{name: "x\n"})
            got = self.prepare()
            self.assertIsNone(got.name)
            self.assertIn(word, got.why)
            self.assertEqual([p.name for p in self.top.iterdir() if p.name not in ("inuse", "build.lock", "build.log")], [])
            self.git("rm", "-q", name)
            self.git("commit", "-qm", "gone")

    def test_the_oldest_go_and_a_held_one_stays(self):
        names = []
        for i in range(4):
            self.commit(**{"pyproject.toml": f"x = {i}\n"})
            names.append(self.prepare().name)
            os.utime(self.top / names[-1], (i + 1, i + 1))
            if i == 0:
                fd = ds.hold(PROJECT, names[0])
                self.addCleanup(os.close, fd)
        (self.top / ".part-left").mkdir()
        ds._prune(PROJECT)
        self.assertEqual(set(ds._names(PROJECT)), {names[0], names[2], names[3]})
        self.assertFalse((self.top / ".part-left").exists())
        self.assertIsNone(ds.hold(PROJECT, names[1]), "gone")

    def test_one_build_at_a_time(self):
        self.prepare()
        with open(self.top / "build.lock") as f, mock.patch.object(ds, "SETUP_S", 0):
            fcntl.flock(f, fcntl.LOCK_EX)
            self.commit(**{"pyproject.toml": "y\n"})
            self.assertIsNone(self.prepare().name)


class Lent(SetupBase):
    def test_a_copy_of_its_own_and_its_environment(self):
        x = self.export()
        env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": "/platform"}
        self.assertEqual(policy.setup_env(env, x.tmp), env, "nothing lent, nothing changed")
        ds.lay(PROJECT, None, x.tmp)
        ds.lay(PROJECT, ds.Setup(None, why="x"), x.tmp)
        self.assertEqual(list(x.tmp.iterdir()), [])
        got = self.prepare()
        ds.lay(PROJECT, got, x.tmp)
        out = policy.setup_env(env, x.tmp)
        self.assertEqual(out["PATH"], f"{x.tmp}/setup/bin:/usr/bin:/bin")
        self.assertEqual((out["UV_OFFLINE"], out["UV_LOCKED"], out["UV_CACHE_DIR"]), ("1", "1", f"{x.tmp}/setup/uv"))
        self.assertNotIn("PYTHONPATH", out)
        a, b = x.tmp / "setup" / "uv" / "archive", self.top / got.name / "uv" / "archive"
        (a / "mine").write_text("x")
        self.assertFalse((b / "mine").exists(), "nothing a run writes gets back")

    def test_gone_before_the_run_is_read(self):
        x = self.export()
        ds.lay(PROJECT, self.prepare(), x.tmp)
        (x.tmp / "setup" / "uv" / ".git").write_text("")
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "f").write_text("x")
        (x.tmp / "venv").symlink_to(outside)
        with self.assertRaises(delegate.Refused):
            self.read(x)
        ds.drop(x.tmp)
        self.read(x)
        self.assertTrue((outside / "f").exists(), "a link isn't followed")

    @unittest.skipIf(isolation.test_refusal(), "no test profile here")
    def test_the_agents_environment_is_built_under_the_test_profile(self):
        x = self.export()
        with mock.patch.object(policy, "project_paths", lambda index: {}):
            ds.ready(PROJECT, self.prepare(), x)
        self.assertEqual(delegate.problems(x.tmp), [], "the scan before a run passes")
        env = policy.setup_env({"PATH": "/usr/bin:/bin"}, x.tmp, built=True)

        def sh(command):
            r = subprocess.run(["/bin/sh", "-c", command], env=env, cwd=x.path, capture_output=True, text=True)
            return r.returncode, r.stdout.strip(), r.stderr
        self.assertEqual(sh("uv run --group dev --extra=x -q tool -n 4 a")[:2], (0, "tool -n 4 a"))
        self.assertEqual(sh("uv run -- tool b")[:2], (0, "tool b"))
        for refused in ("uv add x", "uv run", "uv run --project /x tool", "uv run --directory=b tool",
                        "uv run --env-file .env tool", "uv run --with x tool", "uv run -w x tool"):
            self.assertEqual(sh(refused)[0], 2, refused)

    @unittest.skipIf(isolation.test_refusal(), "no test profile here")
    def test_a_build_that_links_the_copy_elsewhere_reaches_nothing(self):
        got = self.prepare()
        victim = self.tmp / "victim"
        (victim / "uv").mkdir(parents=True)
        (victim / "uv" / "f").write_text("mine")
        self.commit(evil=f"{victim}\n")
        x = delegate.make(PROJECT, self.repo, self.git("rev-parse", "main").strip())
        self.addCleanup(delegate.remove, x.path)
        with self.assertRaises(OSError):
            ds.ready(PROJECT, got, x)
        self.assertEqual([str(p.relative_to(victim)) for p in sorted(victim.rglob("*"))], ["uv", "uv/f"])
        self.assertEqual([p.name for p in x.tmp.iterdir() if p.name in ("setup", "venv")], [])

    @unittest.skipIf(isolation.test_refusal(), "no test profile here")
    def test_an_environment_that_cant_be_built_says_why(self):
        self.commit(**{"fail": "x\n"})
        got = self.prepare(commit=self.base)
        x = delegate.make(PROJECT, self.repo, self.git("rev-parse", "main").strip())
        self.addCleanup(delegate.remove, x.path)
        with self.assertRaises(OSError) as e:
            ds.ready(PROJECT, got, x)
        self.assertIn("no such package", e.exception.strerror)
        self.assertFalse((x.tmp / "setup").exists())


class InACall(SetupBase):
    def chain(self):
        with mock.patch.object(dc, "DIR", self.tmp / "state"), \
                mock.patch.object(hubconf, "workspace", lambda p: self.repo):
            f = dc.folder_of(PROJECT, "r1")
            if not f.exists():
                dc.create(PROJECT, "r1", "implement", "b", self.base, {"tier": "strong", "paths": [], "review": "r"})
            return dc.Chain(f)

    def lend(self):
        c = self.chain()
        c.lend()
        if c.setup_fd is not None:
            self.addCleanup(os.close, c.setup_fd)
        return c

    def test_a_restart_goes_on_with_the_ones_the_call_began_with(self):
        a = self.lend()
        self.commit(**{"pyproject.toml": "moved on\n"})
        self.command = "uv sync --group other"
        self.assertEqual(self.lend().setup, a.setup)
        shutil.rmtree(self.top / a.setup.name)
        b = self.lend().setup
        self.assertEqual((b.commit, b.name.split("-")[0]), (a.setup.commit, a.setup.name.split("-")[0]), "made again")
        self.assertEqual(self.chain().result()["setup"], {"ready": True, "why": None})

    def test_an_agent_that_cant_have_them_still_works(self):
        c = self.lend()
        x = self.export()
        with mock.patch.object(ds, "ready", side_effect=OSError(0, "no egg")), \
                mock.patch.object(dc.Chain, "pinned", lambda c: None), \
                mock.patch.object(dc, "checked", lambda *a: None), \
                mock.patch.object(dc.proc_tree, "sweep", lambda *a, **k: None), \
                mock.patch.object(dc.subprocess, "Popen") as popen:
            c.s["runtime"] = None
            popen.return_value.communicate.return_value = ('{"result": "did it"}', "")
            popen.return_value.poll.return_value = 0
            self.assertEqual(c.agent(x, "p", 0), "did it")
        self.assertEqual(c.result()["setup"], {"ready": True, "why": "no egg"})

    def test_none_declared_or_none_to_be_had(self):
        self.command = None
        c = self.lend()
        self.assertEqual((c.setup, c.s["setup"], c.result()["setup"]), (None, {}, None))

    def test_a_failure_is_in_the_result_and_not_tried_again(self):
        self.commit(**{"fail": "x\n"})
        c = self.lend()
        self.assertFalse(c.result()["setup"]["ready"])
        self.assertIn("no such package", c.result()["setup"]["why"])
        with mock.patch.object(ds, "prepare", side_effect=AssertionError):
            self.assertIsNone(self.lend().setup.name)

    def test_an_outcome_without_the_packages_isnt_kept(self):
        bx = delegate.Export(self.tmp / "b", self.tmp / "bt", "c" * 40, {}, {"a": "f:1:-"}, ())
        ran = []

        def run_tier(*a, **k):
            ran.append(a[-1])
            return dt.TierRun("t", "fail", None, "the end")
        with mock.patch.object(hubconf, "STATE", self.tmp / "st"), mock.patch.object(dt, "run_tier", run_tier):
            def grade(setup):
                return dt._grade_tier("p", "/r", "b", "r", {"tier": "t"}, [], bx, self.tmp, 60, (), setup)
            self.assertEqual(grade(ds.Setup(None, why="x"))["tail"], "the end")
            grade(ds.Setup(None, why="x"))
            self.assertEqual(len(ran), 2)
            for name in ("k-1", "k-1", "k-2"):
                grade(ds.Setup(name))
            self.assertEqual([s.name for s in ran[2:]], ["k-1", "k-2"])


if __name__ == "__main__":
    unittest.main()
