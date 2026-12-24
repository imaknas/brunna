"""A to-do that is done leaves STATE.md (docs/design/todo-closing.md): the registrar applies a settlement whoever marked
its letter done, a reopening once, and the closings a project's sessions write in its notes with `brunna todo done`.

    bin/py -m unittest tests.test_todo_closing
"""
import pathlib
import re
import subprocess
import tempfile
import unittest

from tests.test_registrar_flow import Env, agent, key, marker, owner, state

import todo  # on the path once test_registrar_flow is imported
import todo_tokens

TBD = todo_tokens.item("zh-Hant", "tbd", "Alex", "choose a name")
DEAL, OTHER = "Renew the domain", "Pay the invoice"
KD, KO = key("pa", DEAL), key("pa", OTHER)


class Closing(unittest.TestCase):
    def env(self, *lines, **scene) -> Env:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        e = Env(pathlib.Path(tmp.name), {"pa": {"state": state(*lines), **scene}})
        # the copy doubles as the project's workspace, its notes under .agent-memory
        self.copy = e.tmp / "copies" / "pa"
        self.ws = e.tmp / "ws"
        self.ws.mkdir()
        (self.ws / ".agent-memory").mkdir()
        (self.ws / ".agent-memory" / "memory").mkdir()
        (e.hub / "projects" / "pa.yaml").write_text(f"v: 1\nname: pa\npaths:\n  workspace: {self.ws}\nmemory: true\n")
        return e

    def night(self, e) -> str:
        r = e.run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def todo(self, e, *args, code=0) -> str:
        f = self.ws / ".agent-memory" / "STATE.md"   # as the session-start pull leaves it: written only when it changed
        if not f.exists() or f.read_text() != e.state("pa"):
            f.write_text(e.state("pa"))
        r = subprocess.run([str(e.hub / "bin" / "py"), str(e.hub / "bin" / "todo.py"), *args], cwd=self.ws, env=e.env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def sync(self):
        """What the memory sync does: the session's notes into the registrar's copy."""
        (self.copy / "memory").mkdir(exist_ok=True)
        for f in (self.ws / ".agent-memory" / "memory").iterdir():
            (self.copy / "memory" / f.name).write_text(f.read_text())

    # --- the owner side's records ---
    def test_a_settlement_a_session_marked_done_still_strikes_the_line(self):
        e = self.env(owner(DEAL) + marker(KD), agent("write the guide"), posted={KD: DEAL}, settle=[("s1", KD, "done", None)])
        r = e.hubbus("done", "rec:acts:pa:s1", "--note", "handled")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.night(e)
        self.assertNotIn(DEAL, e.remote_state("pa"))
        self.assertIn("write the guide", e.remote_state("pa"))
        self.assertNotIn(KD, self.night(e))   # and it is quiet from then on

    def test_a_settled_line_edited_since_is_not_struck(self):
        e = self.env(owner("Renew both domains") + marker(KD), posted={KD: DEAL}, settle=[("s1", KD, "done", None)])
        e.hubbus("done", "rec:acts:pa:s1", "--note", "handled")
        self.night(e)
        self.assertIn("Renew both domains", e.remote_state("pa"))
        self.assertIn(("amended", KD), e.outputs("pa"))
        before = e.outputs("pa")
        self.night(e)
        self.assertEqual(e.outputs("pa"), before)

    def test_a_reopening_is_applied_once(self):
        e = self.env(agent("write the guide"), posted={KD: DEAL, KO: OTHER}, settle=[("o1", KO, "reopened", OTHER)])
        self.night(e)
        self.assertIn(OTHER, e.state("pa"))
        f = self.copy / "STATE.md"
        f.write_text("".join(l for l in f.read_text().splitlines(True) if OTHER not in l))
        e.git(self.copy, "commit", "-qam", "librarian"), e.git(self.copy, "push", "-q", "origin", "HEAD")
        self.night(e)
        self.assertNotIn(OTHER, e.state("pa"))
        self.assertIn(("claim", KO), e.outputs("pa"))

    def test_a_reopening_a_session_marked_done_is_applied(self):
        e = self.env(agent("write the guide"))
        self.night(e)   # the registrar has run before: what it applied is known
        e.inputs("pa", {"posted": {KO: OTHER}, "settle": [("o1", KO, "reopened", OTHER)]})
        e.hubbus("done", "rec:acts:pa:o1", "--note", "handled")
        self.night(e)
        self.assertIn(OTHER, e.state("pa"))

    # --- the project's own ---
    def test_closing_its_own(self):
        e = self.env(agent("write the guide"), agent("write the guide again"), TBD, owner(DEAL) + marker(KD), posted={KD: DEAL})
        listed = self.todo(e)
        self.assertIn(f"{todo.todo_id('write the guide')}  agent  write the guide\n", listed)
        self.assertIn(KD, listed)
        self.todo(e, "done", todo.todo_id("write the guide"), todo.todo_id("choose a name"), "--note", "in\nabc123")
        self.assertNotIn("the guide\n", self.todo(e))
        note = next((self.ws / ".agent-memory" / "memory").iterdir()).read_text()
        self.assertEqual(len(re.findall(r"(?m)^- \[todo-done .* → in abc123$", note)), 2)
        self.sync()
        self.night(e)
        left = e.remote_state("pa")
        self.assertNotIn(agent("write the guide") + "\n", left)
        self.assertNotIn("choose a name", left)
        self.assertIn("write the guide again", left)
        self.assertIn(DEAL, left)

    def test_a_closing_is_used_once(self):
        e = self.env(agent("write the guide"), agent("sweep"))
        self.todo(e, "done", todo.todo_id("write the guide"), "--note", "done")
        self.sync()
        self.night(e)
        f = self.copy / "STATE.md"
        f.write_text(f.read_text() + agent("write the guide") + "\n")   # wanted again
        e.git(self.copy, "add", "-A"), e.git(self.copy, "commit", "-qm", "again"), e.git(self.copy, "push", "-q", "origin", "HEAD")
        self.night(e)
        self.assertIn("write the guide", e.state("pa"))

    def test_the_owners_are_not_closed_by_a_note(self):
        e = self.env(owner(DEAL) + marker(KD), agent("sweep"), posted={KD: DEAL})
        for i in (KD, todo.todo_id(DEAL)):
            self.assertIn("owner-tasks", self.todo(e, "done", i, "--note", "x", code=1))
        self.todo(e, "done", "0123456789", "--note", "x", code=1)
        self.todo(e, "done", todo.todo_id("sweep"), "--note", " ", code=2)
        self.assertEqual(list((self.ws / ".agent-memory" / "memory").iterdir()), [])
        (self.copy / "memory").mkdir()   # nor by one written by hand
        (self.copy / "memory" / "2026-12-24.md").write_text(todo.closing(DEAL, "x", "t"))
        self.night(e)
        self.assertIn(DEAL, e.state("pa"))

    def test_a_note_without_a_last_newline(self):
        e = self.env(agent("sweep"), agent("mop"))
        import datetime
        f = self.ws / ".agent-memory" / "memory" / f"{datetime.date.today().isoformat()}.md"
        f.write_text("- did it")
        self.todo(e, "done", todo.todo_id("sweep"), "--note", "done")
        self.assertNotIn("sweep", self.todo(e))
        self.assertTrue(f.read_text().startswith("- did it\n- [todo-done "))

    def test_open_again_once_the_registrar_has_been(self):
        e = self.env(agent("sweep"), agent("mop"))
        self.todo(e, "done", todo.todo_id("sweep"), "--note", "done")
        self.sync()
        self.night(e)
        self.assertNotIn("sweep", self.todo(e))
        (self.copy / "STATE.md").write_text(state(agent("mop"), agent("sweep")))
        self.assertIn("sweep", self.todo(e))

    def test_a_line_with_a_key_is_refused_whoever_it_is_for(self):
        e = self.env(agent(DEAL) + marker(KD), posted={KD: DEAL})
        self.assertIn("owner-tasks", self.todo(e, "done", KD, "--note", "x", code=1))

    def test_a_project_that_fails_does_not_replay_the_others(self):
        e = self.env(agent("sweep"), agent("mop"))
        e.project("pz", {"state": state(agent("x"))})
        (e.tmp / "copies" / "pz" / "STATE.md").write_bytes(b"\xff\xfe")
        self.todo(e, "done", todo.todo_id("sweep"), "--note", "done")
        self.sync()
        self.assertNotEqual(e.run().returncode, 0)
        self.assertNotIn("sweep", e.state("pa"))
        f = self.copy / "STATE.md"
        f.write_text(f.read_text() + agent("sweep") + "\n")
        e.git(self.copy, "add", "-A"), e.git(self.copy, "commit", "-qm", "again"), e.git(self.copy, "push", "-q", "origin", "HEAD")
        e.run()
        self.assertIn("sweep", e.state("pa"))

    def test_a_ticked_line_settled_goes(self):
        e = self.env((owner(DEAL) + marker(KD)).replace("[ ]", "[x]"), agent("mop"), posted={KD: DEAL}, settle=[("s1", KD, "done", None)])
        e.hubbus("done", "rec:acts:pa:s1", "--note", "handled")
        self.night(e)
        self.assertNotIn(DEAL, e.state("pa"))

    def test_the_last_one_closed_leaves_the_empty_marker(self):
        e = self.env(agent("sweep"))
        self.todo(e, "done", todo.todo_id("sweep"), "--note", "done")
        self.sync()
        self.night(e)
        self.assertIn(todo_tokens.tokens("zh-Hant")["todo_none"], e.state("pa"))


if __name__ == "__main__":
    unittest.main()
