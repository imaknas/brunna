"""A sandboxed process can't trade its own writable folder for a link to somewhere else: the profile is rebuilt from
the configured paths on every run, and an allow names what a path resolves to, so a root moved away and replaced by a
link to the credentials would be granted them on the next run. Both adapters refuse a root that is a link (nothing
runs); Seatbelt also pins each root's entry (its subpath allow covers the entry itself, so the process could move it),
while under Landlock a root's entry is in its parent, which only a root nested in another writable folder exposes, and
the refusal covers that.

    bin/py -m unittest tests.test_sandbox_root_pins
"""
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
import landlock  # noqa: E402
import seatbelt  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws, self.target = self.tmp / "ws", self.tmp / "secrets"
        self.ws.mkdir()
        self.target.mkdir()
        (self.target / "key").write_text("token")

    def pol(self):
        return {"workspace": self.ws, "write": [], "other_projects": [], "deny_read": [str(self.target)],
                "credentials": [], "credential_files": []}


class Refused(Base):
    def test_a_root_the_sandbox_could_have_linked_is_refused_by_both_adapters(self):
        """a runtime folder inside the workspace, swapped for a link by the workspace's own process"""
        rt = self.ws / "rt"
        rt.symlink_to(self.target)
        with self.assertRaises(OSError) as e:
            seatbelt.service_profile(self.pol(), [self.ws, rt])
        self.assertIn("is a link", str(e.exception))
        with self.assertRaises(OSError):
            landlock.plan(self.pol(), [self.ws, rt])

    def test_a_link_in_the_temp_area_is_refused(self):
        link = pathlib.Path(tempfile.mkdtemp(dir="/tmp")) / "root"
        self.addCleanup(shutil.rmtree, link.parent, ignore_errors=True)
        link.symlink_to(self.target)
        with self.assertRaises(OSError):   # each adapter's own temp area: this machine's /tmp is one of them
            if sys.platform == "darwin":
                seatbelt.service_profile(self.pol(), [self.ws, link])
            else:
                landlock.plan(self.pol(), [self.ws, link])

    def test_a_link_the_owner_made_elsewhere_is_followed(self):
        """elsewhere: outside the roots and the temp area (the test's own folder stands in for one, so the temp area is
        moved away: on a machine whose test folder is the system temp, CI's, a link there is one the sandbox could make)"""
        self.enterContext(mock.patch.object(seatbelt, "TMP", ["/nonexistent-temp"]))
        self.enterContext(mock.patch.object(landlock, "TMP", ["/nonexistent-temp"]))
        (self.tmp / "alias").mkdir()
        (self.tmp / "alias" / "ws").symlink_to(self.ws)
        p = seatbelt.service_profile(self.pol(), [self.tmp / "alias" / "ws"])
        self.assertIn(f'(subpath "{self.ws}")', p)
        landlock.plan(self.pol(), [self.tmp / "alias" / "ws"])

    def test_folders_above_a_root_may_be_links(self):
        (self.tmp / "via").symlink_to(self.tmp)
        seatbelt.service_profile(self.pol(), [self.tmp / "via" / "ws"])
        landlock.plan(self.pol(), [self.tmp / "via" / "ws"])

    def test_the_profile_pins_each_roots_entry(self):
        p = seatbelt.service_profile(self.pol(), [self.ws])
        self.assertIn(f'(deny file-write-unlink (literal "{self.ws}"))', p)
        self.assertIn(f'(deny file-write-create (require-all (literal "{self.ws}") (vnode-type SYMLINK)))', p)


@unittest.skipUnless(sys.platform == "darwin" and os.path.exists(seatbelt.SANDBOX_EXEC), "Seatbelt only")
class Seatbelt(Base):
    def run_in(self, script: str) -> subprocess.CompletedProcess:
        prof = seatbelt.service_profile(self.pol(), [self.ws])
        return subprocess.run([seatbelt.SANDBOX_EXEC, "-p", prof, "/bin/sh", "-c", script], cwd=self.tmp,
                              capture_output=True, text=True, timeout=60, env={"WS": str(self.ws), "T": str(self.target),
                                                                               "PATH": "/usr/bin:/bin"})

    def test_the_root_cant_be_moved_away_or_replaced(self):
        r = self.run_in('mv "$WS" "$WS.old"; rmdir "$WS"; ln -s "$T" "$WS"; echo done')
        self.assertTrue(self.ws.is_dir() and not self.ws.is_symlink(), r.stdout + r.stderr)
        self.assertFalse((self.tmp / "ws.old").exists())

    def test_inside_the_root_stays_writable(self):
        r = self.run_in('mkdir "$WS/a" && echo x > "$WS/a/f" && mv "$WS/a" "$WS/b" && rm -r "$WS/b" && echo ok')
        self.assertIn("ok", r.stdout, r.stderr)

    def test_a_root_not_made_yet_can_be_made_but_not_as_a_link(self):
        self.ws.rmdir()
        r = self.run_in('ln -s "$T" "$WS"; echo ---; ls "$WS"')
        self.assertFalse(self.ws.is_symlink(), r.stdout + r.stderr)
        r = self.run_in('mkdir "$WS" && echo made')
        self.assertIn("made", r.stdout, r.stderr)


if __name__ == "__main__":
    unittest.main()
