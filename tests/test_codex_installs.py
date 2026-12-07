"""Every Codex binary on the machine (docs/design/git-broker.md, "Step 4, Codex: what is left", slice 2): what
runtime_codex.installs() finds in each install kind, each resolved to the native binary it runs (never npm's node shim,
whose text is the same across versions), and that a place it can't read makes it answer None, with why. Built from fake
installs laid out as the ones measured 12-07 (npm's vendor/<triple>/, npx's hoisted platform package, the managed
daemon's releases/, each with its codex-package.json); nothing is run but the stand-in shell.

    bin/py -m unittest tests.test_codex_installs
"""
import json
import os
import pathlib
import platform
import shutil
import sys
import tempfile
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import runtime_codex as rx  # noqa: E402
import runtime_store  # noqa: E402

ARCH = {"arm64": "aarch64", "aarch64": "aarch64"}.get(platform.machine().lower(), "x86_64")
TRIPLE = f"{ARCH}-apple-darwin" if sys.platform == "darwin" else f"{ARCH}-unknown-linux-musl"
# a triple this machine can't run: another system (Rosetta runs an Intel macOS binary on Apple silicon)
OTHER = f"{ARCH}-unknown-linux-musl" if sys.platform == "darwin" else f"{ARCH}-apple-darwin"
NATIVE = b"\xcf\xfa\xed\xfe native" if sys.platform == "darwin" else b"\x7fELF native"
SHIM = b"#!/usr/bin/env node\n// Unified entry point for the Codex CLI.\n"


