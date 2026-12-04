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
POL_NAMES = [{"name": ".rt/settings", "tree": True}, {"name": ".ctlf", "tree": True}, {"name": ".pin", "tree": False},
             {"name": ".agf", "tree": True}]
POL_FOLDERS = [".agf"]   # a protected name that is a folder (policy protect_folders): made empty where missing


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
        self.assertEqual(argv[4:], ["--probe"], "no folder of anyone's: it tries on a tmpfs of its own")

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

    def test_inside_another_sandboxs_user_namespace_says_to_run_it_outside(self):
        """Second cold review 1b: brunna test or merge-branch from a coding agent's bubblewrap (measured in the
        container: the nested namespace is refused by the AppArmor restriction; on Ubuntu its unpriv_bwrap profile
        takes every capability besides). No profile of the platform's helps there."""
        with self.child(1, "fail: uid_map: Permission denied\n"), \
                mock.patch.object(lm, "in_child_userns", lambda: True), \
                mock.patch.object(lm, "_restricted", lambda: True):
            kind, why = lm.probe()
            text = lm.problem()
        self.assertEqual(kind, "nested")
        self.assertIn("bubblewrap", why)
        self.assertNotIn("sudo", text)
        self.assertIn("outside that sandbox", text)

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
        self.assertEqual([n["name"] for n in sp["names"]], [".ctlf", ".pin", ".agf"], "names in a runtime folder: bound whole")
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
out["mv-ws"] = tried(lambda: os.rename(ws, ws + ".old"))
out["fds"] = len(os.listdir("/proc/self/fd"))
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

    def run_child(self, cwd=None, open_entries=True):
        """open_entries: the checkouts' folder writable (a capability run, the platform's work as the project);
        False: read-only whole (a service, a scheduled job)."""
        sp = lm.spec({"workspace": self.ws, "protect_roots": POL_ROOTS, "protect": POL_NAMES,
                      "protect_folders": POL_FOLDERS}, open_entries=open_entries)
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
        self.assertEqual(sorted(got["locked"]), sorted([".rt", ".ctlf", ".agf", ".rt/wt/co/.rt", ".rt/wt/co/.ctlf"]))
        for rel in (".rt/settings", ".rt/kept", ".rt/wt/co/.rt/settings", ".rt/wt/co/.ctlf", ".ctlf", "from-cwd"):
            self.assertEqual(got[rel], ro, rel)
        for rel in (".rt/wt/new", ".rt/wt/co/file", "new-top", ".pin/inside", "mkdir-wt"):
            self.assertEqual(got[rel], "ok", rel)
        # not there when it started: a bind can't hold it (the documented limit; macOS denies it by name)
        self.assertEqual(got["sub/deeper/.ctlf"], "ok")
        # mv-co: a checkout with its own runtime folder; mv-ws: the workspace itself (second cold review 2: where
        # the folder above it is writable it could be moved aside and made again)
        for rel in ("mv-root", "mv-pin", "rm-ctlf", "mv-co", "mv-ws"):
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
        self.assertEqual(got["locked"], [".rt", ".agf"], "not followed: nothing bound at its target")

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
        self.assertIn("hard links", got["why"])
        self.assertIn(".rt/kept", got["why"], "which file")
        self.assertIn("past its read-only bind", got["why"], "and why")

    def test_a_checkout_with_only_a_protected_file_is_pinned_too(self):
        """Blind review B1: a checkout whose only protected name is a file (no runtime folder of its own) can't be moved
        aside and replaced by one with a file of the process's own."""
        co = self.ws / ".rt" / "wt" / "co"
        co.mkdir(parents=True)
        (co / ".ctlf").write_text("x")
        got = self.run_child()
        self.assertEqual(got[".rt/wt/co/.ctlf"], errno.EROFS)
        self.assertEqual(got["mv-co"], errno.EBUSY)
        self.assertEqual(got[".rt/wt/co/file"], "ok", "the rest of the checkout stays writable")

    def test_a_services_checkouts_folder_is_read_only_whole(self):
        """Blind review B3: a service or scheduled job runs for long; a checkout made after it started would be
        writable for its whole life, so the checkouts' folder is read-only to it (its capability runs and the
        platform's own work as it keep it writable)."""
        co = self.ws / ".rt" / "wt" / "co"
        co.mkdir(parents=True)
        got = self.run_child(open_entries=False)
        for rel in (".rt/wt/new", ".rt/wt/co/file", "mkdir-wt", ".rt/settings"):
            self.assertEqual(got[rel], errno.EROFS, rel)
        self.assertEqual(got["new-top"], "ok")
        # a checkout made from outside after it started (by the platform or a session): read-only to it too
        later = self.ws / ".rt" / "wt" / "later"
        code = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import landlock_mounts as lm
