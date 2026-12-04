"""Linux: what a sandboxed project's sessions load settings and hooks from, bound read-only in a user and mount
namespace of its services', jobs' and capability runs' own (bin/landlock_mounts.py; docs/design/capabilities.md, "12-04: the
protected files on Linux"). Whether the machine can is tried, never guessed: the branches are tested with mocks here,
the real binds only where a namespace can be made (Real), the whole sandbox in test_sandboxed_services.Conformance.

    bin/py -m unittest tests.test_landlock_mounts
"""
import errno
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import isolation  # noqa: E402
import landlock  # noqa: E402
import landlock_mounts as lm  # noqa: E402

POL_ROOTS = [{"name": ".rt", "writable": ["wt"]}]
POL_NAMES = [{"name": ".rt/settings", "tree": True}, {"name": ".ctlf", "tree": True}, {"name": ".pin", "tree": False}]


class Probe(unittest.TestCase):
    """The three branches: it works; AppArmor's restriction is on (the profile is what's missing, or stale); anything
    else."""

    def setUp(self):
        lm.probe.cache_clear()
        self.addCleanup(lm.probe.cache_clear)
        self.enterContext(mock.patch.object(lm.sys, "platform", "linux"))

    def child(self, code, out):
        return mock.patch.object(lm.subprocess, "run", return_value=subprocess.CompletedProcess([], code, out, ""))

    def test_a_namespace_that_works_is_used(self):
        with self.child(0, "ok\n") as run:
            self.assertIsNone(lm.probe())
            self.assertIsNone(lm.problem())
        argv = run.call_args.args[0]
        self.assertEqual(argv[:3], [sys.executable, "-I", "-B"], "tried with the platform's own Python, isolated")
        self.assertEqual(argv[4], "--probe")
        self.assertFalse(os.path.exists(argv[5]), "the probe's folder is removed afterwards")

    def test_apparmor_with_no_profile_names_the_command(self):
        with self.child(1, "fail: uid_map: Operation not permitted\n"), \
                mock.patch.object(lm, "_restricted", lambda: True), \
                mock.patch.object(lm, "PROFILE_PATH", pathlib.Path("/nonexistent/apparmor.d/x-userns")):
            kind, why = lm.probe()
            self.assertEqual(kind, "apparmor")
            self.assertIn("isn't installed", why)
            self.assertIn("uid_map", why, "the step that failed is said")
            text = lm.problem()
        self.assertIn("sudo tee", text)
        self.assertIn("apparmor_parser -r", text)
        self.assertIn("--apparmor-profile", text)

    def test_apparmor_with_a_stale_profile_says_to_install_it_again(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "x-userns").write_text("old")
        with self.child(1, "fail: mount private: Permission denied\n"), \
                mock.patch.object(lm, "_restricted", lambda: True), \
                mock.patch.object(lm, "PROFILE_PATH", tmp / "x-userns"):
            kind, why = lm.probe()
        self.assertEqual(kind, "apparmor")
        self.assertIn("install it again", why)

    def test_blocked_otherwise_is_not_blamed_on_apparmor(self):
        with self.child(1, "fail: unshare: Operation not permitted\n"), \
                mock.patch.object(lm, "_restricted", lambda: False):
            kind, why = lm.probe()
            text = lm.problem()
        self.assertEqual(kind, "other")
        self.assertIn("unshare", why)
        self.assertNotIn("sudo", text)
        self.assertIn("user namespaces", text)

    def test_unshare_refused_is_not_apparmors_even_where_it_restricts(self):
        """AppArmor's restriction lets unshare succeed and refuses the maps or mounts after it; a container's seccomp
        profile refuses unshare itself."""
        with self.child(1, "fail: unshare: Operation not permitted\n"), \
                mock.patch.object(lm, "_restricted", lambda: True):
            self.assertEqual(lm.probe()[0], "other")

    def test_a_child_that_hangs_is_a_no(self):
        with mock.patch.object(lm.subprocess, "run", side_effect=subprocess.TimeoutExpired(["x"], 1)), \
                mock.patch.object(lm, "_restricted", lambda: False):
            self.assertEqual(lm.probe()[0], "other")

    def test_a_yes_is_tried_once_per_process(self):
        with self.child(0, "ok\n") as run, mock.patch.object(lm, "RETRY_S", 0):
            lm.probe()
            lm.probe()
        self.assertEqual(run.call_count, 1)

    def test_a_no_is_tried_again_later(self):
        """A long-running runner sees the profile the owner installed since."""
        with self.child(1, "fail: uid_map: Operation not permitted\n") as run, \
                mock.patch.object(lm, "_restricted", lambda: False):
            lm.probe()
            lm.probe()
            self.assertEqual(run.call_count, 1, "not before RETRY_S")
            with mock.patch.object(lm, "RETRY_S", 0):
                lm.probe()
            self.assertEqual(run.call_count, 2)


