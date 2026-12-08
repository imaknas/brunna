"""Codex's distribution port (docs/design/runtime-versions.md section 1, "12-08: the native builds"): the newest version
the vendor publishes, whether it publishes one, an exact version's package for this machine downloaded into a folder of
its own, checked against the sha256 its release metadata and its SHA256SUMS both name, unpacked through tarfile's data
filter and recorded file by file (native.json), and the distribution check that reads that record. The vendor's release
service is a stand-in here (urlopen patched): no network, nothing of the vendor's run."""
import hashlib
import io
import json
import pathlib
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import conformance_codex  # noqa: E402
import runtime_codex as rx  # noqa: E402
import runtime_ports  # noqa: E402

TARGET = ("codex-darwin-arm64", "aarch64-apple-darwin")
ASSET = f"codex-package-{TARGET[1]}.tar.gz"


def says(version: str) -> bytes:
    return f'#!/bin/sh\necho "codex-cli {version}"\n'.encode()


def package(version: str, said: str | None = None, layout_version: str | None = None, target: str = TARGET[1],
            extra: dict | None = None, link: tuple[str, str] | None = None,
            hardlink: tuple[str, str] | None = None) -> bytes:
    """A codex-package tarball as the vendor's: bin/codex (a script saying a version), its code-mode host and exec server,
    codex-path/rg, codex-package.json; extra: more files (name → bytes); link: a symbolic link (name, target)."""
    files = {"bin/codex": says(said or version), "bin/codex-code-mode-host": b"#!/bin/sh\n",
             "bin/codex-exec-server": b"#!/bin/sh\n", "codex-path/rg": b"#!/bin/sh\n",
             "codex-resources/voice/NOTICE.md": b"notice\n",
             "codex-package.json": json.dumps({"layoutVersion": 1, "version": layout_version or version, "target": target,
                                               "variant": "codex", "entrypoint": "bin/codex",
                                               "execServer": "bin/codex-exec-server", "resourcesDir": "codex-resources",
                                               "pathDir": "codex-path"}).encode(), **(extra or {})}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, body in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(body), 0o755 if not name.endswith((".json", ".md")) else 0o644
            tf.addfile(info, io.BytesIO(body))
        for kind, pair in ((tarfile.SYMTYPE, link), (tarfile.LNKTYPE, hardlink)):
            if pair:
                info = tarfile.TarInfo(pair[0])
                info.type, info.linkname = kind, pair[1]
                tf.addfile(info)
    return buf.getvalue()