class Installs(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="ci")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        t = self.tmp
        self.home, self.brew, self.apps, self.pathdir, self.ext = t / "home", t / "brew", t / "Apps", t / "pathbin", t / "ext"
        for d in (self.home, self.brew, self.apps, self.pathdir, self.ext):
            d.mkdir()
        self.store = None
        self.shell = {}
        self.projects = {}

        def shell():
            if self.shell is None:
                raise rx.Unlistable("the login shell didn't answer")
            return self.shell
        for target, name, value in ((hubconf, "nvm_dir", lambda: t / "nvm"),
                                    (hubconf, "nvm_bin", lambda: None),
                                    (hubconf, "LAUNCHD_PATH", ""),
                                    (hubconf, "projects", lambda: self.projects),
                                    (rx, "_shell_env", shell),
                                    (rx, "codex_homes",
                                     lambda extra=(): [self.home / ".codex", *(pathlib.Path(x) for x in extra if x)]),
                                    (rx, "_BREW_PREFIXES", (str(self.brew),)),
                                    (rx, "_NODE_PREFIXES", (str(t / "npm-global"),)),
                                    (rx, "_APP_FOLDERS", (str(self.apps),)),
                                    (rx, "_PNPM_HOMES", (str(t / "pnpm"),)),
                                    (rx, "_EXTENSIONS", (str(self.ext),)),
                                    (runtime_store, "current", lambda name: self.store)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": str(self.pathdir)})
        p.start()
        self.addCleanup(p.stop)

    def file(self, path: pathlib.Path, body: bytes, mode=0o755) -> pathlib.Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        path.chmod(mode)
        return path

    def layout(self, folder: pathlib.Path, version: str, entry="bin/codex") -> pathlib.Path:
        self.file(folder / "codex-package.json", json.dumps(
            {"layoutVersion": 1, "version": version, "target": folder.name, "entrypoint": entry}).encode(), 0o644)
        return self.file(folder / "bin" / "codex", NATIVE + version.encode())

    def npm(self, node: str, version: str, triples=(TRIPLE,)) -> tuple[pathlib.Path, list[pathlib.Path]]:
        pkg = self.tmp / "nvm" / "versions" / "node" / node / "lib" / "node_modules" / "@openai" / "codex"
        shim = self.file(pkg / "bin" / "codex.js", SHIM)
        natives = [self.layout(pkg / "node_modules" / "@openai" / f"codex-{tr}" / "vendor" / tr, version)
                   for tr in triples]
        return shim, natives

    def hoisted(self, top: pathlib.Path, version: str) -> tuple[pathlib.Path, pathlib.Path]:
        """npx's (and a project's) layout: the platform package beside @openai/codex in one node_modules."""
        nm = top / "node_modules" / "@openai"
        shim = self.file(nm / "codex" / "bin" / "codex.js", SHIM)
        return shim, self.layout(nm / f"codex-{TRIPLE}" / "vendor" / TRIPLE, version)

    def kinds(self, got) -> set:
        return {(x["kind"], x["path"], x["version"]) for x in got}

    def test_each_kind_is_found_as_the_native_binary_it_runs(self):
        shim, (npm,) = self.npm("v24.19.0", "0.172.0")
        rels = self.home / ".codex" / "packages" / "app-server-daemon" / "releases"
        old = self.layout(rels / f"0.173.0-{TRIPLE}", "0.173.0")
        new = self.layout(rels / f"0.174.0-{TRIPLE}", "0.174.0")
        _s, npx = self.hoisted(self.home / ".npm" / "_npx" / "c51fd8e4d04c136d", "0.165.0")
        formula = self.file(self.brew / "Cellar" / "codex" / "0.175.0" / "bin" / "codex", NATIVE + b"brew")
        cask = self.file(self.brew / "Caskroom" / "codex" / "0.175.0" / f"codex-{TRIPLE}", NATIVE + b"cask")
        cargo = self.file(self.home / ".cargo" / "bin" / "codex", NATIVE + b"cargo")
        app = self.file(self.apps / "Codex.app" / "Contents" / "Resources" / "codex", NATIVE + b"app")
        ext = self.file(self.ext / "openai.chatgpt-1.0" / "bin" / TRIPLE / "codex", NATIVE + b"ext")
        self.file(self.ext / "openai.chatgpt-1.0" / "bin" / OTHER / "codex", NATIVE + b"other")
        (self.pathdir / "codex").symlink_to(shim)   # nvm's bin/codex: the shim, so npm's native, listed once
        store = self.file(self.tmp / "store" / "0.172.0" / "codex", NATIVE + b"store")
        self.store = type("E", (), {"version": "0.172.0", "exe": store})()
        got = rx.installs()
        self.assertEqual(self.kinds(got), {
            ("store", str(store), "0.172.0"), ("npm", str(npm), "0.172.0"), ("daemon", str(old), "0.173.0"),
            ("daemon", str(new), "0.174.0"), ("package", str(npx), "0.165.0"), ("homebrew", str(formula), None),
            ("homebrew", str(cask), None), ("cargo", str(cargo), None), ("app", str(app), None),
            ("extension", str(ext), None)})
        self.assertEqual(rx.installs_why(), "")

    def test_the_shells_path_codex_home_prefix_and_cargo_are_read_and_its_silence_refuses(self):
        f = self.file(self.tmp / "shellbin" / "codex", NATIVE + b"shell")
        home2 = self.tmp / "home2"
        rel = self.layout(home2 / "packages" / "app-server-daemon" / "releases" / f"0.175.0-{TRIPLE}", "0.175.0")
        prefix = self.tmp / "prefix" / "lib" / "node_modules" / "@openai" / "codex"
        self.file(prefix / "bin" / "codex.js", SHIM)
        glob = self.layout(prefix / "node_modules" / "@openai" / f"codex-{TRIPLE}" / "vendor" / TRIPLE, "0.171.0")
        cargo = self.file(self.tmp / "cargo" / "bin" / "codex", NATIVE + b"cargo")
        self.shell = {"PATH": [f"/nowhere:{f.parent}"], "CODEX_HOME": [str(home2)],
                      "NPM_CONFIG_PREFIX": [str(self.tmp / "prefix")], "CARGO_HOME": [str(self.tmp / "cargo")]}
        self.assertEqual(self.kinds(rx.installs()), {("path", str(f), None), ("daemon", str(rel), "0.175.0"),
                                                     ("npm", str(glob), "0.171.0"), ("cargo", str(cargo), None)})
        self.shell = None
        self.assertIsNone(rx.installs())
        self.assertIn("login shell", rx.installs_why())

    def test_only_a_switched_on_projects_node_modules_are_looked_in(self):
        ws = self.tmp / "ws"
        _s, local = self.hoisted(ws / "packages" / "tool", "0.160.0")
        self.file(ws / "src" / "codex", NATIVE + b"not in node_modules")
        doc = {"name": "proj", "paths": {"workspace": str(ws)}, "enforce": {"sandbox": True}}
        self.projects = {"proj": doc}
        self.assertEqual(self.kinds(rx.installs()), set(), "not switched on: not looked in")
        self.projects = {"proj": {**doc, "enforce": {"sandbox": True, "git": "platform"}}}
        self.assertEqual(self.kinds(rx.installs()), {("project", str(local), "0.160.0")})
        deep = ws / "a" / "b" / "c" / "d" / "e" / "f"
        self.hoisted(deep, "0.150.0")
        self.assertEqual(len(rx.installs()), 1, f"deeper than {rx.PROJECT_DEPTH} folders isn't looked in")

    def test_a_shim_whose_binary_cant_be_told_is_listed_with_no_path(self):
        shim, _natives = self.npm("v24.19.0", "0.172.0", triples=(TRIPLE, TRIPLE.replace("-", "-x-", 1)))
        self.assertIsNone(rx.native_binary(shim), "two binaries for this machine: none chosen")
        other, _n = self.npm("v22.0.0", "0.170.0", triples=(OTHER,))
        self.assertIsNone(rx.native_binary(other), "only another machine's")
        got = rx.installs()
        self.assertTrue(any(x["kind"] == "npm" and x["path"] is None for x in got), got)

    @unittest.skipUnless(sys.platform == "darwin" and ARCH == "aarch64", "Rosetta: Apple silicon only")
    def test_an_intel_binary_counts_on_apple_silicon_after_the_native_one(self):
        shim, (arm, intel) = self.npm("v24.19.0", "0.172.0", triples=(TRIPLE, "x86_64-apple-darwin"))
        self.assertEqual(rx.native_binary(shim), str(arm))
        self.assertEqual({x["path"] for x in rx.installs()}, {str(arm), str(intel)})
        only, (intel2,) = self.npm("v20.0.0", "0.170.0", triples=("x86_64-apple-darwin",))
        self.assertEqual(rx.native_binary(only), str(intel2))

    def test_a_stray_file_where_a_folder_is_looked_for_is_passed_over(self):
        rels = self.home / ".codex" / "packages" / "app-server-daemon" / "releases"
        new = self.layout(rels / f"0.174.0-{TRIPLE}", "0.174.0")
        self.file(rels / ".DS_Store", b"x", 0o644)
        self.file(rels.parent / "auto-update-version", b"0.174.0", 0o644)
        self.assertEqual(self.kinds(rx.installs()), {("daemon", str(new), "0.174.0")})

    def test_a_layout_that_points_outside_or_at_no_regular_file_makes_it_not_answer_and_says_where(self):
        folder = self.home / ".codex" / "packages" / "app-server-daemon" / "releases" / f"0.174.0-{TRIPLE}"
        self.layout(folder, "0.174.0", entry="../../../../x")
        self.assertIsNone(rx.installs())
        self.assertIn(str(folder), rx.installs_why())
        self.file(folder / "codex-package.json", b"{not json", 0o644)
        self.assertIsNone(rx.installs())
        self.layout(folder, "0.174.0")
        (folder / "bin" / "codex").unlink()
        (folder / "bin" / "codex").symlink_to("/dev/zero")
        self.assertIsNone(rx.installs(), "a link to a device isn't a binary")

    def test_a_fifo_never_blocks_it(self):
        ext = self.ext / "openai.chatgpt-1.0" / "bin" / TRIPLE
        ext.mkdir(parents=True)
        os.mkfifo(ext / "codex")
        os.mkfifo(self.pathdir / "codex")
        self.assertEqual(rx.installs(), [], "neither is a binary that runs, and neither blocks the listing")
        self.assertIsNone(rx.native_binary(self.pathdir / "codex"))

    def test_the_older_layout_lists_only_this_machines_binary(self):
        pkg = self.tmp / "nvm" / "versions" / "node" / "v20" / "lib" / "node_modules" / "@openai" / "codex"
        self.file(pkg / "bin" / "codex.js", SHIM)
        mine = self.file(pkg / "vendor" / TRIPLE / "codex" / "codex", NATIVE + b"mine")
        self.file(pkg / "vendor" / OTHER / "codex" / "codex", NATIVE + b"theirs")
        self.assertEqual(self.kinds(rx.installs()), {("npm", str(mine), None)})
        self.assertEqual(rx.native_binary(pkg / "bin" / "codex.js"), str(mine))

    def test_a_wrapper_script_names_no_binary(self):
        w = self.file(self.pathdir / "codex", b"exec /somewhere/codex \"$@\"\n")
        self.assertIsNone(rx.native_binary(w))
        self.assertTrue(any(x["kind"] == "path" and x["path"] is None for x in rx.installs()))

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_a_projects_own_install_and_trouble_are_charged_to_it_alone(self):
        """git-broker.md slice 5b: one project's unreadable folder doesn't stop the listing; an install only its walk
        finds carries the project; one a machine-wide finder reaches stays the machine's."""
        on = {"sandbox": True, "git": "platform"}
        a, b = self.tmp / "a", self.tmp / "b"
        self.npm("v24.19.0", "0.172.0")
        _s, own = self.hoisted(a / "tool", "0.160.0")
        b.mkdir()
        self.projects = {"a": {"name": "a", "paths": {"workspace": str(a)}, "enforce": on},
                         "b": {"name": "b", "paths": {"workspace": str(b)}, "enforce": on}}
        def roots(name, doc):
            if name == "b":
                raise rx.Unlistable("b's folders can't be read from its entry")
            return [pathlib.Path(doc["paths"]["workspace"])]
        with mock.patch.object(rx, "_project_roots", roots):
            got = rx.installs()
        self.assertIsNotNone(got, "b's trouble is b's")
        mine = [x for x in got if x.get("project") == "a"]
        self.assertEqual([(x["path"], x["version"]) for x in mine], [(str(own), "0.160.0")])
        bad = [x for x in got if x.get("project") == "b"]
        self.assertEqual([(x["path"], x["why"]) for x in bad], [(None, "b's folders can't be read from its entry")])
        self.assertFalse([x for x in got if x["kind"] == "npm" and x.get("project")], "the machine's stays the machine's")
        # a project's binary the owner's PATH reaches is the machine's
        bin_ = a / "tool" / "node_modules" / ".bin"
        bin_.mkdir(parents=True)
        (bin_ / "codex").symlink_to(own)
        with mock.patch.dict(os.environ, {"PATH": f"{self.pathdir}:{bin_}"}), \
                mock.patch.object(rx, "_project_roots", roots):
            got = rx.installs()
        self.assertEqual([x.get("project") for x in got if x["path"] == str(own)], [None])
        # a relative PATH entry names whatever folder the caller stands in: never read. The folder to come back to is
        # taken before os.getcwd is patched (taken under the patch, it was the temp folder, removed after the test:
        # every later test in the process then stood in a folder that no longer exists)
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        with mock.patch.dict(os.environ, {"PATH": f"{self.pathdir}:node_modules/.bin"}), \
                mock.patch.object(rx, "_project_roots", lambda n, d: []), mock.patch("os.getcwd", lambda: str(a / "tool")):
            os.chdir(a / "tool")
            try:
                got = rx.installs()
            finally:
                os.chdir(cwd)
        self.assertEqual(os.getcwd(), cwd)
        self.assertFalse([x for x in got if x["path"] == str(own)], "not listed through a relative PATH entry")

    def test_a_place_that_cant_be_read_makes_it_not_answer(self):
        self.npm("v24.19.0", "0.172.0")
        self.assertIsNotNone(rx.installs())
        d = self.home / ".codex" / "packages"
        d.mkdir(parents=True)
        d.chmod(0)
        self.addCleanup(d.chmod, 0o755)
        self.assertIsNone(rx.installs())

    def test_a_walk_past_its_cap_makes_it_not_answer(self):
        for i in range(5):
            self.file(self.ext / "openai.chatgpt-1.0" / f"d{i}" / "f", b"x", 0o644)
        with mock.patch.object(rx, "WALK_CAP", 4):
            self.assertIsNone(rx.installs())

    def test_a_version_it_doesnt_record_is_none(self):
        _shim, (npm,) = self.npm("v24.19.0", "0.172.0-alpha.1")
        self.assertEqual(self.kinds(rx.installs()), {("npm", str(npm), None)})


class Shell(unittest.TestCase):
    """_shell_env reads what a login shell and an interactive one export, after a marker."""

    def test_both_shells_are_read_and_what_a_startup_file_prints_is_passed_over(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="cs")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        sh = tmp / "sh"
        sh.write_text("#!/bin/sh\n"
                      "case \"$1\" in -i) export PATH=/rc/bin:/usr/bin; shift;; esac\n"
                      "echo 'hello from a profile'\n"
                      "shift; exec /bin/sh -c \"$2\"\n")
        sh.chmod(0o755)
        with mock.patch.dict(os.environ, {"SHELL": str(sh)}):
            got = rx._shell_env()
        self.assertIn("/rc/bin:/usr/bin", got["PATH"])
        self.assertIn("/usr/bin:/bin:/usr/sbin:/sbin", got["PATH"])
        self.assertFalse(any("hello" in k for k in got))

    def test_a_shell_that_doesnt_answer_is_unlistable(self):
        with mock.patch.dict(os.environ, {"SHELL": "/bin/false"}):
            with self.assertRaises(rx.Unlistable):
                rx._shell_env()



class Processes(unittest.TestCase):
    """codex_processes(): the superset of the owner's processes that may be Codex (switch step 3, r5 S2/S3), over a
    stand-in process table; and switch_refusals, the rebuild's Codex half."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="cp")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pkg = self.tmp / "nm" / "@openai" / "codex"
        self.rel = self.tmp / "home" / ".codex" / "packages" / "app-server-daemon" / "releases" / "0.174.0"
        for d in (self.pkg, self.rel / "bin"):
            d.mkdir(parents=True)
        self.found = [{"kind": "npm", "path": str(self.pkg / "vendor" / "codex"), "version": "0.172.0", "via": str(self.pkg)},
                      {"kind": "path", "path": str(self.tmp / "usrbin" / "codex-real"), "version": None,
                       "via": str(self.tmp / "usrbin" / "codex")}]
        me, uid = os.getpid(), os.getuid()
        self.table = [(me, uid, "python me"), (2, uid, "/x/zsh -l"), (3, uid + 1, "/other/codex"),
                      (4, uid, "node --require x /x/lib/node_modules/@openai/codex/bin/codex.js"), (5, uid, "/x/Helper"),
                      (6, uid, f"{self.rel}/bin/codex app-server"), (7, uid, "/x/gone"), (8, uid, "/x/ended"),
                      (9, uid, "CodeX-thing --run"), (10, uid, "/usrbin/ls"), (11, uid, "/x/unsigned"),
                      (12, uid, "/x/odd"), (13, uid, "/x/zombie"), (14, uid, "node /x/bin/codex --yolo")]
        self.zombies = {13}
        p = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})
        p.start()
        self.addCleanup(p.stop)
        self.exe = {me: "/x/python", 2: "/bin/zsh", 3: "/other/codex", 4: "/x/node", 5: "/Apps/Some.app/Helper",
                    6: str(self.rel / "bin" / "codex"), 7: None, 8: None, 9: "/x/thing", 10: str(self.tmp / "usrbin" / "ls"),
                    11: "/x/unsigned", 12: "/x/odd", 13: None, 14: "/x/node"}
        self.starts_fail = False
        self.sign = {"/Apps/Some.app/Helper": True, "/x/unsigned": False, "/x/odd": None}
        self.ps_fails = False
        import runtime_ports
        for target, name, value in ((rx, "codex_homes", lambda extra=(): [self.tmp / "home" / ".codex"]),
                                    (runtime_store, "root", lambda rt: self.tmp / "store" / rt),
                                    (runtime_ports, "process_path", lambda pid: self.exe.get(pid)),
                                    (runtime_ports, "process_starts", self.starts),
                                    (rx, "_signed_codex", lambda exe, cache: self.sign.get(exe, False)),
                                    (rx.subprocess, "run", self.fake_ps)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def starts(self, pids, strict=False):
        import runtime_ports
        if self.starts_fail:
            if strict:
                raise runtime_ports.SessionsUnknown("ps timed out")
            return {}
        return {p: "s" for p in pids if p != 8}

    def fake_ps(self, argv, **kw):
        if argv[0] != "/bin/ps":
            raise AssertionError(argv)
        if self.ps_fails:
            raise rx.subprocess.TimeoutExpired(argv, 30)
        out = "".join(f"{pid:>6} {uid:>5} {'Z' if pid in self.zombies else 'S+'} {cmd}\n" for pid, uid, cmd in self.table)
        return rx.subprocess.CompletedProcess(argv, 0, out, "")

    def hits(self):
        got = rx.codex_processes(self.found)
        return None if got is None else {x["pid"]: x["why"] for x in got}

    def test_each_kind_of_hit_and_nothing_else(self):
        got = self.hits()
        want = {4: "package", 6: "location", 7: "unresolvable", 9: "name", 14: "name"}
        if sys.platform == "darwin":
            want.update({5: "signature", 12: "unreadable-signature"})
        self.assertEqual(got, want, "another uid's, this process, one that ended, a zombie, a sealed or unsigned one: none")

    def test_a_start_time_that_cant_be_looked_up_is_never_taken_as_ended(self):
        self.starts_fail = True
        self.assertIsNone(self.hits())

    def test_an_installs_binary_and_its_package_folder_are_places_never_a_bin_folder(self):
        self.exe[10] = str(self.tmp / "usrbin" / "codex-real")
        self.assertEqual(self.hits()[10], "location")
        files, folders = rx.install_places(self.found)
        self.assertIn(str(self.pkg), folders)
        self.assertNotIn(str(self.tmp / "usrbin"), folders)
        self.exe[2] = str(self.pkg / "vendor" / "aarch64" / "codex-other")
        self.assertEqual(self.hits()[2], "location")

    def test_a_listing_that_fails_lacks_this_process_or_installs_that_cant_be_listed_is_none(self):
        self.ps_fails = True
        self.assertIsNone(self.hits())
        self.ps_fails = False
        self.table = [r for r in self.table if r[0] != os.getpid()]
        self.assertIsNone(self.hits())
        with mock.patch.object(rx, "installs", lambda projects=None: None):
            self.assertIsNone(rx.codex_processes())

    def test_switch_refusals(self):
        ws = self.tmp / "ws"
        ws.mkdir()
        doc = {"paths": {"workspace": str(ws)}, "enforce": {"sandbox": True, "git": "platform"}}
        trust = {"v": "trusted"}
        rendered = {"workspace": str(ws), "folders": {str(ws): {".codex/config.toml": "x"}}}
        with mock.patch.object(rx, "installs", lambda projects=None: self.found), \
                mock.patch.object(rx, "folder_trust", lambda f: trust["v"]), \
                mock.patch.object(rx, "_rendered", lambda project: rendered), \
                mock.patch.object(rx, "static_confinement", lambda p, w, f, files_only=False: None), \
                mock.patch.object(rx.sys, "platform", "darwin"), \
                mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"}):
            got = rx.switch_refusals("pa", doc, rendered=True)
            self.assertEqual(len(got), 2, got)
            self.assertIn("Codex runs", got[0])
            self.assertIn("can't be read", got[1])
            self.assertNotIn("ollama", got[0])
            self.table = [r for r in self.table if r[0] in (os.getpid(), 7)]
            got = rx.switch_refusals("pa", doc, found=False)
            self.assertEqual(len(got), 1, got)
            self.assertIn("can't be told from Codex", got[0], "the processes are checked whatever is found")
            self.table = [r for r in self.table if r[0] == os.getpid()]
            self.assertEqual(rx.switch_refusals("pa", doc, rendered=True), [])
            trust["v"] = None
            self.assertIn("isn't trusted", rx.switch_refusals("pa", doc)[0])
            with mock.patch.object(rx, "installs", lambda projects=None: []):
                self.assertEqual(rx.switch_refusals("pa", doc, found=False), [], "no Codex at all: no trust asked")
            trust["v"] = "trusted"
            with mock.patch.object(rx, "static_confinement", lambda p, w, f, files_only=False: "changed"):
                self.assertEqual(rx.switch_refusals("pa", doc), [], "the rendered files only when asked")
                self.assertIn("changed", rx.switch_refusals("pa", doc, rendered=True)[0])
            rendered["folders"] = {}
            self.assertIn("wasn't rendered", rx.switch_refusals("pa", doc, rendered=True)[0])
            self.ps_fails = True
            self.assertIn("can't be found out", rx.switch_refusals("pa", doc)[0])
        with mock.patch.object(rx, "installs", lambda projects=None: None):
            self.assertIn("can't be listed", rx.switch_refusals("pa", doc)[0])



class Configs(unittest.TestCase):
    """config_problems: the user's Codex configs against the criterion (a session under one, in any folder, could write a
    switched-on project's git dir or a fence name in its folders), over stand-in layers."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="cc")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = self.tmp / "work" / "proj"
        self.ws.mkdir(parents=True)
        self.homes = [self.tmp / "h1", self.tmp / "h2"]
        for h in self.homes:
            h.mkdir()
        (self.tmp / "managed").mkdir()
        for target, name, value in ((rx, "codex_homes", lambda extra=(): list(self.homes)),
                                    (rx, "SYSTEM_LAYERS", (str(self.tmp / "etc.toml"),)),
                                    (rx, "MANAGED_DIR", str(self.tmp / "managed")),
                                    (rx.sys, "platform", "darwin")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})
        p.start()
        self.addCleanup(p.stop)

    def got(self, text, home=0, worktrees=()):
        (self.homes[home] / "config.toml").write_text(text)
        return rx.config_problems([str(self.ws)], [str(self.ws)], worktrees)

    def test_a_plain_config_passes(self):
        self.assertEqual(self.got('model = "x"\n[mcp_servers.a]\ncommand = "a"\ndefault_tools_approval_mode = "prompt"\n'
                                  '[projects."%s"]\ntrust_level = "trusted"\n' % self.ws), [])

    def test_each_reach_refuses_in_any_home_and_profile(self):
        ws, up = self.ws, self.ws.parent
        for text in ('sandbox_mode = "danger-full-access"\n',
                     '[profiles.p]\nsandbox_mode = "danger-full-access"\n',
                     'sandbox_mode = "something-new"\n',
                     f'[sandbox_workspace_write]\nwritable_roots = ["{up}"]\n',
                     f'[sandbox_workspace_write]\nwritable_roots = ["{ws}/sub"]\n',
                     '[sandbox_workspace_write]\nwritable_roots = ["relative"]\n',
                     'default_permissions = ":danger-no-sandbox"\n',
                     'default_permissions = "mine"\n',
                     f'[permissions.mine.filesystem]\n"{up}" = "write"\n',
                     '[permissions.mine.filesystem]\n":root" = "write"\n',
                     '[permissions.mine.filesystem]\n":unknown" = "write"\n',
                     '[permissions.mine]\nextends = ":danger-no-sandbox"\n',
                     f'[projects."{up}"]\ntrust_level = "trusted"\n',
                     f'[projects."{ws}/nested"]\ntrust_level = "trusted"\n',
                     'not toml ['):
            with self.subTest(text):
                self.assertTrue(self.got(text, home=1), text)
                (self.homes[1] / "config.toml").unlink()
        for text in (f'[sandbox_workspace_write]\nwritable_roots = ["{self.tmp}/elsewhere"]\n',
                     f'default_permissions = "mine"\n[permissions.mine]\nextends = ":workspace"\n'
                     f'[permissions.mine.filesystem]\n"{ws}" = "read"\n"{self.tmp}/else" = "write"\n',
                     f'[projects."{up}"]\ntrust_level = "untrusted"\n'):
            with self.subTest(text):
                self.assertEqual(self.got(text), [], text)

    def test_a_profile_defined_harmlessly_in_another_home_hides_nothing(self):
        (self.homes[1] / "config.toml").write_text('[permissions.mine]\nextends = ":workspace"\n')
        got = self.got('default_permissions = "mine"\n[permissions.mine.filesystem]\n":root" = "write"\n')
        self.assertTrue(any(":root" in w for w in got), got)

    def test_globs_case_values_and_a_profiles_own_permissions(self):
        ws = self.ws
        for text in ('[permissions.mine.filesystem]\n"/**" = "write"\n',
                     f'[permissions.mine.filesystem]\n"{ws.parent.parent}/*/proj/**" = "write"\n',
                     f'[permissions.mine.filesystem]\n"{self.tmp}/x" = "readwrite"\n',
                     '[profiles.p.permissions.x.filesystem]\n"/tmp/y" = "read"\n'):
            with self.subTest(text):
                self.assertTrue(self.got(text), text)
        upper = f'[sandbox_workspace_write]\nwritable_roots = ["{str(ws).upper()}"]\n'
        self.assertEqual(bool(self.got(upper)), sys.platform == "darwin", "a case-insensitive volume reaches it")

    def test_a_trusted_folder_elsewhere_is_a_layer_with_its_own_config(self):
        other = self.tmp / "other"
        (other / ".codex").mkdir(parents=True)
        (other / ".codex" / "config.toml").write_text('sandbox_mode = "danger-full-access"\n')
        self.assertEqual(self.got(f'[projects."{other}"]\ntrust_level = "untrusted"\n'), [], "untrusted: not loaded")
        got = self.got(f'[projects."{other}"]\ntrust_level = "trusted"\n')
        self.assertTrue(any("danger-full-access" in w and str(other) in w for w in got), got)

    def test_the_system_and_managed_layers_are_read(self):
        (self.tmp / "etc.toml").write_text('sandbox_mode = "danger-full-access"\n')
        self.assertIn("etc.toml", self.got("")[0])
        (self.tmp / "etc.toml").unlink()
        import base64
        import plistlib
        f = self.tmp / "managed" / "com.openai.codex.plist"
        f.write_bytes(plistlib.dumps({"config_toml_base64": base64.b64encode(b'sandbox_mode = "danger-full-access"\n')
                                      .decode()}))
        self.assertIn("config_toml_base64", self.got("")[0])
        f.write_bytes(plistlib.dumps({"config_toml_base64": "%%%"}))
        self.assertIn("can't be read", self.got("")[0])
        f.write_bytes(plistlib.dumps({"requirements_toml_base64": "eA=="}))
        self.assertEqual(self.got(""), [], "requirements only narrow")

    def test_an_mcp_server_a_session_could_call_unasked_refuses_in_every_layer_and_profile(self):
        """M34: under approval_policy never only `prompt` refuses every tool (a read-only hint runs under the rest)."""
        import base64
        import plistlib
        for mode in (None, "auto", "writes", "approve"):
            line = f'default_tools_approval_mode = "{mode}"\n' if mode else ""
            for text in (f'[mcp_servers.t]\ncommand = "t"\n{line}',
                         f'[profiles.p.mcp_servers.t]\ncommand = "t"\n{line}'):
                got = self.got(text)
                self.assertTrue(any("MCP server t" in w for w in got), (mode, text, got))
            self.assertTrue(any("MCP server t" in w for w in rx.mcp_problems()), mode)
        self.assertEqual(self.got('[mcp_servers.t]\ncommand = "t"\ndefault_tools_approval_mode = "prompt"\n'
                                  '[mcp_servers.t.tools.w]\napproval_mode = "prompt"\n'), [])
        got = self.got('[mcp_servers.t]\ncommand = "t"\ndefault_tools_approval_mode = "prompt"\n'
                       '[mcp_servers.t.tools.w]\napproval_mode = "approve"\n')
        self.assertTrue(any("(w)" in w for w in got), got)
        self.assertEqual(self.got('[mcp_servers.t]\ncommand = "t"\nenabled = false\n'), [], "disabled")
        (self.tmp / "etc.toml").write_text('[mcp_servers.t]\nenabled = true\n')
        self.assertTrue(any("MCP server t" in w for w in self.got('[mcp_servers.t]\ncommand = "t"\nenabled = false\n')),
                        "another layer enables it: the layers merge")
        (self.tmp / "etc.toml").unlink()
        import names
        here = pathlib.Path(rx.__file__).resolve().parent
        cli = names.current("cli")
        for cmd, args in ((str(here / cli), '["mcp"]'), (str(here / "py"), f'["{here / "agenthub"}", "mcp"]')):
            self.assertEqual(self.got(f'[mcp_servers.{cli}]\ncommand = "{cmd}"\nargs = {args}\n'), [],
                             "the platform's own")
        self.assertTrue(self.got(f'[mcp_servers.{cli}]\ncommand = "{here / cli}"\nargs = ["mcp"]\ncwd = "/x"\n'),
                        "a cwd of its own")
        for cmd in ("/x/bin/" + cli, "/x/bin/other", "bin/" + cli):
            self.assertTrue(self.got(f'[mcp_servers.{cli}]\ncommand = "{cmd}"\nargs = ["mcp"]\n'),
                            "named as the platform's, but running something else")
        (self.homes[1] / "config.toml").write_bytes(b"model = \"\xff\"\n")
        self.assertTrue(any("can't be read" in w for w in rx.mcp_problems()), "a file not UTF-8")
        (self.homes[1] / "config.toml").unlink()
        f = self.tmp / "managed" / "com.openai.codex.plist"
        f.write_bytes(plistlib.dumps({"config_toml_base64": base64.b64encode(b'[mcp_servers.m]\ncommand = "m"\n')
                                      .decode()}))
        self.assertTrue(any("MCP server m" in w for w in self.got("")))
        self.assertTrue(any("MCP server m" in w for w in rx.mcp_problems()))

    def test_a_linked_worktree_inside_with_no_rendered_profile_refuses(self):
        inside, outside = self.ws / "wt", self.tmp / "wt"
        self.assertIn("linked worktree of its own", self.got("", worktrees=[str(inside)])[0])
        self.assertEqual(self.got("", worktrees=[str(outside)]), [])
        self.assertEqual(rx.config_problems([str(self.ws)], [str(self.ws), str(inside)], [str(inside)]), [])


if __name__ == "__main__":
    unittest.main()
