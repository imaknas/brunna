"""runtime_codex.git_reach: what in a turn's effective access could write a switched-on project's git (docs/design/
git-broker.md, slice 6, 6b)."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bin"))
import policy  # noqa: E402
import runtime_codex as rx  # noqa: E402


def entry(key, access):
    if key.startswith("special:"):
        return {"path": {"type": "special", "value": {"kind": key[len("special:"):]}}, "access": access}
    if any(c in key for c in "*?["):
        return {"path": {"type": "glob_pattern", "pattern": key}, "access": access}
    return {"path": {"type": "path", "path": key}, "access": access}


class Reach(unittest.TestCase):
    def setUp(self):
        self.top = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.top, True)
        self.ws = str(self.top / "workspace" / "p")
        self.rt = str(self.top / "runtime" / "p")
        self.fence = {"names": list(policy.GIT_FENCE_NAMES), "files": list(policy.GIT_FENCE_FILES),
                      "platform_dir": self.ws + "/.brunna", "uv_root": None, "markers": []}
        self.pol = {"workspace": self.ws, "write": [self.rt], "git_fence": self.fence}

    def turn(self, entries, cwd=None, kind="workspace-write", profile=True):
        tc = {"cwd": cwd or self.ws, "sandbox_policy": {"type": kind}}
        if profile:
            tc["permission_profile"] = {"file_system": {"entries": [entry(k, a) for k, a in entries]}}
        return tc

    def platforms(self):
        """What the platform's rendered profile gives a session in the workspace: the readable fence there, the whole
        fence on the runtime folder, both written."""
        out = {"special:root": "read", self.ws: "write", self.rt: "write"}
        out.update(rx.readable_fence(self.ws, self.fence, True))
        out.update(rx.whole_fence(self.rt, self.fence))
        return list(out.items())

    def test_the_platforms_profile_passes(self):
        self.assertEqual(rx.git_reach(self.turn(self.platforms()), self.pol), [])
        self.assertEqual(rx.git_reach(self.turn(self.platforms(), cwd=self.ws + "/sub"), self.pol), [])

    def test_other_sandboxes_and_a_missing_profile_fault(self):
        for kind in ("danger-full-access", "external-sandbox", None, "new-kind"):
            self.assertTrue(rx.git_reach(self.turn(self.platforms(), kind=kind), self.pol), kind)
        self.assertTrue(rx.git_reach(self.turn([], profile=False), self.pol))
        self.assertTrue(rx.git_reach(self.turn([]), self.pol), "an empty profile")

    def test_a_session_above_the_project_with_workspace_write_faults(self):
        above = str(self.top / "workspace")
        got = rx.git_reach(self.turn([("special:root", "read"), (above, "write")], cwd=above), self.pol)
        self.assertTrue(any("without its git fence" in g for g in got), got)
        self.assertTrue(any("grants write over" in g for g in got), got)

    def test_a_session_above_with_the_whole_fence_of_each_root_passes(self):
        above = str(self.top)
        es = [("special:root", "read"), (above, "write"), *rx.whole_fence(self.ws, self.fence).items(),
              *rx.whole_fence(self.rt, self.fence).items()]
        self.assertEqual(rx.git_reach(self.turn(es, cwd=above), self.pol), [])

    def test_a_more_specific_write_inside_a_git_dir_faults_even_under_the_fence(self):
        es = self.platforms() + [(self.ws + "/.git/hooks", "write")]
        got = rx.git_reach(self.turn(es), self.pol)
        self.assertTrue(any("inside" in g and ".git" in g for g in got), got)

    def test_a_recorded_git_dir_outside_the_roots_is_judged_too(self):
        other = str(self.top / "elsewhere" / ".git")
        es = self.platforms() + [(str(self.top / "elsewhere"), "write")]
        got = rx.git_reach(self.turn(es), self.pol, gits=[other])
        self.assertTrue(any(other in g for g in got), got)

    def test_a_turn_in_the_project_writing_outside_its_folders_faults(self):
        es = self.platforms() + [(str(self.top / "notes"), "write")]
        got = rx.git_reach(self.turn(es), self.pol)
        self.assertTrue(any("outside the project's folders" in g for g in got), got)
        es = self.platforms() + [("special:tmpdir", "write"), ("special:slash_tmp", "write")]
        self.assertEqual(rx.git_reach(self.turn(es), self.pol), [], "the temp folders are allowed")

    def test_unknown_special_entries_fault(self):
        for es in ([("special:root", "write")], [("special:somewhere", "read")]):
            self.assertTrue(rx.git_reach(self.turn(self.platforms() + es), self.pol), es)

    def test_a_git_dir_no_entry_covers_faults(self):
        elsewhere = str(self.top / "elsewhere")
        got = rx.git_reach(self.turn([(elsewhere, "write")], cwd=elsewhere), self.pol)
        self.assertTrue(any("no entry covers" in g for g in got), got)

    def test_a_link_to_the_workspace_is_judged_as_the_workspace(self):
        link = self.top / "link"
        os.makedirs(self.ws)
        link.symlink_to(self.ws)
        got = rx.git_reach(self.turn([("special:root", "read"), (str(link), "write")], cwd=str(link)), self.pol)
        self.assertTrue(any("without its git fence" in g for g in got), got)


if __name__ == "__main__":
    unittest.main()