class Vendor:
    """releases.openai.com/codex as files: channels/latest, releases/<v>/release.json, …/codex-package_SHA256SUMS and the
    packages."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.urls: list[str] = []

    def publish(self, version, body=None, digest=None, sums=None, asset=ASSET, tag=None, latest=False):
        body = package(version) if body is None else body
        sha = hashlib.sha256(body).hexdigest()
        base = f"{rx.RELEASES}/releases/{version}"
        self.files[f"{base}/{asset}"] = body
        doc = {"tag_name": tag or f"rust-v{version}",
               "assets": [{"name": asset, "digest": f"sha256:{digest or sha}",
                           "browser_download_url": f"{base}/{asset}"},
                          {"name": rx.SUMS_ASSET, "digest": "sha256:" + "0" * 64,
                           "browser_download_url": f"{base}/{rx.SUMS_ASSET}"}]}
        self.files[f"{base}/release.json"] = json.dumps(doc).encode()
        self.files[f"{base}/{rx.SUMS_ASSET}"] = (sums if sums is not None else
                                                 f"{'1' * 64}  codex-app-server-package-x.tar.gz\n{sha}  {asset}\n").encode()
        if latest:
            self.files[f"{rx.RELEASES}/channels/latest"] = self.files[f"{base}/release.json"]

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
        self.tmp = pathlib.Path(d.name).resolve()
        self.vendor = Vendor()
        for p in (mock.patch("urllib.request.urlopen", self.vendor.urlopen),
                  mock.patch.object(rx, "_target", lambda: TARGET),
                  mock.patch("i18n.lang", lambda: "en")):
            p.start()
            self.addCleanup(p.stop)

    def test_it_is_a_port_codex_has_and_no_npm_is_needed(self):
        self.assertIn("distribution", runtime_ports.capabilities("codex"))
        self.assertFalse(hasattr(rx, "published"), "the vendor keeps no list: asked per version")
        with mock.patch("hubconf.nvm_bin", lambda: None):
            self.assertIsNone(rx.install_blocker(), "nvm isn't needed for the store's copy")
        with mock.patch.object(rx, "_target", lambda: None):
            self.assertIn("no build", rx.install_blocker())

    def test_latest(self):
        self.vendor.publish("0.174.0", latest=True)
        self.assertEqual(rx.latest(), "0.174.0")
        for bad in (b"", b"{}", b'{"tag_name": "v0.174.0", "assets": []}', b'{"tag_name": "rust-v0.175.0-alpha.1", '
                    b'"assets": []}', b'{"tag_name": "rust-v0.174.0"}', b"<html>"):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                self.vendor.files[f"{rx.RELEASES}/channels/latest"] = bad
                rx.latest()
        del self.vendor.files[f"{rx.RELEASES}/channels/latest"]
        with self.assertRaises(RuntimeError):
            rx.latest()

    def test_publishes(self):
        self.vendor.publish("0.174.0")
        self.vendor.publish("0.173.0", asset="codex-package-x86_64-unknown-linux-musl.tar.gz")
        self.vendor.publish("0.172.0", tag="rust-v0.171.0")
        self.vendor.publish("0.171.0", digest="not-a-hash")
        self.assertTrue(rx.publishes("0.174.0"))
        self.assertFalse(rx.publishes("0.173.0"), "no package for this machine")
        self.assertFalse(rx.publishes("0.175.0"), "not published (404)")
        self.assertFalse(rx.publishes("latest"))
        for version in ("0.172.0", "0.171.0"):   # another release's metadata, a digest that isn't a sha256
            with self.subTest(version=version), self.assertRaises(RuntimeError):
                rx.publishes(version)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")), self.assertRaises(RuntimeError):
            rx.publishes("0.174.0")
        forbidden = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=forbidden), self.assertRaises(RuntimeError):
            rx.publishes("0.174.0")   # a block or a limit isn't "not published"
        with mock.patch.object(rx, "_target", lambda: None):
            self.assertFalse(rx.publishes("0.174.0"), "no build for this machine")

    def test_install_record_and_check(self):
        self.vendor.publish("0.174.0")
        folder = self.tmp / "store" / "0.174.0"
        exe = rx.install("0.174.0", folder)
        self.assertEqual(exe, folder / "bin" / "codex")
        self.assertEqual(rx.version_of(exe), "0.174.0")
        self.assertEqual(rx.executables(exe), [folder / "bin" / "codex", folder / "bin" / "codex-code-mode-host",
                                               folder / "bin" / "codex-exec-server", folder / "codex-path" / "rg"])
        record = json.loads((folder / rx.NATIVE_RECORD).read_text())
        body = self.vendor.files[f"{rx.RELEASES}/releases/0.174.0/{ASSET}"]
        self.assertEqual(record["checksum"], hashlib.sha256(body).hexdigest())
        self.assertEqual(sorted(record["files"]), ["bin/codex", "bin/codex-code-mode-host", "bin/codex-exec-server",
                                                   "codex-path/rg"])
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["bin", "codex-package.json", "codex-path", "codex-resources", rx.NATIVE_RECORD],
                         "no part file or version home left")
        self.assertEqual((rx.record_problems(folder), rx.layout_problems(folder, "0.174.0")), ([], []))
        self.assertTrue(rx.layout_problems(folder, "0.173.0"), "another version")

        # the distribution check: the record read back, then one executable changed
        with mock.patch.object(rx, "binary", lambda: str(exe)):
            self.assertEqual(conformance_codex.distribution_integrity(None).state, "pass")
            (folder / "codex-path" / "rg").write_bytes(b"#!/bin/sh\necho changed\n")
            got = conformance_codex.distribution_integrity(None)
        self.assertEqual(got.state, "fail")
        self.assertIn("codex-path/rg", got.reason)

    def test_install_refusals(self):
        bad_sha = "0" * 64
        self.vendor.publish("0.170.1", digest=bad_sha, sums=f"{bad_sha}  {ASSET}\n")
        self.vendor.publish("0.170.2", sums=f"{'2' * 64}  {ASSET}\n")
        self.vendor.publish("0.170.3", sums="")
        self.vendor.publish("0.170.4", body=package("0.170.4", layout_version="0.170.0"))
        self.vendor.publish("0.170.5", body=package("0.170.5", target="x86_64-unknown-linux-musl"))
        self.vendor.publish("0.170.6", body=package("0.170.6", said="0.170.0"))
        self.vendor.publish("0.170.7", body=package("0.170.7", extra={"installed.json": b"{}"}))
        self.vendor.publish("0.170.8", body=b"not a tarball")
        self.vendor.publish("0.170.9", body=package("0.170.9", extra={"../escape": b"x"}))
        self.vendor.publish("0.170.10", body=package("0.170.10", link=("bin/outside", "/etc/passwd")))
        _ = rx._
        cases = {"0.170.1": _("the download doesn't match the vendor's checksum"),
                 "0.170.2": _("the release's {file} doesn't name the checksum its metadata gives {asset}",
                              file=rx.SUMS_ASSET, asset=ASSET),
                 "0.170.3": _("the release's {file} doesn't name the checksum its metadata gives {asset}",
                              file=rx.SUMS_ASSET, asset=ASSET),
                 "0.170.4": _("the platform build in {folder} isn't Codex {version} for this machine",
                              folder=self.tmp / "0.170.4", version="0.170.4"),
                 "0.170.5": _("the platform build in {folder} isn't Codex {version} for this machine",
                              folder=self.tmp / "0.170.5", version="0.170.5"),
                 "0.170.6": _("the installed codex does not say version {version}", version="0.170.6"),
                 "0.170.7": _("the package names a file the store keeps beside it"),
                 "0.170.8": _("the package could not be unpacked: {error}", error="ReadError"),
                 "0.170.9": _("the package could not be unpacked: {error}", error="OutsideDestinationError"),
                 "0.170.10": _("the package could not be unpacked: {error}", error="AbsoluteLinkError"),
                 "0.170.12": _("the vendor publishes no build of {version} for {target}", version="0.170.12",
                               target=TARGET[1])}
        for version, said in cases.items():
            with self.subTest(version=version), self.assertRaises(RuntimeError) as cm:
                rx.install(version, self.tmp / version)
            self.assertEqual(str(cm.exception), said)
            self.assertFalse((self.tmp / version / ".package.part").exists(), "no part file left")
        self.assertFalse((self.tmp / "escape").exists(), "nothing written outside the folder")
        del self.vendor.files[f"{rx.RELEASES}/releases/0.170.1/{rx.SUMS_ASSET}"]
        with self.assertRaises(RuntimeError) as cm:
            rx.install("0.170.1", self.tmp / "nosums")
        self.assertIn(rx.SUMS_ASSET, str(cm.exception))
        with self.assertRaises(RuntimeError):
            rx.install("latest", self.tmp / "x")
        with mock.patch.object(rx, "_target", lambda: None):
            blocker = rx.install_blocker()
            with self.assertRaises(RuntimeError) as cm:
                rx.install("0.174.0", self.tmp / "nowhere")
        self.assertEqual(str(cm.exception), blocker)

    def test_a_package_naming_the_stores_files_however_spelled_or_leaving_the_folder(self):
        names = ("installed.json", "/installed.json", "//native.json", "bin/../installed.json", "promoted.json",
                 ".verified", ".lock", "./.verified")
        for i, name in enumerate(names):
            version = f"0.171.{i}"
            self.vendor.publish(version, body=package(version, extra={name: b"{}"}))
            with self.subTest(name=name), self.assertRaises(RuntimeError) as cm:
                rx.install(version, self.tmp / version)
            self.assertEqual(str(cm.exception), rx._("the package names a file the store keeps beside it"))
            self.assertFalse((self.tmp / version / "bin").exists(), "refused before anything is written")
        self.vendor.publish("0.171.20", body=package("0.171.20", link=("bin/up", "../../outside")))
        self.vendor.publish("0.171.21", body=package("0.171.21", hardlink=("bin/hard", "../outside")))
        for version in ("0.171.20", "0.171.21"):
            with self.subTest(version=version), self.assertRaises(RuntimeError) as cm:
                rx.install(version, self.tmp / "store" / version)
            self.assertIn(rx._("the package could not be unpacked: {error}", error="")[:20], str(cm.exception))

    def test_a_package_listed_with_no_sha256_cant_be_told(self):
        self.vendor.publish("0.174.0")
        key = f"{rx.RELEASES}/releases/0.174.0/release.json"
        doc = json.loads(self.vendor.files[key])
        for digest in (None, "", "sha512:abc"):
            with self.subTest(digest=digest):
                doc["assets"][0]["digest"] = digest
                self.vendor.files[key] = json.dumps(doc).encode()
                with self.assertRaises(RuntimeError):
                    rx.publishes("0.174.0")

    def test_a_package_unpacking_to_more_than_a_package_can_be(self):
        self.vendor.publish("0.174.0")
        with mock.patch.object(rx, "UNPACKED_MAX", 64), self.assertRaises(RuntimeError) as cm:
            rx.install("0.174.0", self.tmp / "bomb")
        self.assertEqual(str(cm.exception), rx._("the package unpacks to more than a Codex package can be"))
        self.assertFalse((self.tmp / "bomb" / "bin").exists())

    def test_a_package_larger_than_a_package_can_be(self):
        self.vendor.publish("0.174.0")
        with mock.patch.object(rx, "PACKAGE_MAX", 64), self.assertRaises(RuntimeError) as cm:
            rx.install("0.174.0", self.tmp / "big")
        self.assertEqual(str(cm.exception), rx._("the download is larger than a Codex package can be"))

    def test_record_problems(self):
        self.vendor.publish("0.174.0")
        folder = self.tmp / "c"
        rx.install("0.174.0", folder)
        rec = json.loads((folder / rx.NATIVE_RECORD).read_text())
        for doc in ({**rec, "files": {}}, {**rec, "checksum": "x"}, {**rec, "files": {"../../etc/hosts": "0" * 64}}):
            with self.subTest(doc=doc):
                (folder / rx.NATIVE_RECORD).write_text(json.dumps(doc))
                self.assertTrue(rx.record_problems(folder))
        (folder / rx.NATIVE_RECORD).unlink()
        self.assertTrue(rx.record_problems(folder))

    def test_an_npm_copy_from_before_is_still_checked_by_its_lockfile(self):
        prefix = self.tmp / "runtimes" / "codex" / "0.172.0"
        vendor = rx.vendor_folder(prefix)
        (vendor / "bin").mkdir(parents=True)
        exe = vendor / "bin" / "codex"
        exe.write_bytes(says("0.172.0"))
        exe.chmod(0o755)
        (vendor / "codex-package.json").write_text(json.dumps({"version": "0.172.0", "target": TARGET[1],
                                                               "entrypoint": "bin/codex"}))
        pkgs = {"": {}, "node_modules/@openai/codex": {"resolved": "https://r/c.tgz", "integrity": "sha512-a"}}
        (prefix / "package-lock.json").write_text(json.dumps({"packages": pkgs}))
        with mock.patch.object(rx, "binary", lambda: str(exe)):
            self.assertEqual(conformance_codex.distribution_integrity(None).state, "pass")
            (prefix / "package-lock.json").unlink()
            self.assertEqual(conformance_codex.distribution_integrity(None).state, "fail")
        other = self.tmp / "elsewhere" / "codex"
        other.parent.mkdir()
        other.write_bytes(says("0.172.0"))
        other.chmod(0o755)
        with mock.patch.object(rx, "binary", lambda: str(other)):
            self.assertEqual(conformance_codex.distribution_integrity(None).state, "error")


if __name__ == "__main__":
    unittest.main()
