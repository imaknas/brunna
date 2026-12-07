"""runtime_codex.git_reach: what in a turn's effective access could write a switched-on project's git (docs/design/
git-broker.md, slice 6, 6b)."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bin"))
import policy  # noqa: E402
import runtime_codex as rx  # noqa: E402


def entry(key, access):
    if key.startswith("special:"):
        return {"path": {"type": "special", "value": {"kind": key[len("special:"):]}}, "access": access}
    if any(c in key for c in "*?["):
        return {"path": {"type": "glob_pattern", "pattern": key}, "access": access}
    return {"path": {"type": "path", "path": key}, "access": access}


_LANG = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})   # the assertions read English


def setUpModule():
    _LANG.start()


def tearDownModule():
    _LANG.stop()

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

    def test_an_exact_write_on_the_git_dir_faults_under_the_fence(self):
        es = [(k, a) for k, a in self.platforms() if k != self.ws + "/.git"] + [(self.ws + "/.git", "write")]
        got = rx.git_reach(self.turn(es), self.pol)
        self.assertTrue(any("grants write inside" in g for g in got), got)

    def test_a_pattern_that_grants_faults(self):
        for pat in (self.top.as_posix() + "/**", self.ws + "/.git/**", self.ws + "/*"):
            got = rx.git_reach(self.turn(self.platforms() + [(pat, "write")]), self.pol)
            self.assertTrue(any("pattern" in g for g in got), (pat, got))


class Measured(unittest.TestCase):
    """Plain Codex turns outside every project, as 0.172.0 recorded them (12-08, M35: a scratch home, a stand-in
    endpoint; the --sandbox flags, the untrusted default, a trusted folder and :workspace): none reaches a project."""
    WRITE = [("special:root", "read"), ("@W@", "write"), ("special:slash_tmp", "write"), ("special:tmpdir", "write"),
             ("@W@/.git", "read"), ("@W@/.agents", "read"), ("@W@/.codex", "read"), ("@W@/.aws", "read")]

    def test_plain_turns_reach_no_project(self):
        top = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, top, True)
        work, ws = str(top / "work"), str(top / "proj")
        fence = {"names": list(policy.GIT_FENCE_NAMES), "files": list(policy.GIT_FENCE_FILES),
                 "platform_dir": ws + "/.brunna", "uv_root": None, "markers": []}
        pol = {"workspace": ws, "write": [], "git_fence": fence}
        for kind, es in (("workspace-write", self.WRITE), ("read-only", [("special:root", "read")])):
            tc = {"cwd": work, "sandbox_policy": {"type": kind}, "permission_profile": {"file_system": {"entries": [
                entry(k.replace("@W@", work), a) for k, a in es]}}}
            self.assertEqual(rx.git_reach(tc, pol), [], kind)


class Rendered(unittest.TestCase):
    """The platform's own rendered entries (session_entries) pass: an allow_write place inside the workspace, and a
    session in a linked worktree of it, are under the fence of the folder that holds them."""

    def setUp(self):
        self.top = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.top, True)
        self.ws = str(self.top / "workspace" / "p")
        self.rt = str(self.top / "runtime" / "p")
        os.makedirs(self.ws + "/.git/worktrees/x")
        os.makedirs(self.rt)
        self.fence = {"names": list(policy.GIT_FENCE_NAMES), "files": list(policy.GIT_FENCE_FILES),
                      "platform_dir": self.ws + "/.brunna", "uv_root": None, "markers": []}
        self.pol = {"workspace": self.ws, "write": [self.rt, self.ws + "/data"], "git_fence": self.fence}
        for p in (mock.patch.object(rx, "_covered", return_value=True),
                  mock.patch.object(rx, "case_sensitive", return_value=False),
                  mock.patch.object(rx.sys, "platform", "darwin")):
            p.start()
            self.addCleanup(p.stop)

    def turn(self, folder):
        es = {"special:root": "read", folder: "write", **rx.session_entries(self.pol, folder)}
        return {"cwd": folder, "sandbox_policy": {"type": "workspace-write"},
                "permission_profile": {"file_system": {"entries": [entry(k, a) for k, a in es.items()]}}}

    def test_a_session_in_the_workspace_with_a_write_place_inside_it(self):
        self.assertEqual(rx.git_reach(self.turn(self.ws), self.pol), [])

    def test_a_session_in_a_linked_worktree(self):
        wt = self.ws + "/.claude/worktrees/x"
        os.makedirs(wt)
        pathlib.Path(wt, ".git").write_text(f"gitdir: {self.ws}/.git/worktrees/x\n")
        pathlib.Path(self.ws, ".git/worktrees/x/commondir").write_text("../..\n")
        self.assertEqual(rx.git_reach(self.turn(wt), self.pol, gits=[self.ws + "/.git/worktrees/x"]), [])


if __name__ == "__main__":
    unittest.main()