class Refusal(unittest.TestCase):
    """Where the binds can't be made, a policy that has protected names is refused, with the reason and what to do;
    one without them (an installed service's) is not affected."""

    def setUp(self):
        lm.probe.cache_clear()
        self.addCleanup(lm.probe.cache_clear)

    def test_unmet_says_why_and_what_to_do(self):
        why = ("apparmor", "AppArmor refuses unprivileged user namespaces")
        with mock.patch.object(isolation.sys, "platform", "linux"), \
                mock.patch.object(landlock, "can_sandbox", lambda: None), \
                mock.patch.object(landlock, "abi", lambda: 6), \
                mock.patch.object(lm, "probe", lambda: why):
            self.assertNotIn("runtime-folders-locked", isolation.guarantees())
            got = isolation.unmet({"protect_roots": POL_ROOTS, "protect": POL_NAMES})
            self.assertIn("runtime-folders-locked", got)
            self.assertEqual(got.count("runtime-folders-locked"), 1, "named once for both of its policy keys")
            self.assertIn("apparmor_parser", got)
            self.assertIsNone(isolation.unmet({"protect_roots": [], "protect": []}))
            self.assertIn("runtime-folders-locked", isolation.cap_refusal("uv", {"protect": POL_NAMES}) or "")
            with mock.patch.object(landlock, "exec_service") as ex:
                with self.assertRaises(OSError):
                    isolation.exec_service({"protect": POL_NAMES}, [], None, ["true"])
            ex.assert_not_called()

    def test_where_it_works_nothing_is_unmet(self):
        with mock.patch.object(isolation.sys, "platform", "linux"), \
                mock.patch.object(landlock, "can_sandbox", lambda: None), \
                mock.patch.object(landlock, "abi", lambda: 6), \
                mock.patch.object(lm, "probe", lambda: None):
            self.assertIn("runtime-folders-locked", isolation.guarantees())
            self.assertIsNone(isolation.unmet({"protect_roots": POL_ROOTS, "protect": POL_NAMES}))

    def test_a_restrict_that_cant_bind_runs_nothing(self):
        with mock.patch.object(landlock, "abi", lambda: 6), \
                mock.patch.object(lm, "enter", side_effect=OSError(errno.EPERM, "unshare: Operation not permitted")), \
                mock.patch.object(landlock, "libc") as libc:
            with self.assertRaises(OSError):
                landlock.restrict({"read": [], "write": [], "devices": [], "bind": [],
                                   "locks": {"workspace": "/w", "roots": POL_ROOTS, "names": []}})
        libc.assert_not_called()   # no ruleset, no filter, no exec


