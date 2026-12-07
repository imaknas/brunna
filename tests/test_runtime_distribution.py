"""Claude Code's distribution port (docs/design/runtime-versions.md section 1, "12-08: the native builds"): the newest
version the vendor publishes, whether it publishes one, an exact version's native executable downloaded into a folder of
its own and checked against the vendor's manifest (size and sha256), what an executable says it is, and what keeps a run
of that copy from updating itself. The vendor's download service is a stand-in here (urlopen patched): no network.
The binary a platform run starts is chosen in process only (check_binary), never by an environment variable."""
import hashlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import conformance_claude  # noqa: E402
import runtime_claude  # noqa: E402
import runtime_ports  # noqa: E402

_REAL_PLATFORM = runtime_claude._platform   # before any test patches it


def says(version: str) -> bytes:
    return f'#!/bin/sh\necho "{version} (Claude Code)"\n'.encode()


class Vendor:
    """downloads.claude.ai as files: <base>/latest, <base>/<v>/manifest.json, <base>/<v>/<platform>/claude."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.urls: list[str] = []

    def publish(self, version, body=None, platform="darwin-arm64", checksum=None, size=None):
        body = says(version) if body is None else body
        base = f"{runtime_claude.DOWNLOADS}/{version}"
        self.files[f"{base}/{platform}/claude"] = body
        self.files[f"{base}/manifest.json"] = json.dumps({"version": version, "platforms": {platform: {
            "binary": "claude", "checksum": checksum or hashlib.sha256(body).hexdigest(),
            "size": len(body) if size is None else size}}}).encode()

    def urlopen(self, req, timeout=None):
        url = req.full_url
        self.urls.append(url)
        if url not in self.files:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return io.BytesIO(self.files[url])


class Distribution(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name)
        self.vendor = Vendor()
        for p in (mock.patch("urllib.request.urlopen", self.vendor.urlopen),
                  mock.patch.object(runtime_claude, "_platform", lambda: "darwin-arm64")):
            p.start()
            self.addCleanup(p.stop)

    def test_it_is_a_port_claude_has_and_others_lack(self):
        self.assertIn("distribution", runtime_ports.capabilities("claude"))
        for name in ("acp", "command", "none", "fake"):
            self.assertNotIn("distribution", runtime_ports.capabilities(name), name)
        self.assertIn("distribution", runtime_ports.OPTIONAL, "a runtime without it still loads")
        self.assertTrue(runtime_ports.unversioned("acp"))
        self.assertFalse(runtime_ports.unversioned("claude"))
        self.assertFalse(runtime_ports.unversioned("none"), "no platform runs, nothing to version")
        self.assertRegex(runtime_claude.MIN_VERSION, r"^\d+\.\d+\.\d+$")

    def test_latest(self):
        self.vendor.files[f"{runtime_claude.DOWNLOADS}/latest"] = b"2.1.400\n"
        self.assertEqual(runtime_claude.latest(), "2.1.400")
        for bad in (b"", b"beta", b"2.1", b"<html>"):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                self.vendor.files[f"{runtime_claude.DOWNLOADS}/latest"] = bad
                runtime_claude.latest()
        del self.vendor.files[f"{runtime_claude.DOWNLOADS}/latest"]
        with self.assertRaises(RuntimeError):
            runtime_claude.latest()

    def test_publishes(self):
        self.vendor.publish("2.1.400")
        self.vendor.publish("2.1.401", platform="linux-x64")
        self.assertTrue(runtime_claude.publishes("2.1.400"))
        self.assertFalse(runtime_claude.publishes("2.1.401"), "no build for this machine")
        self.assertFalse(runtime_claude.publishes("2.1.402"), "not published (404)")
        self.assertFalse(runtime_claude.publishes("latest"))
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")), self.assertRaises(RuntimeError):
            runtime_claude.publishes("2.1.400")
        forbidden = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=forbidden), self.assertRaises(RuntimeError):
            runtime_claude.publishes("2.1.400")   # a block or a limit isn't "not published"
        import http.client
        with mock.patch("urllib.request.urlopen", side_effect=http.client.IncompleteRead(b"")), \
                self.assertRaises(RuntimeError):
            runtime_claude.publishes("2.1.400")
        self.vendor.files[f"{runtime_claude.DOWNLOADS}/2.1.406/manifest.json"] = b'{"version": "2.1.406", "platforms": []}'
        with self.assertRaises(RuntimeError):
            runtime_claude.publishes("2.1.406")

    def test_install_and_version(self):
        self.vendor.publish("2.1.400")
        folder = self.tmp / "store" / "2.1.400"
        exe = runtime_claude.install("2.1.400", folder)
        self.assertEqual(exe, folder / "bin" / "claude")
        self.assertEqual(runtime_claude.version_of(exe), "2.1.400")
        self.assertIsNone(runtime_claude.version_of(self.tmp / "nothing"))
        record = json.loads((folder / runtime_claude.NATIVE_RECORD).read_text())
        self.assertEqual((record["checksum"], record["size"]),
                         (hashlib.sha256(says("2.1.400")).hexdigest(), len(says("2.1.400"))))
        self.assertEqual(sorted(p.name for p in exe.parent.iterdir()), ["claude"], "no part file left")

    def test_install_refusals(self):
        self.vendor.publish("2.1.401", checksum="0" * 64)
        self.vendor.publish("2.1.402", size=3)
        self.vendor.publish("2.1.403", body=says("2.1.399"))
        self.vendor.publish("2.1.404", checksum="not-a-hash")
        _ = runtime_claude._   # the instance's language (the test tiers run in zh-Hant)
        cases = {"2.1.401": _("the download doesn't match the vendor's checksum"),
                 "2.1.402": _("the download is larger than the manifest says"),
                 "2.1.403": _("the installed claude does not say version {version}", version="2.1.403"),
                 "2.1.404": _("the vendor's manifest of {version} has no usable checksum for {platform}",
                              version="2.1.404", platform="darwin-arm64"),
                 "2.1.405": _("the vendor publishes no build of {version} for {platform}", version="2.1.405",
                              platform="darwin-arm64")}
        for version, said in cases.items():
            with self.subTest(version=version), self.assertRaises(RuntimeError) as cm:
                runtime_claude.install(version, self.tmp / version)
            self.assertEqual(str(cm.exception), said)
        with self.assertRaises(RuntimeError):
            runtime_claude.install("latest", self.tmp / "x")
        with mock.patch.object(runtime_claude, "_platform", lambda: None):
            blocker = runtime_claude.install_blocker()
            with self.assertRaises(RuntimeError) as cm:
                runtime_claude.install("2.1.400", self.tmp / "nowhere")
        self.assertEqual(str(cm.exception), blocker)

    def test_install_blocker_is_only_a_missing_build(self):
        self.assertIsNone(runtime_claude.install_blocker(), "no node or npm needed")
        with mock.patch.object(runtime_claude, "_platform", lambda: None), mock.patch("platform.machine", lambda: "z80"):
            self.assertIn("z80", runtime_claude.install_blocker())

    def test_the_distribution_check_reads_the_record(self):
        self.vendor.publish("2.1.400")
        exe = runtime_claude.install("2.1.400", self.tmp / "2.1.400")
        with mock.patch.object(runtime_claude, "binary", lambda: str(exe)):
            self.assertEqual(conformance_claude.distribution(None).state, "pass")
            exe.write_bytes(says("2.1.400") + b"#")
            self.assertEqual(conformance_claude.distribution(None).state, "fail")
        other = self.tmp / "elsewhere" / "claude"
        other.parent.mkdir()
        other.write_bytes(says("2.1.400"))
        with mock.patch.object(runtime_claude, "binary", lambda: str(other)):
            self.assertEqual(conformance_claude.distribution(None).state, "not-checkable")

    def test_platform_names_the_vendors_build(self):
        """As the vendor's installer works it out (setUp's stand-in aside: the function itself)."""
        cases = {("linux", "x86_64", False): "linux-x64", ("linux", "aarch64", False): "linux-arm64",
                 ("linux", "x86_64", True): "linux-x64-musl", ("darwin", "arm64", False): "darwin-arm64",
                 ("win32", "AMD64", False): None, ("linux", "riscv64", False): None}
        for (system, machine, musl), want in cases.items():
            with self.subTest(system=system, machine=machine, musl=musl), \
                    mock.patch.object(runtime_claude.sys, "platform", system), \
                    mock.patch("platform.machine", lambda m=machine: m), \
                    mock.patch.object(pathlib.Path, "exists", lambda self, m=musl: m and "musl" in str(self)):
                self.assertEqual(_REAL_PLATFORM(), want)

    def test_pin_env(self):
        self.assertEqual(runtime_claude.pin_env("/store/claude/2.1.400"),
                         {"DISABLE_AUTOUPDATER": "1", "npm_config_prefix": "/store/claude/.npm-sink"},
                         "a sink beside the copies, never the copy's own folder")


class BinarySeam(unittest.TestCase):
    def tearDown(self):
        runtime_claude.check_binary(None)

    def test_only_in_process(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import store_fixture
        exe = str(store_fixture.stand_in(self))   # outside a check, the store's checked copy
        with mock.patch.object(runtime_claude, "_CHECKED", None), \
                mock.patch.dict(os.environ, {"BRUNNA_CLAUDE": "/evil", "CLAUDE_BINARY": "/evil", "AGENT_HUB_CLAUDE": "/evil"}):
            self.assertEqual(runtime_claude.binary(), exe, "no environment variable chooses it")
        runtime_claude.check_binary("/store/2.1.400/node_modules/.bin/claude")
        self.assertEqual(runtime_claude.binary(), "/store/2.1.400/node_modules/.bin/claude")
        self.assertEqual(runtime_claude._exe(), runtime_claude.binary())
        runtime_claude.check_binary(None)
        self.assertEqual(runtime_claude.binary(), exe)


if __name__ == "__main__":
    unittest.main()