lm.enter(json.loads(sys.argv[3]))
print("entered", flush=True)
sys.stdin.readline()   # the test makes the checkout from outside now
try:
    open(os.path.join(sys.argv[2], "x"), "a").close(); print("written")
except OSError as e:
    print(e.errno)
"""
        sp = lm.spec({"workspace": self.ws, "protect_roots": POL_ROOTS, "protect": POL_NAMES,
                      "protect_folders": POL_FOLDERS})
        proc = subprocess.Popen([sys.executable, "-I", "-c", code, str(BIN), str(later), json.dumps(sp)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.assertEqual(proc.stdout.readline().strip(), "entered")
        later.mkdir()
        out, _ = proc.communicate("go\n", timeout=60)
        self.assertEqual(out.strip(), str(errno.EROFS))

    def test_a_protected_folder_is_made_and_bound(self):
        """Should-fix S1: a protected name that is a folder (policy protect_folders) is made empty where missing, so
        it can be bound before the process could make one of its own."""
        got = self.run_child()
        self.assertTrue((self.ws / ".agf").is_dir())
        self.assertEqual(list((self.ws / ".agf").iterdir()), [])
        self.assertIn(".agf", got["locked"])

    def test_a_failure_half_way_through_the_checkouts_leaks_no_descriptor(self):
        """A link at a protected name in the third checkout: refused, and every descriptor opened for the first two
        and the folder's listing closed."""
        for name in ("a", "b", "c"):
            (self.ws / ".rt" / "wt" / name / ".rt").mkdir(parents=True)
        (self.ws / ".rt" / "wt" / "c" / ".ctlf").symlink_to("/etc/hostname")
        code = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import landlock_mounts as lm
before = len(os.listdir("/proc/self/fd"))
try:
    lm._enter(json.loads(sys.argv[2]), os.open(json.loads(sys.argv[2])["workspace"], os.O_PATH))
except OSError as e:
    print(json.dumps({"refused": e.errno, "leaked": len(os.listdir("/proc/self/fd")) - before}))