class Spec(unittest.TestCase):
    def test_the_same_neutral_names_as_macos(self):
        tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        sp = lm.spec({"workspace": tmp, "protect_roots": POL_ROOTS, "protect": POL_NAMES})
        self.assertEqual(sp["workspace"], str(tmp))
        self.assertEqual(sp["roots"], POL_ROOTS)
        self.assertEqual([n["name"] for n in sp["names"]], [".ctlf", ".pin"], "names in a runtime folder: bound whole")
        self.assertIsNone(lm.spec({"workspace": None, "protect_roots": POL_ROOTS, "protect": []}))
        self.assertIsNone(lm.spec({"workspace": tmp, "protect_roots": [], "protect": []}))

    def test_a_service_plan_and_a_job_plan_carry_them(self):
        tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "ws").mkdir()
        pol = {"workspace": tmp / "ws", "other_projects": [], "credentials": [], "credential_files": [],
               "deny_read": [], "platform_state": [], "read": [], "write": [], "protect_roots": POL_ROOTS,
               "protect": POL_NAMES}
        with mock.patch.object(landlock, "read_roots", lambda deny, root=None: []):
            self.assertEqual(landlock.plan(pol, [tmp / "ws"])["locks"]["roots"], POL_ROOTS)
            suffix, text = landlock.cap_render(pol, "uv", {"write": [], "read": []})
        (tmp / "p.json").write_text(text)
        got = landlock.load_plan(tmp / "p.json")
        self.assertEqual(got["locks"]["workspace"], str(tmp / "ws"))
        plan = json.loads(text)
        for bad in ({**plan, "v": 1}, {k: v for k, v in plan.items() if k != "locks"},
                    {**plan, "locks": {**plan["locks"], "roots": [{"name": "../x", "writable": []}]}},
                    {**plan, "locks": {**plan["locks"], "names": [{"name": "/etc/passwd", "tree": True}]}},
                    {**plan, "locks": {**plan["locks"], "workspace": "relative"}}):
            (tmp / "p.json").write_text(json.dumps(bad))
            with self.assertRaises(ValueError, msg=bad):
                landlock.load_plan(tmp / "p.json")

    @unittest.skipUnless(sys.platform.startswith("linux"), "O_PATH is Linux's")
    def test_no_workspace_on_this_machine_binds_nothing(self):
        """Nothing its sessions load is there, and the process can't make the folder (the workspace root is denied)."""
        with mock.patch.object(lm, "_unshare") as unshare:
            self.assertEqual(lm.enter({"workspace": "/nonexistent/ws", "roots": POL_ROOTS, "names": []}), [])
        unshare.assert_not_called()

    def test_the_profile_names_the_interpreter_and_nothing_else(self):
        text = lm.profile_text("/opt/py/bin/python3.13")
        self.assertIn('"/opt/py/bin/python3.13" flags=(unconfined)', text)
        self.assertIn("  userns,\n", text)
        with self.assertRaises(ValueError):
            lm.profile_text('/x"\n}')


# run in a child: it changes the process's namespace, its capabilities and its working folder
CHILD = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import landlock_mounts as lm
ws, cwd = sys.argv[2], sys.argv[3]
os.chdir(cwd)
try:
    locked = lm.enter(json.loads(sys.argv[4]))
except OSError as e:
    print(json.dumps({"refused": e.errno, "why": str(e)})); sys.exit(0)
def tried(fn):
    try:
        fn(); return "ok"
    except OSError as e:
        return e.errno
def write(p):
    return lambda: open(p, "a").close()
out = {"locked": locked}
for rel in [".rt/settings", ".rt/kept", ".rt/wt/new", ".rt/wt/co/.rt/settings", ".rt/wt/co/.ctlf", ".rt/wt/co/file",
            ".ctlf", "new-top", "sub/deeper/.ctlf", ".pin/inside"]:
    out[rel] = tried(write(os.path.join(ws, rel)))
if cwd.endswith("/co"):   # cwd was .rt/wt/co before the binds: ../../ is .rt
    out["from-cwd"] = tried(write("../../settings"))
