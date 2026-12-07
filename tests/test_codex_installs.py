"""Every Codex binary on the machine (docs/design/git-broker.md, "Step 4, Codex: what is left", slice 2): what
runtime_codex.installs() finds in each install kind, each resolved to the native binary it runs (never npm's node shim,
whose text is the same across versions), and that a place it can't read makes it answer None. Built from fake
installs laid out as the ones measured 12-07 (npm's vendor/<triple>/ and the managed daemon's releases/, each with its
codex-package.json); nothing is run.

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
OTHER = ("x86_64" if ARCH == "aarch64" else "aarch64") + TRIPLE[len(ARCH):]
NATIVE = b"\xcf\xfa\xed\xfe native"
SHIM = b"#!/usr/bin/env node\n// Unified entry point for the Codex CLI.\n"


class Installs(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="ci")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        t = self.tmp
        self.home, self.brew, self.apps, self.pathdir = t / "home", t / "brew", t / "Apps", t / "pathbin"
        for d in (self.home, self.brew, self.apps, self.pathdir):
            d.mkdir()
        self.store = None
        self.shell = {"PATH": "", "CODEX_HOME": "", "CARGO_HOME": "", "NPM_CONFIG_PREFIX": "", "PNPM_HOME": "",
                      "BUN_INSTALL": "", "VOLTA_HOME": ""}
        self.projects = {}

        def shell():
            if self.shell is None:
                raise rx.Unlistable("the login shell didn't answer")
            return self.shell
        for target, name, value in ((hubconf, "nvm_dir", lambda: t / "nvm"),
                                    (hubconf, "projects", lambda: self.projects),
                                    (rx, "_shell_env", shell),
                                    (rx, "_NODE_PREFIXES", (str(t / "npm-global"),)),
                                    (rx, "_WALKED", (str(t / "npx"), str(t / "ext"))),
                                    (hubconf, "nvm_bin", lambda: None),
                                    (hubconf, "LAUNCHD_PATH", ""),
                                    (rx, "codex_homes", lambda extra=(): [self.home / ".codex", *(pathlib.Path(x) for x in extra if x)]),
                                    (rx, "_BREW_PREFIXES", (str(self.brew),)),
                                    (rx, "_APP_FOLDERS", (str(self.apps),)),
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

    def kinds(self, got) -> dict:
        return {(x["kind"], x["path"], x["version"]) for x in got}

    def test_each_kind_is_found_as_the_native_binary_it_runs(self):
        shim, (npm,) = self.npm("v24.19.0", "0.172.0")
        old = self.layout(self.home / ".codex" / "packages" / "app-server-daemon" / "releases" / f"0.173.0-{TRIPLE}", "0.173.0")
        new = self.layout(self.home / ".codex" / "packages" / "app-server-daemon" / "releases" / f"0.174.0-{TRIPLE}", "0.174.0")
        formula = self.file(self.brew / "Cellar" / "codex" / "0.175.0" / "bin" / "codex", NATIVE + b"brew")
        cask = self.file(self.brew / "Caskroom" / "codex" / "0.175.0" / f"codex-{TRIPLE}", NATIVE + b"cask")
        cargo = self.file(self.home / ".cargo" / "bin" / "codex", NATIVE + b"cargo")
        app = self.file(self.apps / "Codex.app" / "Contents" / "Resources" / "codex", NATIVE + b"app")
        (self.pathdir / "codex").symlink_to(shim)   # nvm's bin/codex: the shim, so npm's native, listed once
        store = self.file(self.tmp / "store" / "0.172.0" / "codex", NATIVE + b"store")
        self.store = type("E", (), {"version": "0.172.0", "exe": store})()
        got = rx.installs()
        self.assertEqual(self.kinds(got), {
            ("store", str(store), "0.172.0"), ("npm", str(npm), "0.172.0"), ("daemon", str(old), "0.173.0"),
            ("daemon", str(new), "0.174.0"), ("homebrew", str(formula), None), ("homebrew", str(cask), None),
            ("cargo", str(cargo), None), ("app", str(app), None)})
        self.assertFalse(any(x["path"] == str(shim) for x in got), "never the shim")

    def test_a_shim_whose_binary_cant_be_told_is_listed_with_no_path(self):
        shim, _natives = self.npm("v24.19.0", "0.172.0", triples=(TRIPLE, TRIPLE.replace("-", "-x-", 1)))
        self.assertIsNone(rx.native_binary(shim), "two binaries for this machine: none chosen")
        other, _n = self.npm("v22.0.0", "0.170.0", triples=(OTHER,))
        self.assertIsNone(rx.native_binary(other), "only another machine's")
        (self.pathdir / "codex").symlink_to(other)
        got = rx.installs()
        self.assertTrue(any(x["kind"] == "path" and x["path"] is None for x in got), got)

    def test_a_layout_file_that_points_outside_or_cant_be_read_makes_it_not_answer(self):
        folder = self.home / ".codex" / "packages" / "app-server-daemon" / "releases" / f"0.174.0-{TRIPLE}"
        self.layout(folder, "0.174.0", entry="../../../../x")
        self.assertIsNone(rx.installs())
        self.file(folder / "codex-package.json", b"{not json", 0o644)
        self.assertIsNone(rx.installs())

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_a_place_that_cant_be_read_makes_it_not_answer(self):
        self.npm("v24.19.0", "0.172.0")
        self.assertIsNotNone(rx.installs())
        d = self.home / ".codex" / "packages"
        d.mkdir(parents=True)
        d.chmod(0)
        self.addCleanup(d.chmod, 0o755)
        self.assertIsNone(rx.installs())

    def test_a_version_it_doesnt_record_is_none(self):
        _shim, (npm,) = self.npm("v24.19.0", "0.172.0-alpha.1")
        self.assertEqual(self.kinds(rx.installs()), {("npm", str(npm), None)})


    def test_npx_and_a_project_local_install_hoist_the_platform_package_beside_it(self):
        def hoisted(top, version):
            nm = top / "node_modules" / "@openai"
            self.file(nm / "codex" / "bin" / "codex.js", SHIM)
            return nm / "codex" / "bin" / "codex.js", self.layout(nm / f"codex-{TRIPLE}" / "vendor" / TRIPLE, version)
        shim, npx = hoisted(self.tmp / "npx" / "c51fd8e4d04c136d", "0.165.0")
        self.assertEqual(rx.native_binary(shim), str(npx))
        ws = self.tmp / "ws"
        _s, local = hoisted(ws / "tools", "0.160.0")
        got = rx.installs()
        self.assertIn(("package", str(npx), "0.165.0"), self.kinds(got))
        self.assertNotIn(str(local), [x["path"] for x in got], "a project not switched on isn't walked")
        self.projects = {"proj": {"name": "proj", "paths": {"workspace": str(ws)},
                                  "enforce": {"sandbox": True, "git": "platform"}}}
        self.assertIn(("project", str(local), "0.160.0"), self.kinds(rx.installs()))

    def test_an_editor_extension_and_another_global_prefix(self):
        ext = self.file(self.tmp / "ext" / "openai.chatgpt-1.0" / "bin" / TRIPLE / "codex", NATIVE + b"ext")
        self.file(self.tmp / "ext" / "openai.chatgpt-1.0" / "bin" / OTHER / "codex", NATIVE + b"other")
        prefix = self.tmp / "npm-global" / "lib" / "node_modules" / "@openai" / "codex"
        self.file(prefix / "bin" / "codex.js", SHIM)
        glob = self.layout(prefix / "node_modules" / "@openai" / f"codex-{TRIPLE}" / "vendor" / TRIPLE, "0.171.0")
        self.assertEqual(self.kinds(rx.installs()), {("package", str(ext), None), ("npm", str(glob), "0.171.0")},
                         "another machine's binary is left out")

    def test_the_login_shells_path_and_codex_home_are_read_and_its_silence_refuses(self):
        other = self.tmp / "shellbin"
        f = self.file(other / "codex", NATIVE + b"shell")
        home2 = self.tmp / "home2"
        rel = self.layout(home2 / "packages" / "app-server-daemon" / "releases" / f"0.175.0-{TRIPLE}", "0.175.0")
        self.shell.update({"PATH": str(other), "CODEX_HOME": str(home2)})
        self.assertEqual(self.kinds(rx.installs()), {("path", str(f), None), ("daemon", str(rel), "0.175.0")})
        self.shell = None
        self.assertIsNone(rx.installs())

    def test_a_stray_file_where_a_folder_is_looked_for_is_passed_over(self):
        rels = self.home / ".codex" / "packages" / "app-server-daemon" / "releases"
        new = self.layout(rels / f"0.174.0-{TRIPLE}", "0.174.0")
        self.file(rels / ".DS_Store", b"x", 0o644)
        self.file(rels.parent / "auto-update-version", b"0.174.0", 0o644)
        self.assertEqual(self.kinds(rx.installs()), {("daemon", str(new), "0.174.0")})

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

    def test_a_walk_past_its_cap_makes_it_not_answer(self):
        for i in range(5):
            self.file(self.tmp / "npx" / f"d{i}" / "f", b"x", 0o644)
        with mock.patch.object(rx, "WALK_CAP", 4):
            self.assertIsNone(rx.installs())


if __name__ == "__main__":
    unittest.main()
