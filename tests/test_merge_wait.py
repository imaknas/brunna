"""merge-branch waiting for another merge of the same project: a session that goes on working in its worktree meanwhile
gets told so, not "conflicts with main"; and a rebase git refuses before any commit is applied says git's own reason.

    bin/py -m unittest tests.test_merge_wait
"""
import fcntl
import queue
import pathlib
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_merge_memory import BIN, PY, Project  # noqa: E402


class Waiting(Project):
    def setUp(self):
        super().setUp()
        self.env["AGENT_HUB_LANG_UI"] = "en"
        self.wt = self.worktree("feature")
        self.commit(self.wt, "b", "feat: b")

    def merge_while_held(self, meanwhile):
        """start a merge while the project's merge lock is held, do `meanwhile`, then let it go"""
        common = pathlib.Path(self.git(self.wt, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        with open(common / "merge-branch.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            p = subprocess.Popen([PY, str(BIN / "merge-branch")], cwd=self.wt, env=self.env, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True)
            self.addCleanup(lambda: p.poll() is None and p.kill())
            lines = queue.Queue()
            reader = threading.Thread(target=lambda: [lines.put(line) for line in p.stdout], daemon=True)
            reader.start()
            out = ""
            deadline = time.monotonic() + 60
            while "waiting for it" not in out and time.monotonic() < deadline:   # it has passed its own checks
                try:
                    out += lines.get(timeout=1)
                except queue.Empty:
                    pass
            if "waiting for it" not in out:
                p.kill()
                self.fail(f"merge-branch never said it was waiting: {out}")
            meanwhile()
        p.wait(timeout=180)
        reader.join(timeout=10)
        while not lines.empty():
            out += lines.get()
        return p.returncode, out

    def test_a_change_made_while_waiting_is_named(self):
        head = self.git(self.ws, "rev-parse", "main")
        rc, out = self.merge_while_held(lambda: (self.wt / "b").write_text("edited meanwhile\n"))
        self.assertEqual(rc, 1, out)
        self.assertIn("changed while the merge waited", out)
        self.assertIn("b", out)
        self.assertNotIn("conflicts with", out)
        self.assertEqual(self.git(self.ws, "rev-parse", "main"), head)
        self.assertEqual((self.wt / "b").read_text(), "edited meanwhile\n", "the session's change is left as it was")

    def test_a_commit_made_while_waiting_stops_it(self):
        rc, out = self.merge_while_held(lambda: self.commit(self.wt, "c", "feat: c"))
        self.assertEqual(rc, 1, out)
        self.assertIn("the branch moved while the merge waited", out)

    def test_nothing_changed_merges(self):
        rc, out = self.merge_while_held(lambda: None)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.git(self.ws, "rev-parse", "main"), self.git(self.wt, "rev-parse", "HEAD"))


if __name__ == "__main__":
    unittest.main()