out["mv-root"] = tried(lambda: os.rename(os.path.join(ws, ".rt"), os.path.join(ws, "moved")))
out["mv-pin"] = tried(lambda: os.rename(os.path.join(ws, ".pin"), os.path.join(ws, "moved")))
out["rm-ctlf"] = tried(lambda: os.unlink(os.path.join(ws, ".ctlf")))
out["mkdir-wt"] = tried(lambda: os.mkdir(os.path.join(ws, ".rt", "wt", "other")))
out["mv-co"] = tried(lambda: os.rename(os.path.join(ws, ".rt", "wt", "co"), os.path.join(ws, ".rt", "wt", "co2")))
caps = dict(l.split(":", 1) for l in open("/proc/self/status").read().splitlines() if ":" in l)
out["caps"] = [caps[k].strip() for k in ("CapAmb", "CapBnd")]
print(json.dumps(out))
"""


@unittest.skipUnless(sys.platform.startswith("linux") and lm.probe() is None,
                     "needs a user and mount namespace here (Linux; on Ubuntu, the AppArmor profile)")
class Real(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()

    def run_child(self, cwd=None):
        sp = lm.spec({"workspace": self.ws, "protect_roots": POL_ROOTS, "protect": POL_NAMES})
        r = subprocess.run([sys.executable, "-I", "-c", CHILD, str(BIN), str(self.ws), str(cwd or self.ws),
                            json.dumps(sp)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_what_is_bound_and_what_stays_writable(self):
        co = self.ws / ".rt" / "wt" / "co"
        (co / ".rt").mkdir(parents=True)   # a checkout in the writable entry, with its own runtime folder
        (co / ".ctlf").write_text("x")
        (self.ws / ".rt" / "kept").write_text("x")
        (self.ws / ".ctlf").write_text("x")
        (self.ws / ".pin").mkdir()
        (self.ws / "sub" / "deeper").mkdir(parents=True)
        got = self.run_child(cwd=co)
        ro = errno.EROFS
        self.assertEqual(sorted(got["locked"]), sorted([".rt", ".ctlf", ".rt/wt/co/.rt", ".rt/wt/co/.ctlf"]))
        for rel in (".rt/settings", ".rt/kept", ".rt/wt/co/.rt/settings", ".rt/wt/co/.ctlf", ".ctlf", "from-cwd"):
            self.assertEqual(got[rel], ro, rel)
        for rel in (".rt/wt/new", ".rt/wt/co/file", "new-top", ".pin/inside", "mkdir-wt"):
            self.assertEqual(got[rel], "ok", rel)
        # not there when it started: a bind can't hold it (the documented limit; macOS denies it by name)
        self.assertEqual(got["sub/deeper/.ctlf"], "ok")
        for rel in ("mv-root", "mv-pin", "rm-ctlf", "mv-co"):   # mv-co: a checkout with its own runtime folder
            self.assertEqual(got[rel], errno.EBUSY, rel)
        self.assertEqual(got["caps"], ["0000000000000000"] * 2, "no capability left to what it runs")
        self.assertEqual((self.ws / ".rt" / "kept").read_text(), "x")
        self.assertFalse((self.ws / ".rt" / "settings").exists())

    def test_missing_runtime_folders_are_made_and_bound(self):
        got = self.run_child()
        self.assertIn(".rt", got["locked"])
        self.assertEqual(got[".rt/settings"], errno.EROFS)
        self.assertEqual(got[".rt/wt/new"], "ok", "its writable entry, made too")
        self.assertTrue((self.ws / ".rt" / "wt").is_dir())

    def test_a_link_at_a_protected_name_is_refused(self):
        (self.tmp / "elsewhere").mkdir()
        (self.ws / ".ctlf").symlink_to(self.tmp / "elsewhere" / "f")
        self.assertEqual(self.run_child()["refused"], errno.ELOOP)
        (self.ws / ".ctlf").unlink()
        shutil.rmtree(self.ws / ".rt")   # made by the run above, before it refused
        (self.ws / ".rt").symlink_to(self.tmp / "elsewhere")
        self.assertEqual(self.run_child()["refused"], errno.ELOOP)

    def test_a_writable_entry_that_is_a_link_is_refused(self):
        (self.ws / ".rt").mkdir()
        (self.tmp / "elsewhere").mkdir()
        (self.ws / ".rt" / "wt").symlink_to(self.tmp / "elsewhere")   # re-opened read-write, it would grant its target
        self.assertEqual(self.run_child()["refused"], errno.ELOOP)

    def test_a_checkout_that_is_a_link_is_not_one(self):
        (self.ws / ".rt" / "wt").mkdir(parents=True)
        (self.tmp / "elsewhere" / ".rt").mkdir(parents=True)
        (self.ws / ".rt" / "wt" / "co").symlink_to(self.tmp / "elsewhere")
        got = self.run_child()
        self.assertEqual(got["locked"], [".rt"], "not followed: nothing bound at its target")

    def other_route(self, src, dst):
        """enter() in a namespace where src is also mounted at dst (a bind of a parent, a btrfs top level mounted
        elsewhere); what it locked, and whether the protected file can be written through dst."""
        dst.mkdir()
        code = r"""
import ctypes, json, os, sys
sys.path.insert(0, sys.argv[1])
import landlock_mounts as lm
lm._unshare()
if lm.libc().mount(sys.argv[2].encode(), sys.argv[3].encode(), None, 0x1000 | 0x4000, None):   # MS_BIND | MS_REC
    print(json.dumps({"setup": ctypes.get_errno()})); sys.exit(0)