"""
        sp = lm.spec({"workspace": self.ws, "protect_roots": POL_ROOTS, "protect": POL_NAMES,
                      "protect_folders": POL_FOLDERS}, open_entries=True)
        r = subprocess.run([sys.executable, "-I", "-c", code, str(BIN), json.dumps(sp)], capture_output=True,
                           text=True, timeout=60)
        got = json.loads(r.stdout or "{}")
        self.assertEqual(got, {"refused": errno.ELOOP, "leaked": 0}, r.stderr)

    def test_a_run_nested_in_its_own_sandbox_inherits_the_binds(self):
        """Second cold review 1a: brunna test, the commit gate's hook or the platform's git as the project, started
        from inside one of its own services or jobs. No namespace can be made there (its filter refuses one), so the
        binds already in force are taken as they are (held), seen on the mounts themselves; another project's, or
        one whose binds aren't there, is refused with the reason."""
        (self.ws / ".ctlf").write_text("x")
        other = self.tmp / "other"
        other.mkdir()
        code = r"""
import json, os, pathlib, sys
sys.path.insert(0, sys.argv[1])
import isolation, landlock, landlock_mounts as lm
sp, other = json.loads(sys.argv[2]), json.loads(sys.argv[3])
plan = {"read": [pathlib.Path("/")], "write": [pathlib.Path(sp["workspace"]), pathlib.Path(other["workspace"])],
        "devices": [], "bind": [], "locks": sp}
landlock.restrict(plan)   # the outer sandbox: a service's
out = {"inherited": lm.inherited(), "held": lm.held(sp), "other_held": lm.held(other),
       "guaranteed": "runtime-folders-locked" in isolation.guarantees()}
landlock.restrict(plan)   # nested: brunna test inside it
try:
    open(os.path.join(sp["workspace"], ".ctlf"), "a").close(); out["write"] = "ok"
except OSError as e:
    out["write"] = e.errno
open(os.path.join(sp["workspace"], "ordinary"), "a").close()
try:
    landlock.restrict({**plan, "locks": other})
    out["other"] = "ran"
except OSError as e:
    out["other"] = str(e)
print(json.dumps(out))
"""
        sp = lm.spec({"workspace": self.ws, "protect_roots": POL_ROOTS, "protect": POL_NAMES,
                      "protect_folders": POL_FOLDERS})
        osp = lm.spec({"workspace": other, "protect_roots": POL_ROOTS, "protect": POL_NAMES,
                       "protect_folders": POL_FOLDERS})
        r = subprocess.run([sys.executable, "-I", "-c", code, str(BIN), json.dumps(sp), json.dumps(osp)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual((got["inherited"], got["held"], got["other_held"], got["guaranteed"]), (True, True, False, True))
        self.assertEqual(got["write"], errno.EROFS)
        self.assertTrue((self.ws / "ordinary").exists())
        self.assertIn("inside a sandbox that doesn't hold", got["other"])

    def test_a_runtime_folder_that_is_a_file_is_refused(self):
        (self.ws / ".rt").write_text("x")
        self.assertEqual(self.run_child()["refused"], errno.ENOTDIR)


class Stale(unittest.TestCase):
    """Blind review B2 and should-fix S5: a bind holds the file it was made on, so one replaced from outside (renamed
    over, removed and made again, checked out by git) or made since is writable in a running service until it restarts;
    render-services restarts a service whose record differs, is missing or is from an older version."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        (self.ws / ".rt").mkdir(parents=True)
        (self.ws / ".ctlf").write_text("x")
        self.pol = {"workspace": self.ws, "protect_roots": POL_ROOTS, "protect": POL_NAMES,
                    "protect_folders": POL_FOLDERS}
        self.enterContext(mock.patch.object(isolation.hubconf, "STATE", self.tmp / "state"))
        self.enterContext(mock.patch.object(isolation, "adapter", lambda: ("landlock", landlock)))

    def test_nothing_changed_is_not_stale(self):
        isolation.record_locks("p", "web", self.pol)
        self.assertIsNone(isolation.locks_stale("p", "web", self.pol))

    def test_a_file_replaced_from_outside_is_stale(self):
        isolation.record_locks("p", "web", self.pol)
        (self.tmp / "new").write_text("planted")
        os.replace(self.tmp / "new", self.ws / ".ctlf")   # an atomic rename over it, as an editor or git does
        self.assertIn(".ctlf", isolation.locks_stale("p", "web", self.pol))

    def test_a_protected_file_made_since_is_stale(self):
        (self.ws / ".ctlf").unlink()
        isolation.record_locks("p", "web", self.pol)
        (self.ws / ".ctlf").write_text("planted")
        self.assertIn(".ctlf", isolation.locks_stale("p", "web", self.pol))

    def test_a_runtime_folder_removed_and_made_again_is_stale(self):
        st = os.lstat(self.ws / ".rt")
        if getattr(st, "st_birthtime", None) is None and lm._birth_ns(str(self.ws / ".rt")) is None:
            self.skipTest("no birth time on this file system: a folder is told by its inode alone, and one removed and "
                          "made again often gets the same number (the documented limit)")
        isolation.record_locks("p", "web", self.pol)
        shutil.rmtree(self.ws / ".rt")
        (self.ws / ".rt").mkdir()
        self.assertIn(".rt", isolation.locks_stale("p", "web", self.pol))

    def test_the_folders_it_makes_are_in_the_record_and_their_contents_change_nothing(self):
        """Second cold review 5: the record is taken once its folders are made (else the first pass restarts every
        service), and a folder's identity isn't its change time (else every entry made in it restarts it)."""
        shutil.rmtree(self.ws / ".rt")
        isolation.record_locks("p", "web", self.pol)
        self.assertTrue((self.ws / ".rt" / "wt").is_dir() and (self.ws / ".agf").is_dir(), "made before the record")
        self.assertIsNone(isolation.locks_stale("p", "web", self.pol))
        (self.ws / ".rt" / "wt" / "co").mkdir()
        (self.ws / ".agf" / "x").write_text("y")
        self.assertIsNone(isolation.locks_stale("p", "web", self.pol))

    def test_without_a_birth_time_a_file_is_told_by_its_content_and_a_folder_by_its_inode(self):
        with mock.patch.object(lm, "_birth_ns", lambda path: None), mock.patch.object(lm.os, "lstat", self.no_birth):
            isolation.record_locks("p", "web", self.pol)
            (self.ws / ".rt" / "x").write_text("in a folder: no restart")
            self.assertIsNone(isolation.locks_stale("p", "web", self.pol))
            (self.ws / ".ctlf").write_text("planted in place")
            self.assertIn(".ctlf", isolation.locks_stale("p", "web", self.pol))

    @staticmethod
    def no_birth(path, *a, **k):
        st = os.stat(path, follow_symlinks=False)
        return type("St", (), {"st_dev": st.st_dev, "st_ino": st.st_ino, "st_mode": st.st_mode})()

    def test_no_record_or_an_old_one_is_stale(self):
        """A service started before an upgrade has none: it is restarted once."""
        self.assertIn("without a record", isolation.locks_stale("p", "web", self.pol))
        isolation.lock_record("p", "web").parent.mkdir(parents=True)
        isolation.lock_record("p", "web").write_text(json.dumps({"v": 0, "snapshot": {}}))
        self.assertIn("older version", isolation.locks_stale("p", "web", self.pol))

    def test_an_adapter_without_a_snapshot_never_restarts(self):
        with mock.patch.object(isolation, "adapter", lambda: ("seatbelt", object())):
            self.assertIsNone(isolation.locks_stale("p", "web", self.pol))

    def test_render_services_restarts_only_a_running_stale_sandboxed_service(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("render_services_relock", str(BIN / "render-services.py"))
        rs = importlib.util.module_from_spec(importlib.util.spec_from_loader("render_services_relock", loader))
        loader.exec_module(rs)
        rs.service_of.update({"l.p.web": ("p", "web"), "l.p.idle": ("p", "idle"), "l.q.web": ("q", "web")})
        rs.confined.update({"p"})
        restarted = []
        fake = type("S", (), {"systemctl": staticmethod(lambda *a: restarted.append(a) or
                                                       subprocess.CompletedProcess(a, 0, "", ""))})
        stale = {"web": "what its sessions load changed since it started: .ctlf", "idle": "x"}
        with mock.patch.object(rs, "running", lambda uid, label: "running" if label != "l.p.idle" else "not running"), \
                mock.patch.object(rs.hubconf, "service_manager", lambda: "systemd"), \
                mock.patch.dict(sys.modules, {"systemd_units": fake}), \
                mock.patch.object(rs.isolation, "locks_stale", lambda project, name, pol: stale.get(name)), \
                mock.patch("policy.for_project", lambda name: {}):
            said = rs.relock(0, ["l.p.web", "l.p.idle", "l.q.web"])
        self.assertEqual(restarted, [("restart", "--", "l.p.web.service")],
                         "not one that isn't running, nor a project that isn't sandboxed")
        self.assertIn(".ctlf", said[0])


class Planted(unittest.TestCase):
    """Second cold review 3: a link or another hard link at a file its sessions load refuses every service, job and
    run of the project, its nightly backup included. The platform changes none of them (one may be the owner's own);
    render-services alerts with each one named."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "ws"
        (self.ws / ".rt").mkdir(parents=True)
        self.sp = lm.spec({"workspace": self.ws, "protect_roots": POL_ROOTS, "protect": POL_NAMES,
                           "protect_folders": POL_FOLDERS})

    def test_nothing_planted_says_nothing(self):
        (self.ws / ".ctlf").write_text("x")
        self.assertEqual(lm.planted(self.sp), [])

    def test_each_link_and_hard_link_is_named(self):
        (self.ws / ".ctlf").symlink_to("x")
        (self.ws / ".rt" / "kept").write_text("x")
        os.link(self.ws / ".rt" / "kept", self.ws / "elsewhere")
        got = lm.planted(self.sp)
        self.assertEqual(len(got), 2, got)
        self.assertTrue(any(".ctlf" in g and "link" in g for g in got), got)
        self.assertTrue(any(".rt/kept" in g and "hard links" in g for g in got), got)
        self.assertTrue((self.ws / ".ctlf").is_symlink(), "left as it is")

    def test_render_services_alerts_with_the_names(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("render_services_planted", str(BIN / "render-services.py"))
        rs = importlib.util.module_from_spec(importlib.util.spec_from_loader("render_services_planted", loader))
        loader.exec_module(rs)
        with mock.patch.object(rs.isolation, "lock_problems", lambda pol: ["x/.ctlf is a link"]), \
                mock.patch("policy.for_project", lambda name: {}):
            got = rs.planted({"p"})
        self.assertEqual(len(got), 1)
        self.assertIn("p", got[0])
        self.assertIn("x/.ctlf is a link", got[0])


class Seccomp(unittest.TestCase):
    """Should-fix S2: no user namespace is made from inside (unshare and clone with CLONE_NEWUSER refused, clone3
    ENOSYS) in either filter; checked on the filters' programs here, for real in Conformance and Real."""

    def test_the_egress_filter_refuses_new_user_namespaces(self):
        import landlock_egress as eg
        import platform
        if platform.machine() not in eg.ARCH:
            self.skipTest("no seccomp entry for this machine")
        prog = eg.program(False)
        for word in (eg.ARCH[platform.machine()]["unshare"], eg.ARCH[platform.machine()]["clone"], eg.SYS_CLONE3,
                     eg.CLONE_NEWUSER, eg.RET_ERRNO | errno.EPERM, eg.RET_ERRNO | errno.ENOSYS):
            self.assertIn(word.to_bytes(4, "little"), prog, hex(word))


# run in a child: the restrictions are the process's own for good
CHILD_RESTRICT = r"""
import json, os, pathlib, sys
sys.path.insert(0, sys.argv[1])
import landlock
d = sys.argv[2]
os.chdir(d)
landlock.restrict({"read": [pathlib.Path("/")], "write": [pathlib.Path(d)], "devices": [], "bind": [], "locks": None})
out = {}
caps = dict(l.split(":", 1) for l in open("/proc/self/status").read().splitlines() if ":" in l)
out["amb"] = caps["CapAmb"].strip()
for name, fn in (("unshare", lambda: os.unshare(os.CLONE_NEWUSER)),):
    try:
        fn(); out[name] = "ok"
    except OSError as e:
        out[name] = e.errno
print(json.dumps(out))
"""


@unittest.skipUnless(sys.platform.startswith("linux") and landlock.can_sandbox() is None, "needs Landlock")
class RealRestrict(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_every_plan_clears_ambient_capabilities_and_refuses_a_user_namespace(self):
        """Should-fix S4 and S2, a plan with no locks (an installed service's, a project without a workspace)."""
        r = subprocess.run([sys.executable, "-I", "-c", CHILD_RESTRICT, str(BIN), str(self.tmp)], capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual(got["amb"], "0000000000000000")
        self.assertEqual(got["unshare"], errno.EPERM)

    def test_exec_service_closes_inherited_descriptors(self):
        """Should-fix S3: only stdin, stdout and stderr reach what a service or job runs."""
        code = r"""
import os, pathlib, sys
sys.path.insert(0, sys.argv[1])
import landlock
d = sys.argv[2]
keep = os.open(d, os.O_RDONLY)
os.set_inheritable(keep, True)
os.dup2(keep, 9, inheritable=True)
os.dup2(keep, 8, inheritable=True)   # handed on by name (sandboxed-run --keep-fd), as brunna test's relay
landlock.read_roots = lambda deny, root=None: [pathlib.Path("/")]
landlock.denied = lambda pol: []
pol = {"workspace": None, "write": [], "read": [], "protect": [], "protect_roots": [], "keep_fds": [8]}
landlock.exec_service(pol, [d], None, [sys.executable, "-I", "-c",
                      "import os; print(' '.join(sorted(os.listdir('/proc/self/fd'), key=int)))"])
"""
        r = subprocess.run([sys.executable, "-I", "-c", code, str(BIN), str(self.tmp)], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        fds = [int(x) for x in r.stdout.split()]
        self.assertNotIn(9, fds, r.stdout)
        self.assertIn(8, fds, f"the one named is handed on: {r.stdout}")
        self.assertLessEqual(len([f for f in fds if f > 2 and f != 8]), 1, f"only listdir's own: {r.stdout}")

    def test_keep_fds_names_them_before_the_command(self):
        argv = isolation.wrap("p", "/w", ["x", "--", "y"])
        got = isolation.keep_fds(argv, (5, 7))
        i = got.index("--")
        self.assertEqual(got[i - 4:i], ["--keep-fd", "5", "--keep-fd", "7"])
        self.assertEqual(got[i:], ["--", "x", "--", "y"])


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

    def test_nested_says_to_run_it_outside(self):
        state, lines = self.branch(("nested", "inside another sandbox"))
        self.assertEqual(state[0], "nested")
        self.assertNotIn("THE-COMMAND", " ".join(lines))
        self.assertEqual(state[2], self.hub._("run it outside that sandbox: from your terminal, or as the agent's "
                                              "command run outside its sandbox"), "in the instance's language")

    def test_not_landlock_says_nothing(self):
        with mock.patch.object(isolation, "adapter", lambda: ("seatbelt", None)):
            self.assertEqual((self.hub.userns_state(), self.hub.userns_lines()), (None, []))

    def test_the_command_installs_the_rendered_profile(self):
        cmd = lm.apparmor_command()
        self.assertIn("landlock_mounts.py --apparmor-profile | sudo tee /etc/apparmor.d/", cmd)
        self.assertTrue(cmd.endswith(f"&& sudo apparmor_parser -r {lm.PROFILE_PATH}"), cmd)


if __name__ == "__main__":
    unittest.main()