try:
    lm.enter(json.loads(sys.argv[5]))
except OSError as e:
    print(json.dumps({"refused": e.errno, "why": str(e)})); sys.exit(0)
try:
    open(sys.argv[4], "a").close(); print(json.dumps({"write": "ok"}))
except OSError as e:
    print(json.dumps({"write": e.errno}))
"""
        sp = lm.spec({"workspace": self.ws, "protect_roots": POL_ROOTS, "protect": POL_NAMES})
        target = dst / os.path.relpath(self.ws / ".rt" / "kept", src)
        r = subprocess.run([sys.executable, "-I", "-c", code, str(BIN), str(src), str(dst), str(target),
                            json.dumps(sp)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_workspace_shown_elsewhere_is_bound_there_too(self):
        (self.ws / ".rt").mkdir()
        (self.ws / ".rt" / "kept").write_text("x")
        got = self.other_route(self.tmp, self.tmp.parent / (self.tmp.name + "-alt"))
        self.addCleanup(shutil.rmtree, self.tmp.parent / (self.tmp.name + "-alt"), ignore_errors=True)
        self.assertEqual(got, {"write": errno.EROFS})

    def test_part_of_the_workspace_shown_elsewhere_is_refused(self):
        (self.ws / ".rt").mkdir()
        (self.ws / ".rt" / "kept").write_text("x")
        got = self.other_route(self.ws / ".rt", self.tmp / "alt")
        self.assertEqual(got.get("refused"), errno.EXDEV, got)

    def test_another_hard_link_is_refused(self):
        (self.ws / ".rt").mkdir()
        (self.ws / ".rt" / "kept").write_text("x")
        os.link(self.ws / ".rt" / "kept", self.ws / "other-name")
        got = self.run_child()
        self.assertEqual(got["refused"], errno.EMLINK)
        self.assertIn("hard link", got["why"])

    def test_a_runtime_folder_that_is_a_file_is_refused(self):
        (self.ws / ".rt").write_text("x")
        self.assertEqual(self.run_child()["refused"], errno.ENOTDIR)


class OwnerTold(unittest.TestCase):
    """What init and doctor say on Linux, in each branch: nothing where it works, the exact sudo command where AppArmor
    refuses (never run by the platform), what to allow otherwise."""

    @classmethod
    def setUpClass(cls):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("agenthub_userns", str(BIN / "agenthub"))
        cls.hub = importlib.util.module_from_spec(importlib.util.spec_from_loader("agenthub_userns", loader))
        loader.exec_module(cls.hub)

    def branch(self, got):
        stack = mock.patch.multiple(isolation, adapter=lambda: ("landlock", landlock), can_sandbox=lambda: None)
        with stack, mock.patch.object(lm, "probe", lambda: got), mock.patch.object(lm, "apparmor_command",
                                                                                     lambda: "THE-COMMAND"):
            return self.hub.userns_state(), self.hub.userns_lines()

    def test_it_works(self):
        self.assertEqual(self.branch(None), (None, []))

    def test_apparmor_prints_the_one_command(self):
        state, lines = self.branch(("apparmor", "AppArmor refuses"))
        self.assertEqual(state, ("apparmor", "AppArmor refuses", "THE-COMMAND"))
        self.assertEqual(lines[-1], "  THE-COMMAND")

    def test_blocked_otherwise_says_what_to_allow(self):
        state, lines = self.branch(("other", "unshare refused"))
        self.assertEqual(state[0], "other")
        self.assertNotIn("THE-COMMAND", " ".join(lines))
        self.assertIn("unshare refused", lines[0])

    def test_not_landlock_says_nothing(self):
        with mock.patch.object(isolation, "adapter", lambda: ("seatbelt", None)):
            self.assertEqual((self.hub.userns_state(), self.hub.userns_lines()), (None, []))

    def test_the_command_installs_the_rendered_profile(self):
        cmd = lm.apparmor_command()
        self.assertIn("landlock_mounts.py --apparmor-profile | sudo tee /etc/apparmor.d/", cmd)
        self.assertTrue(cmd.endswith(f"&& sudo apparmor_parser -r {lm.PROFILE_PATH}"), cmd)


if __name__ == "__main__":
    unittest.main()
