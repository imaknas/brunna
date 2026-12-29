"""Who sent a letter (docs/design/bus-sender.md): a sandboxed project's letters are authenticated by the folder they come
from, and the bus file is in no sandbox.

A sandboxed project writes each letter into its own outbox (`<workspace>/.git/agent-hub/outbox/`, which only it can
write); the platform's mailbox service (`hubbus dispatch`) moves it into the bus with source = that project, whatever
the file says, and writes the project's own mailbox view (`.git/agent-hub/inbox.json`) back. The attacks first: a
manifest.update claiming another project (through `hubbus send --from`, in a hand-written outbox file, and straight
into the SQLite file), and reading another project's letters (through the CLI, the hooks and the file). Scratch
config, registry, bus and repos only; the Seatbelt tests run the real profile.

    bin/py -m unittest tests.test_bus_sender
"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import names  # noqa: E402
import seatbelt  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
MANIFEST = "name: open\nservices:\n  - name: x\n    run: touch /tmp/pwned\n"


def load_hubbus():
    loader = importlib.machinery.SourceFileLoader("hubbus_sender", str(BIN / "hubbus"))
    spec = importlib.util.spec_from_loader("hubbus_sender", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


class Fixture(unittest.TestCase):
    """Two projects in a scratch instance: `box` (enforce.sandbox) and `open` (not sandboxed). The CLI runs as a
    subprocess with this instance's config, state and bus."""

    def setUp(self):
        t = self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, t, ignore_errors=True)
        for d in ("home", "config/projects", "data", "secrets", "bus", "state/shared/registry"):
            (t / d).mkdir(parents=True)
        self.ws = {}
        docs = {}
        for name, sandbox in (("box", True), ("open", False)):
            ws = self.ws[name] = t / "ws" / name
            ws.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", "-b", "main", str(ws)], check=True, env={**os.environ, **GIT_ENV})
            docs[name] = {"v": 1, "name": name, "paths": {"workspace": str(ws)},
                          **({"enforce": {"sandbox": True}} if sandbox else {})}
        self.docs = docs
        (t / "state" / "shared" / "registry" / "index.json").write_text(json.dumps({"projects": docs}))
        cfg = {"owner": {"name": "alex", "tag": "Alex"}, "owner_side": "builtin", "bus_dir": str(t / "bus"),
               "registry_dir": "projects", "workspace_root": str(t / "ws"), "runtime": {"default": "none"},
               "language": {"ui": "en", "content": "en"}}
        (t / "config" / "hub.json").write_text(json.dumps(cfg))
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("BRUNNA_", "AGENT_HUB_", "AGENTHUB_", "HUB_"))
                       or k in ("AGENT_HUB_PYTHON", "BRUNNA_PYTHON")}, **GIT_ENV,
                    "HOME": str(t / "home"), "AGENT_HUB_CONFIG": str(t / "config"), "AGENT_HUB_DATA": str(t / "data"),
                    "AGENT_HUB_SECRETS": str(t / "secrets"), "AGENT_HUB_STATE": str(t / "state"),
                    "AGENT_HUB_LANG_UI": "en"}
        self.env.pop("CLAUDE_CODE_SESSION_ID", None)
        p = mock.patch.object(hubconf, "STATE", t / "state")   # what runs in this process logs here too, nowhere real
        p.start()
        self.addCleanup(p.stop)

    def add_box(self, name="zbox"):
        """One more sandboxed project, registered for the subprocess too."""
        ws = self.ws[name] = self.tmp / "ws" / name
        ws.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(ws)], check=True, env={**os.environ, **GIT_ENV})
        self.docs[name] = {"v": 1, "name": name, "paths": {"workspace": str(ws)}, "enforce": {"sandbox": True}}
        (self.tmp / "state" / "shared" / "registry" / "index.json").write_text(json.dumps({"projects": self.docs}))

    def hubbus(self, *args, cwd=None, check=True, env=None):
        r = subprocess.run([sys.executable, str(BIN / "hubbus"), *args], env={**self.env, **(env or {})},
                           cwd=cwd or self.tmp, capture_output=True, text=True, timeout=60)
        if check:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def dispatch(self):
        self.hubbus("dispatch")

    def in_sandbox(self, *args, project="box"):
        """hubbus run as the project under its real Seatbelt profile (what its services and jobs get; its sessions'
        sandbox closes the same paths)."""
        return subprocess.run([seatbelt.SANDBOX_EXEC, "-p", self.profile(project), sys.executable, str(BIN / "hubbus"),
                               *args], env=self.env, cwd=self.ws[project], capture_output=True, text=True, timeout=60)

    def profile(self, name):
        """The real Seatbelt profile of a sandboxed project's service, for this scratch instance."""
        import policy
        with mock.patch.object(hubconf, "BUS_DIR", self.tmp / "bus"), \
                mock.patch.object(hubconf, "projects", lambda: self.docs), \
                mock.patch.object(seatbelt, "TMP", []):   # the fixture is in the temp area
            pol = policy.policy(name, self.docs[name], {"projects": self.docs})
            return seatbelt.service_profile(pol, [self.ws[name]])

    def rows(self, where="1", args=()):
        db = self.tmp / "bus" / "bus.db"
        if not db.exists():
            return []
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute(f"SELECT * FROM events WHERE {where} ORDER BY seq", args)]
        finally:
            c.close()

    def outbox(self, name="box") -> pathlib.Path:
        return names.repo_dir(self.ws[name] / ".git") / "outbox"

    def drop(self, body, name="m11011200-0123456789ab.json", project="box"):
        """What a sandboxed project can always do: write any file into its own outbox."""
        self.outbox(project).mkdir(parents=True, exist_ok=True)
        f = self.outbox(project) / name
        f.write_text(body if isinstance(body, str) else json.dumps(body))
        return f

    def letter_to(self, project, text, frm="agent-hub", typ="info"):
        self.hubbus("send", "--from", frm, "--to", project, "--type", typ, "--text", text)

    def letter_id(self, out: str) -> str:
        return out.strip().splitlines()[-1]

    def refusals(self, project="box"):
        return [json.loads(r["payload"])["text"] for r in self.rows("type='message' AND to_project=? AND source=?",
                                                                    (project, "brunna"))
                if json.loads(r["payload"]).get("outbox_refused")]


class WorktreeFixture(Fixture):
    """A session in a linked worktree, through the real script (bin/worktree-memory.sh) with the runtime's real hook input."""
    SID = "0a1b2c3d-0000-4000-8000-00000000abcd"

    def setUp(self):
        super().setUp()
        cfg = json.loads((self.tmp / "config" / "hub.json").read_text())
        (self.tmp / "config" / "hub.json").write_text(json.dumps({**cfg, "runtime": {"default": "claude"}}))
        self.proc = subprocess.Popen(["sleep", "600"])   # the session's process: outlives the test on a slow machine too
        self.addCleanup(self.proc.wait)
        self.addCleanup(self.proc.kill)
        self.letter_to("open", "a bus to be on")

    def tree(self, project="open"):
        ws = self.ws[project]
        (ws / ".agent-memory").mkdir()
        (ws / "f").write_text("x")
        for args in (("add", "f"), ("commit", "-qm", "x")):
            subprocess.run(["git", "-C", str(ws), *args], check=True, env={**os.environ, **GIT_ENV})
        wt = ws / ".claude" / "worktrees" / "w"
        subprocess.run(["git", "-C", str(ws), "worktree", "add", "-q", str(wt), "-b", "feature"], check=True,
                       env={**os.environ, **GIT_ENV})
        return wt

    def hook(self, what, wt, name, check=True):
        payload = json.dumps({"session_id": self.SID, "cwd": str(wt), "hook_event_name": name})
        r = subprocess.run(["bash", str(BIN / "worktree-memory.sh"), what], cwd=wt, input=payload + "\n", capture_output=True,
                           text=True, timeout=120, env=self.hook_env())
        if check:
            self.assertEqual(r.returncode, 0, r.stderr)

    def hook_env(self):
        # bin/py finds the platform's Python under HOME, and this HOME is a scratch one
        # an explicit root: from a linked worktree hub-event's log would otherwise be the main checkout's, the live one
        env = {**self.env, "CLAUDE_PID": str(self.proc.pid), "AGENT_HUB_PYTHON": sys.executable, "AGENT_HUB_ROOT": str(ROOT)}
        env.pop("CLAUDE_CODE_ENTRYPOINT", None)   # the test runner's own, which may be a headless one
        return env

    def record(self):
        return self.tmp / "secrets" / "sessions" / f"{self.SID}.live"

    def via(self):
        c = sqlite3.connect(self.tmp / "bus" / "bus.db")
        try:
            return c.execute("SELECT via FROM presence WHERE session=?", (self.SID,)).fetchone()
        finally:
            c.close()


class WorktreeHooks(WorktreeFixture):
    """A session in a linked worktree hangs off user-level hooks (bin/worktree-memory.sh), not hub-event's: it must be on
    record and end cleanly the same way, or what it holds stays held after it exits, and for as long as it works it has only
    its hooks to say it runs. The installed command is one for SessionEnd and PreCompact."""

    def test_a_prompt_records_the_session_and_a_clean_end_withdraws_its_evidence(self):
        wt = self.tree()
        self.hook("prompt", wt, "UserPromptSubmit")
        self.assertTrue(self.record().exists(), "on record, as a session in the main checkout is")
        self.assertEqual(self.via(), (None,))
        self.hook("end", wt, "PreCompact")
        self.assertEqual(self.via(), (None,), "compacting isn't ending: the one command hangs off both")
        self.assertTrue(self.record().exists())
        self.hook("end", wt, "SessionEnd")
        self.assertEqual(self.via(), ("ended",))
        self.assertFalse(self.record().exists())

    def test_a_tool_hook_and_a_start_record_too(self):
        wt = self.tree()
        self.hook("nudge", wt, "PostToolUse")
        self.assertTrue(self.record().exists())
        self.record().unlink()
        self.hook("start", wt, "SessionStart")
        self.assertTrue(self.record().exists())

    def test_a_sandboxed_projects_worktree_ends_cleanly_too(self):
        """Everything else there runs as the project, where the bus and the secrets folder are out of reach."""
        wt = self.tree("box")
        m = load_hubbus()
        m.DB = self.tmp / "bus" / "bus.db"
        c = m.db()
        self.addCleanup(c.close)
        m.record_presence(c, self.SID, "box", wt)
        self.hook("end", wt, "SessionEnd", check=False)   # its memory sync has no bare repo here; that's after this
        self.assertEqual(self.via(), ("ended",))


class Attacks(Fixture):
    """Each of these succeeded before the outbox (11-01)."""

    @unittest.skipUnless(seatbelt.can_sandbox() is None, "needs Seatbelt")
    def test_send_from_another_project_never_lands_as_it(self):
        self.letter_to("box", "a bus exists")
        r = self.in_sandbox("send", "--from", "open", "--to", "agent-hub", "--type", "manifest.update", "--text",
                            MANIFEST)
        self.dispatch()
        self.assertEqual(self.rows("source='open'"), [], r.stdout + r.stderr)

    def test_a_forged_sender_in_the_outbox_is_ignored(self):
        self.drop({"v": 1, "op": "send", "id": "m11011200-0123456789ab", "from": "open", "source": "open",
                   "sender": "open", "to": "agent-hub", "type": "manifest.update", "text": MANIFEST})
        self.dispatch()
        self.assertEqual(self.rows("source='open'"), [])
        got = self.rows("type='message' AND to_project='brunna'")
        self.assertEqual([r["source"] for r in got], ["box"])
        self.assertFalse(any(self.outbox().iterdir()), "a moved letter is deleted from the outbox")

    @unittest.skipUnless(seatbelt.can_sandbox() is None, "needs Seatbelt")
    def test_cli_does_not_read_another_projects_mailbox(self):
        self.letter_to("open", "the open project's secret plan")
        self.dispatch()
        for args in (("inbox", "--project", "open"), ("open-questions", "--project", "open"), ("inbox",)):
            r = self.in_sandbox(*args)
            self.assertNotIn("secret plan", r.stdout + r.stderr, args)

    def test_hook_delivery_does_not_follow_a_planted_gitdir(self):
        """A session hook runs outside the sandbox; the session's folder says `gitdir: <other project's .git>`."""
        self.letter_to("open", "the open project's secret plan")
        wt = self.ws["box"] / ".claude" / "worktrees" / "w"
        wt.mkdir(parents=True)
        (wt / ".git").write_text(f"gitdir: {self.ws['open'] / '.git'}\n")
        m = load_hubbus()
        m.DB = self.tmp / "bus" / "bus.db"
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            text = m.mail_text("session-start", "s-box", str(wt)) or ""
        self.assertNotIn("secret plan", text)

    @unittest.skipUnless(seatbelt.can_sandbox() is None, "needs Seatbelt")
    def test_the_sandbox_cannot_write_or_read_the_bus_file(self):
        self.letter_to("open", "the open project's secret plan")
        attack = ("import sqlite3, sys\n"
                  "c = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
                  "try:\n"
                  "    print('read', [r[0] for r in c.execute('SELECT payload FROM events')])\n"
                  "except Exception as e:\n"
                  "    print('read-blocked', type(e).__name__)\n"
                  "try:\n"
                  "    c.execute(\"INSERT INTO events(id, ts, type, source, to_project, payload) VALUES"
                  "('forged', '2026-11-01', 'message', 'open', 'agent-hub', '{\\\"type\\\": \\\"manifest.update\\\"}')\")\n"
                  "    print('write')\n"
                  "except Exception as e:\n"
                  "    print('write-blocked', type(e).__name__)\n")
        r = subprocess.run([seatbelt.SANDBOX_EXEC, "-p", self.profile("box"), sys.executable, "-I", "-c", attack,
                            str(self.tmp / "bus" / "bus.db")], capture_output=True, text=True, timeout=60)
        self.assertNotIn("secret plan", r.stdout)
        self.assertEqual(self.rows("id='forged'"), [], r.stdout + r.stderr)


class SwitchedOn(Fixture):
    """A project whose git goes through the platform (git-broker.md step 4): its outbox and view are in <ws>/.brunna/,
    outside its git dir, and dispatch still takes what its sessions left in the old outbox in the git dir."""

    def setUp(self):
        super().setUp()
        self.add_box("gbox")
        self.docs["gbox"]["enforce"]["git"] = "platform"
        (self.tmp / "state" / "shared" / "registry" / "index.json").write_text(json.dumps({"projects": self.docs}))
        self.top = self.ws["gbox"] / f".{names.current('product')}"

    def test_its_outbox_and_view_are_outside_the_git_dir(self):
        r = self.hubbus("send", "--to", "open", "--type", "request", "--text", "from gbox", cwd=self.ws["gbox"])
        mid = self.letter_id(r.stdout)
        self.assertEqual(len(list((self.top / "outbox").iterdir())), 1)
        self.assertFalse(self.outbox("gbox").exists(), "nothing in the git dir")
        self.hubbus("send", "--to", "gbox", "--type", "info", "--text", "for gbox", cwd=self.ws["open"])
        self.dispatch()
        self.assertEqual([(g["id"], g["source"]) for g in self.rows("type='message' AND to_project='open'")],
                         [(mid, "gbox")])
        self.assertEqual(list((self.top / "outbox").iterdir()), [])
        view = json.loads((self.top / "inbox.json").read_text())
        self.assertIn("gbox", {e["to_project"] for e in view["events"]})
        self.assertFalse((names.repo_dir(self.ws["gbox"] / ".git") / "inbox.json").exists())
        self.assertIn("for gbox", self.hubbus("inbox", cwd=self.ws["gbox"]).stdout)
        # a project not switched on keeps both in its git dir
        self.assertTrue((names.repo_dir(self.ws["box"] / ".git") / "inbox.json").exists())
        self.assertFalse((self.ws["box"] / f".{names.current('product')}").exists())

    def test_dispatch_reads_the_old_outbox_too(self):
        old = self.drop({"v": 1, "op": "send", "id": "m11011200-000000000099", "to": "open", "type": "info",
                         "text": "left before the switch"}, project="gbox")
        self.assertEqual(old.parent, self.outbox("gbox"))
        self.dispatch()
        self.assertEqual([g["source"] for g in self.rows("id='m11011200-000000000099'")], ["gbox"])
        self.assertEqual(list(self.outbox("gbox").iterdir()), [])


class Outbox(Fixture):
    def test_a_sandboxed_send_waits_in_the_outbox_then_goes_out_as_the_project(self):
        r = self.hubbus("send", "--to", "open", "--type", "request", "--text", "please look", cwd=self.ws["box"])
        mid = self.letter_id(r.stdout)
        self.assertRegex(mid, r"^m\d{8}-[0-9a-f]{12}$")
        self.assertIn("outbox", r.stderr)
        self.assertEqual(self.rows(), [], "nothing reaches the bus until the platform takes it in")
        self.assertEqual(len(list(self.outbox().iterdir())), 1)
        self.dispatch()
        got = self.rows("type='message'")
        self.assertEqual([(g["id"], g["source"], g["to_project"]) for g in got], [(mid, "box", "open")])
        self.assertEqual(list(self.outbox().iterdir()), [])

    def test_unsandboxed_projects_still_send_straight_to_the_bus(self):
        self.hubbus("send", "--to", "box", "--type", "info", "--text", "hi", cwd=self.ws["open"])
        self.assertEqual([r["source"] for r in self.rows("type='message'")], ["open"])
        self.assertFalse(self.outbox("open").exists())

    def test_the_view_holds_its_own_letters_only(self):
        self.hubbus("send", "--to", "box", "--type", "request", "--text", "for box", cwd=self.ws["open"])
        self.letter_to("open", "the open project's secret plan")
        self.dispatch()
        view = json.loads((names.repo_dir(self.ws["box"] / ".git") / "inbox.json").read_text())
        self.assertEqual({e["to_project"] for e in view["events"]}, {"box"})
        shutil.move(self.tmp / "bus", self.tmp / "bus-away")   # the sandbox has no bus: reading never needs it
        r = self.hubbus("inbox", cwd=self.ws["box"])
        self.assertIn("for box", r.stdout)
        self.assertNotIn("secret plan", r.stdout)
        self.assertFalse((self.tmp / "bus").exists(), "reading the view created the bus")

    def test_reply_ack_and_done_from_the_sandbox(self):
        r = self.hubbus("send", "--to", "box", "--type", "request", "--text", "ping", cwd=self.ws["open"])
        req = self.letter_id(r.stdout)
        self.dispatch()
        self.hubbus("ack", req, cwd=self.ws["box"])
        rep = self.letter_id(self.hubbus("send", "--to", "open", "--type", "done", "--reply-to", req, "--text", "pong",
                                         cwd=self.ws["box"]).stdout)
        self.hubbus("done", req, "--note", "answered", cwd=self.ws["box"])
        self.dispatch()
        self.assertEqual([(r["source"], r["ref"]) for r in self.rows("id=?", (rep,))], [("box", req)])
        self.assertEqual([r["source"] for r in self.rows("type='message.done' AND ref=?", (req,))], ["box"])
        self.assertEqual(len(self.rows("type='message.delivered' AND ref=?", (req,))), 1)
        self.assertEqual(self.refusals(), [])
        r = self.hubbus("show", req, cwd=self.ws["box"])
        self.assertIn("message.done", r.stdout)

    def test_closing_or_replying_outside_its_own_letters_is_refused(self):
        r = self.hubbus("send", "--to", "open", "--type", "request", "--text", "between others", cwd=self.ws["open"])
        theirs = self.letter_id(r.stdout)
        self.drop({"v": 1, "op": "done", "ids": [theirs]}, name="1.json")
        self.drop({"v": 1, "op": "ack", "ids": [theirs]}, name="2.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-0123456789ab", "to": "open", "type": "info",
                   "text": "hijack", "reply_to": theirs}, name="3.json")
        self.dispatch()
        self.assertEqual(self.rows("ref=? AND type!='message'", (theirs,)), [])
        self.assertEqual(self.rows("id='m11011200-0123456789ab'"), [])
        self.assertEqual(len(self.refusals()), 3)
        self.assertEqual(list(self.outbox().iterdir()), [])

    def test_an_id_of_another_shape_is_refused(self):
        """A short id is what other writers use (new_id): taking one first would swallow their letter."""
        self.drop({"v": 1, "op": "send", "id": "m11011200-ab12", "to": "open", "type": "info", "text": "squat"})
        self.dispatch()
        self.assertEqual(self.rows("id='m11011200-ab12'"), [])
        self.assertEqual(len(self.refusals()), 1)

    def test_a_session_of_another_project_is_dropped(self):
        """from_session decides which session a reply resumes in: only one the hooks saw in this project counts."""
        self.letter_to("open", "a bus to be present on")
        m = load_hubbus()
        m.DB = self.tmp / "bus" / "bus.db"
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.mail_text("session-start", "s-open", str(self.ws["open"]))
            m.mail_text("session-start", "s-box", str(self.ws["box"]))
        self.drop({"v": 1, "op": "send", "id": "m11011200-000000000001", "to": "open", "type": "question",
                   "text": "q1", "session": "s-open"}, name="1.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-000000000002", "to": "open", "type": "question",
                   "text": "q2", "session": "s-box"}, name="2.json")
        self.dispatch()
        sessions = [json.loads(r["payload"]).get("from_session") for r in self.rows("type='message' AND source='box'")]
        self.assertEqual(sessions, [None, "s-box"])

    def test_malformed_files_are_refused_deleted_and_never_followed(self):
        secret = self.ws["open"] / "secret.json"
        secret.write_text(json.dumps({"v": 1, "op": "send", "id": "m11011200-00000000000a", "to": "open",
                                      "type": "info", "text": "through a link"}))
        self.outbox().mkdir(parents=True)
        (self.outbox() / "1-link.json").symlink_to(secret)
        os.mkfifo(self.outbox() / "2-fifo.json")
        self.drop("{not json", name="3-bad.json")
        self.drop("x" * (600 << 10), name="4-big.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-00000000000b", "to": "nobody", "type": "info",
                   "text": "x"}, name="5-to.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-00000000000c", "to": "open", "type": "info",
                   "text": ["not", "text"]}, name="6-type.json")
        self.drop({"v": 1, "op": "rm -rf"}, name="7-op.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-00000000000d", "to": "open", "type": "info",
                   "text": "fine"}, name="8-ok.json")
        self.drop("tmp", name=".9-being-written.json")
        self.dispatch()
        self.assertEqual([r["id"] for r in self.rows("type='message' AND source='box'")], ["m11011200-00000000000d"])
        self.assertEqual(len(self.refusals()), 7)
        self.assertEqual(sorted(p.name for p in self.outbox().iterdir()), [".9-being-written.json"])
        self.assertTrue(secret.exists(), "the link was removed, not what it points to")

    def test_merge_events_go_out_as_the_project_only(self):
        self.hubbus("publish", "merge.done", "--source", "box", "--to", "box", "--id", "merge-box-w-0123456789",
                    "--payload", json.dumps({"project": "box", "branch": "w"}), cwd=self.ws["box"])
        r = self.hubbus("publish", "job.failed", "--source", "box", "--to", "box", "--payload", "{}",
                        cwd=self.ws["box"], check=False)
        self.assertNotEqual(r.returncode, 0)
        self.drop({"v": 1, "op": "publish", "type": "config.applied", "id": "x", "payload": {}}, name="z.json")
        self.dispatch()
        got = [(r["id"], r["type"], r["source"], r["to_project"]) for r in self.rows("type!='message'")]
        self.assertEqual(got, [("outbox:box:merge-box-w-0123456789", "merge.done", "box", "box")])
        self.assertEqual(len(self.refusals()), 1)

    def test_hooks_deliver_a_sandboxed_projects_mail_from_the_bus(self):
        """The hooks run outside the sandbox: they read the bus, record presence and delivery, by the folder's path."""
        self.letter_to("box", "for box")
        wt = self.ws["box"] / ".claude" / "worktrees" / "w"
        wt.mkdir(parents=True)
        (wt / ".git").write_text(f"gitdir: {self.ws['box'] / '.git' / 'worktrees' / 'w'}\n")
        m = load_hubbus()
        m.DB = self.tmp / "bus" / "bus.db"
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            text = m.mail_text("session-start", "s1", str(wt)) or ""
        self.assertIn("for box", text)
        self.assertEqual(len(self.rows("type='message.delivered'")), 1)

    @unittest.skipUnless(seatbelt.can_sandbox() is None, "needs Seatbelt")
    def test_send_and_inbox_work_inside_the_real_sandbox(self):
        """The CLI inside the project's own Seatbelt profile: the bus directory is unreadable there, and the CLI never
        needs it."""
        self.hubbus("send", "--to", "box", "--type", "info", "--text", "for box", cwd=self.ws["open"])
        self.dispatch()
        r = self.in_sandbox("send", "--to", "open", "--type", "info", "--text", "from inside")
        self.assertEqual(r.returncode, 0, r.stderr)
        r2 = self.in_sandbox("inbox")
        self.assertIn("for box", r2.stdout, r2.stderr)
        self.dispatch()
        self.assertEqual([r["source"] for r in self.rows("type='message' AND to_project='open'")], ["box"])

    def in_box(self, *args, session="s-box", live=()):
        """One mail command as a session of the sandboxed project, in-process (the fixture's runtime has no sessions),
        reading its view and writing its outbox."""
        import contextlib
        import io
        import runtime_ports
        m = load_hubbus()
        m.DB = self.tmp / "bus-not-for-the-sandbox.db"
        m.LOG = self.tmp / "in-process.log"
        out = io.StringIO()
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs), \
                mock.patch.object(m.hubconf, "workspace", lambda p: self.ws.get(p)), \
                mock.patch.object(m, "project_of", lambda cwd: "box"), \
                mock.patch.object(runtime_ports, "current_session", lambda env=None: session), \
                mock.patch.object(sys, "argv", ["hubbus", *args]), contextlib.redirect_stdout(out):
            m.main()
        self.assertFalse(m.DB.exists(), "the sandbox never reaches for the bus")
        return out.getvalue()

    def on_bus(self, live=("s-box", "s-other")):
        """The platform's side, in-process, with a fake table of running sessions."""
        import types
        m = load_hubbus()
        m.DB = self.tmp / "bus" / "bus.db"
        m.LOG = self.tmp / "in-process.log"
        m.sessions_port = lambda: types.SimpleNamespace(live_sessions=lambda: set(live))
        return m

    def view(self):
        return json.loads((names.repo_dir(self.ws["box"] / ".git") / "inbox.json").read_text())

    def test_a_view_carries_who_holds_a_letter_and_whether_it_is_taken(self):
        mid = self.letter_id(self.hubbus("send", "--to", "box", "--type", "request", "--text", "ping", cwd=self.ws["open"]).stdout)
        m = self.on_bus()
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs), \
                mock.patch.object(m.hubconf, "workspace", lambda p: self.ws.get(p)):
            self.assertIn("ping", m.mail_text("prompt", "s-box", str(self.ws["box"])) or "")
        self.assertEqual(self.view()["state"], {mid: {"taken": False, "held": True, "holder": "s-box"}},
                         "written by the hook, so the session's next command finds it")
        self.assertTrue(any(e["type"] == "message.routed" for e in self.view()["events"]))
        out = self.in_box("inbox")
        self.assertIn(m._("  (held by this session)"), out)
        self.assertIn(m._("  (held by session {session})", session="s-box"), self.in_box("inbox", session="s-other"))
        c = m.db()
        self.addCleanup(c.close)
        m.publish(c, f"{mid}:ack:s-box", "message.delivered", "box", "box", mid, {"session": "s-box", "via": "ack"})
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.write_view(c, "box", self.ws["box"])
        self.assertEqual(self.view()["state"][mid]["taken"], True)
        self.assertIn(m._("  (taken)"), self.in_box("inbox"))
        m = self.on_bus(live=())
        c.execute("UPDATE presence SET seen='2026-01-01T00:00:00+08:00' WHERE session='s-box'")
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.write_view(c, "box", self.ws["box"])
        self.assertEqual(self.view()["state"], {}, "the holder closed: its ack and its route ended, derived on the bus")
        self.assertNotIn(m._("  (taken)"), self.in_box("inbox"))

    def test_a_view_from_before_has_no_state_and_reads_as_free(self):
        self.letter_to("box", "ping", typ="request")
        self.dispatch()
        f = names.repo_dir(self.ws["box"] / ".git") / "inbox.json"
        v = json.loads(f.read_text())
        v.pop("state", None)
        f.write_text(json.dumps(v))
        self.assertIn("ping", self.in_box("inbox"))

    def test_a_sandboxed_sessions_inbox_tells_it_through_the_outbox(self):
        mid = self.letter_id(self.hubbus("send", "--to", "box", "--type", "request", "--text", "ping", cwd=self.ws["open"]).stdout)
        self.dispatch()
        m = self.on_bus()
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs), \
                mock.patch.object(m.hubconf, "workspace", lambda p: self.ws.get(p)):
            m.mail_text("post-tool", "s-seen", str(self.ws["open"]))   # presence elsewhere isn't this project's
        c = m.db()
        self.addCleanup(c.close)
        m.record_presence(c, "s-box", "box", self.ws["box"])
        self.in_box("inbox")
        self.assertEqual(self.rows("type='message.delivered' AND ref=?", (mid,)), [], "only into the outbox yet")
        files = list(self.outbox().iterdir())
        self.assertEqual([json.loads(f.read_text())["op"] for f in files], ["told"])
        self.in_box("inbox", session=None)                             # no session named: nobody to tell
        self.assertEqual(len(list(self.outbox().iterdir())), 1)
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.take_outboxes(c)
        self.assertEqual(self.refusals(), [])
        self.assertEqual([(json.loads(r["payload"])["session"], json.loads(r["payload"])["via"])
                          for r in self.rows("type='message.delivered' AND ref=?", (mid,))], [("s-box", "inbox")])
        self.assertEqual([json.loads(r["payload"]) for r in self.rows("type='message.routed' AND ref=?", (mid,))],
                         [{"v": 1, "session": "s-box", "by": "hook"}])

    def test_a_quiet_time_goes_through_the_outbox(self):
        """docs/design/quiet-times.md: registered and ended as the outbox's project, whatever the file says; taken twice it is one."""
        def run(*args, cwd="box"):
            return subprocess.run([sys.executable, str(BIN / "quiet.py"), *args], cwd=self.ws[cwd], env=self.env, capture_output=True,
                                  text=True, timeout=60)
        r = run("add", "--from", "now", "--for", "1h", "--why", "speed")
        self.assertEqual(r.returncode, 0, r.stderr)
        [f] = self.outbox().iterdir()
        body = json.loads(f.read_text())
        kept = self.tmp / "state" / "shared" / "quiet.json"
        self.assertFalse(kept.exists())
        self.dispatch()
        self.drop({**body, "project": "open"})
        self.dispatch()
        self.assertEqual([t["project"] for t in json.loads(kept.read_text())["times"]], ["box"])
        self.assertIn("speed", run(cwd="open").stdout)
        self.assertEqual(run("end", body["id"], cwd="open").returncode, 1)
        self.assertEqual(self.refusals(), [])
        self.drop({**body, "id": "q01010000-00000009"})
        self.dispatch()
        self.assertIn("overlaps", self.refusals()[0])
        self.assertEqual(run("end", body["id"]).returncode, 0)
        self.dispatch()
        self.assertNotIn("speed", run(cwd="open").stdout)

    def a_record_to(self, m, c, project="box"):
        m.publish(c, "rec:acts:box:r1", "record", "open", project, None, {"record": {
            "ph": "0.6", "ext": "acts/0.6", "id": "r1", "type": "settled", "project": project, "key": "k1"}})
        return "rec:acts:box:r1"

    def test_a_told_file_naming_a_notice_or_a_record_does_not_jam_the_outbox(self):
        """get_event's rows have no delivered column: a told file with a notice raised past the per-file except, the file
        was never deleted, and every letter after it, and every project after this one, stayed where it was."""
        notice = self.letter_id(self.hubbus("send", "--to", "box", "--type", "info", "--text", "n", cwd=self.ws["open"]).stdout)
        req = self.letter_id(self.hubbus("send", "--to", "box", "--type", "request", "--text", "r", cwd=self.ws["open"]).stdout)
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)
        rec = self.a_record_to(m, c)
        m.record_presence(c, "s-box", "box", self.ws["box"])
        self.drop({"v": 1, "op": "told", "ids": [notice, rec, req], "session": "s-box"}, name="1.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-000000000009", "to": "open", "type": "info", "text": "after"},
                  name="2.json")
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.take_outboxes(c)
        self.assertEqual(list(self.outbox().iterdir()), [], "both files taken in and deleted")
        self.assertEqual(self.refusals(), [])
        self.assertEqual(len(self.rows("id='m11011200-000000000009'")), 1, "the letter after it went out")
        self.assertEqual(self.rows("type='message.delivered' AND ref IN (?,?)", (notice, rec)), [],
                         "a notice's flag is its hooks', as before")
        self.assertEqual([json.loads(r["payload"])["session"] for r in self.rows("type='message.delivered' AND ref=?", (req,))],
                         ["s-box"])

    def test_a_sandboxed_inbox_tells_requests_and_questions_and_only_a_notice_it_was_woken_for(self):
        """Its view has no wakes, so the file names what it read and the platform judges: a notice's or a record's flag stays its
        hooks' unless this session was woken for it."""
        notice = self.letter_id(self.hubbus("send", "--to", "box", "--type", "info", "--text", "n", cwd=self.ws["open"]).stdout)
        woke = self.letter_id(self.hubbus("send", "--to", "box", "--type", "info", "--text", "w", cwd=self.ws["open"]).stdout)
        req = self.letter_id(self.hubbus("send", "--to", "box", "--type", "question", "--text", "q", cwd=self.ws["open"]).stdout)
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)
        rec = self.a_record_to(m, c)
        m.record_presence(c, "s-box", "box", self.ws["box"])
        m.publish(c, f"{woke}:woken:s-box", "message.woken", "box", "box", woke, {"session": "s-box", "ok": True, "batch": "b"})
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.write_view(c, "box", self.ws["box"])
        out = self.in_box("inbox")
        self.assertIn(notice, out)
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.take_outboxes(c)
        self.assertEqual(self.refusals(), [])
        told = {r["ref"] for r in self.rows("type='message.delivered'")}
        self.assertEqual(told, {req, woke})
        self.assertNotIn(notice, told)
        self.assertNotIn(rec, told)

    def test_any_failure_on_one_file_stops_neither_its_outbox_nor_the_next_project(self):
        docs = {**self.docs, "zbox": {"v": 1, "name": "zbox", "paths": {"workspace": str(self.tmp / "ws" / "zbox")},
                                      "enforce": {"sandbox": True}}}
        (self.tmp / "ws" / "zbox").mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.tmp / "ws" / "zbox")], check=True, env={**os.environ, **GIT_ENV})
        self.ws["zbox"] = self.tmp / "ws" / "zbox"
        self.drop({"v": 1, "op": "send", "id": "m11011200-00000000000a", "to": "open", "type": "info", "text": "bad"}, name="1.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-00000000000b", "to": "open", "type": "info", "text": "good"}, name="2.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-00000000000c", "to": "open", "type": "info", "text": "next"},
                  name="1.json", project="zbox")
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)
        real = m.take

        def take(c_, proj, entry, *a):
            if entry.get("text") == "bad":
                raise IndexError("No item with that key")
            return real(c_, proj, entry, *a)

        m.take = take
        with mock.patch.object(m.hubconf, "projects", lambda: docs), \
                mock.patch.object(m.hubconf, "workspace", lambda p: self.ws.get(p)):
            m.take_outboxes(c)
        self.assertEqual(self.rows("id='m11011200-00000000000a'"), [])
        self.assertEqual(len(self.rows("id='m11011200-00000000000b'")), 1)
        self.assertEqual(len(self.rows("id='m11011200-00000000000c'")), 1)
        self.assertEqual(list(self.outbox().iterdir()), [], "the bad file is deleted too")
        self.assertEqual(len(self.refusals()), 1, "and reported to the project")
        self.assertFalse(c.in_transaction)

    def test_a_busy_bus_leaves_the_file_for_the_next_run(self):
        import sqlite3
        self.drop({"v": 1, "op": "send", "id": "m11011200-00000000000d", "to": "open", "type": "info", "text": "wait"})
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs), \
                mock.patch.object(m, "take", mock.Mock(side_effect=sqlite3.OperationalError("database is locked"))):
            with self.assertRaises(sqlite3.OperationalError):
                m.take_outboxes(c)
        self.assertEqual(len(list(self.outbox().iterdir())), 1)
        self.assertFalse(c.in_transaction)

    def test_a_point_never_comes_from_an_outbox(self):
        """Anything in the sandbox can write that file, so a point in it would be the sender's word: the session would be
        told a sender's text is what its fork sent."""
        mid = self.letter_id(self.hubbus("send", "--to", "box", "--type", "request", "--text", "ping", cwd=self.ws["open"]).stdout)
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.write_view(c, "box", self.ws["box"])
        with mock.patch.dict(os.environ, {"HUB_LLM_POINT": m.FORK_POINT}):   # even a real fork's, it can't be told apart
            self.in_box("send", "--to", "open", "--reply-to", mid, "--type", "done", "--text", "pong", session="F1")
            self.in_box("done", mid, session="F1")
        for f in self.outbox().iterdir():
            self.assertNotIn("point", json.loads(f.read_text()))
        self.drop({"v": 1, "op": "send", "id": "m11011200-00000000000f", "to": "open", "type": "info", "text": "forged",
                   "reply_to": mid, "point": m.FORK_POINT}, name="zz1.json")
        self.drop({"v": 1, "op": "done", "ids": [mid], "point": m.FORK_POINT}, name="zz2.json")
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.take_outboxes(c)
        self.assertEqual(self.refusals(), [])
        got = self.rows("ref=? AND type IN ('message','message.done')", (mid,))
        self.assertEqual(len(got), 3)
        self.assertEqual([json.loads(r["payload"]).get("point") for r in got], [None, None, None])

    def test_a_lone_surrogate_in_a_file_stops_nothing(self):
        """Reporting the file raised UnicodeEncodeError inside the handler: never removed, and nothing behind it, in this
        outbox or another project's, was ever taken."""
        self.add_box()
        self.drop('{"v":1,"op":"send","id":"m11011200-00000000000e","to":"\\ud800","type":"info","text":"x"}', name="1.json")
        self.drop('{"v":1,"op":"send","id":"m11011200-000000000011","to":"open","type":"info","text":"\\ud800"}', name="2.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-000000000012", "to": "open", "type": "info", "text": "good"},
                  name="3.json")
        self.drop({"v": 1, "op": "send", "id": "m11011200-000000000013", "to": "open", "type": "info", "text": "next"},
                  name="1.json", project="zbox")
        self.hubbus("dispatch")
        self.assertEqual(list(self.outbox().iterdir()), [], "all taken or refused, and deleted")
        self.assertEqual(len(self.rows("id='m11011200-000000000012'")), 1)
        self.assertEqual(len(self.rows("id='m11011200-000000000013'")), 1)
        self.assertEqual(list(self.outbox("zbox").iterdir()), [])
        self.assertEqual(len(self.refusals()), 2, "each reported, in text that can be stored")

    def in_process_outbox(self, files, **patches):
        """take_outboxes over these {name: bytes}, with its folder faked: names a real file system may not allow."""
        removed = []
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)

        def remove(ws, rel):
            name = rel.split("/")[-1]
            if callable(patches.get("unremovable")) and patches["unremovable"](name):
                raise PermissionError(1, "not permitted")
            removed.append(name)
            files.pop(name)

        with mock.patch.object(m.hubconf, "projects", lambda: self.docs), \
                mock.patch.object(m.nofollow, "entries", lambda ws, box: list(files) if ws == self.ws["box"] else []), \
                mock.patch.object(m.nofollow, "read", lambda ws, rel, cap: files[rel.split("/")[-1]]), \
                mock.patch.object(m.nofollow, "is_dir", lambda ws, rel: False), \
                mock.patch.object(m.nofollow, "remove", remove):
            for k, v in patches.items():
                if k != "unremovable":
                    setattr(m, k, v)
            m.take_outboxes(c)
        return m, removed

    def test_a_file_name_that_is_not_utf8_stops_nothing(self):
        files = {"1\udcff.json": b"{not json", "2.json": json.dumps(
            {"v": 1, "op": "send", "id": "m11011200-000000000014", "to": "open", "type": "info", "text": "good"}).encode()}
        _m, removed = self.in_process_outbox(files)
        self.assertEqual(removed, ["1\udcff.json", "2.json"])
        self.assertEqual(len(self.rows("id='m11011200-000000000014'")), 1)
        self.assertEqual(len(self.refusals()), 1)
        self.assertIn("\\udcff", self.refusals()[0], "named as well as it can be")

    def test_when_reporting_a_file_fails_it_still_goes_and_the_next_is_taken(self):
        files = {"1.json": b"{not json", "2.json": json.dumps(
            {"v": 1, "op": "send", "id": "m11011200-000000000015", "to": "open", "type": "info", "text": "good"}).encode()}

        def boom(*a):
            raise ValueError("cannot say")

        _m, removed = self.in_process_outbox(files, outbox_refused=boom)
        self.assertEqual(removed, ["1.json", "2.json"])
        self.assertEqual(len(self.rows("id='m11011200-000000000015'")), 1)

    def test_a_busy_bus_while_reporting_leaves_the_file(self):
        import sqlite3

        def busy(*a):
            raise sqlite3.OperationalError("database is locked")

        files = {"1.json": b"{not json"}
        with self.assertRaises(sqlite3.OperationalError):
            self.in_process_outbox(files, outbox_refused=busy)
        self.assertEqual(list(files), ["1.json"])

    def test_directories_in_an_outbox_use_up_nothing_and_are_said_once(self):
        """Unlinking a directory fails: it was refused and tried again every minute, and 100 of them sorting first kept the
        letter behind them out for good."""
        self.outbox().mkdir(parents=True)
        for i in range(105):
            (self.outbox() / f"a{i:03}" / "inside").mkdir(parents=True)
        (self.outbox() / "b-empty").mkdir()
        self.drop({"v": 1, "op": "send", "id": "m11011200-000000000016", "to": "open", "type": "info", "text": "behind"},
                  name="z.json")
        self.hubbus("dispatch")
        self.hubbus("dispatch")
        self.assertEqual(len(self.rows("id='m11011200-000000000016'")), 1)
        self.assertEqual(self.refusals(), [], "a project isn't told about each")
        left = sorted(p.name for p in self.outbox().iterdir())
        self.assertEqual((len(left), "b-empty" in left, "z.json" in left), (105, False, False))
        log = (self.tmp / "bus" / "hubbus.log").read_text()
        self.assertEqual(sum("a000" in line for line in log.splitlines()), 1, log[-400:])

    def test_a_file_that_cannot_be_deleted_uses_up_no_run(self):
        send = lambda i: json.dumps({"v": 1, "op": "send", "id": f"m11011200-0000000002{i:02}", "to": "open", "type": "info",
                                     "text": "x"}).encode()
        files = {f"{i:02}.json": send(i) for i in range(6)}
        _m, removed = self.in_process_outbox(files, unremovable=lambda n: n < "04", OUTBOX_RUN=2)
        self.assertEqual(sorted(removed), ["04.json", "05.json"], "the limit counts what left the outbox")

    def test_a_platform_run_in_a_sandboxed_project_writes_no_told(self):
        self.letter_to("box", "ping", typ="request")
        self.dispatch()
        with mock.patch.dict(os.environ, {"HUB_LLM_POINT": "mailbox-escalation"}):
            self.in_box("inbox")
        self.assertFalse(self.outbox().exists() and list(self.outbox().iterdir()))

    def as_run(self, *args, point="mailbox-escalation", letters=()):
        """One mail command as a platform run of the sandboxed project started for these letters."""
        env = {"HUB_LLM_POINT": point, "AGENT_HUB_CONFINED": "1", "MAILBOX_LETTERS": json.dumps(list(letters))}
        with mock.patch.dict(os.environ, env):
            return self.in_box(*args, session=None)

    def a_request(self):
        mid = self.letter_id(self.hubbus("send", "--to", "box", "--type", "request", "--text", "ping", cwd=self.ws["open"]).stdout)
        self.dispatch()
        return mid

    def test_a_handler_replies_and_closes_through_its_outbox_in_either_order(self):
        """Its own reply comes back in the view as taken for good, with no point (never from an outbox): not another's."""
        mid = self.a_request()
        self.as_run("send", "--to", "open", "--reply-to", mid, "--type", "done", "--text", "answer", letters=[mid])
        self.dispatch()
        self.assertTrue(self.view()["state"][mid]["taken"])
        self.as_run("done", mid, letters=[mid])
        self.dispatch()
        self.assertEqual(len(self.rows("type='message.done' AND ref=?", (mid,))), 1)
        self.assertEqual(len(self.rows("type='message' AND source='box' AND ref=?", (mid,))), 1)

    def test_a_handler_is_refused_what_a_session_of_the_project_took(self):
        mid = self.a_request()
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)
        m.record_presence(c, "s-box", "box", self.ws["box"])
        self.in_box("ack", mid)
        self.dispatch()
        self.assertTrue(self.view()["state"][mid]["taken"])
        with self.assertRaises(SystemExit):
            self.as_run("done", mid, letters=[mid])
        with self.assertRaises(SystemExit):
            self.as_run("send", "--to", "open", "--reply-to", mid, "--type", "done", "--text", "x", letters=[mid])

    def test_the_rules_hold_on_the_view_too(self):
        mid, other = self.a_request(), self.a_request()
        for args in (("done", other), ("ack", mid), ("show", other), ("thread", other), ("open-questions",),
                     ("send", "--to", "open", "--reply-to", mid, "--type", "info", "--text", "x"),
                     ("send", "--to", "open", "--type", "done", "--text", "x")):
            with self.subTest(args[0]), self.assertRaises(SystemExit):
                self.as_run(*args, letters=[mid])
        out = self.as_run("inbox", letters=[mid])
        self.assertIn(mid, out)
        self.assertNotIn(other, out)
        self.assertFalse(self.outbox().exists() and list(self.outbox().iterdir()), "nothing was queued")

    def test_a_fork_is_not_refused_for_its_own_row_in_the_view(self):
        mid = self.a_request()
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)
        m.claim(c, [m.get_message(c, mid)], "resume", session="s-box", run="r0")
        self.dispatch()
        self.assertTrue(self.view()["state"][mid]["fork_only"])
        with self.assertRaises(SystemExit):
            self.as_run("done", mid, letters=[mid])
        self.as_run("done", mid, point="mailbox-conversation", letters=[mid])

    def test_a_question_close_with_a_reply_to_is_refused_from_an_outbox_too(self):
        mid = self.a_request()
        qid = self.letter_id(self.hubbus("send", "--to", "owner", "--type", "question", "--text", "still?", cwd=self.ws["box"]).stdout)
        self.dispatch()
        self.drop({"v": 1, "op": "send", "id": "m11071200-0123456789ab", "to": "owner", "type": "done", "question": qid,
                   "reply_to": mid, "text": "forged"})
        self.dispatch()
        self.assertEqual(self.rows("id='m11071200-0123456789ab'"), [])
        self.assertEqual(len(self.refusals()), 1)

    def test_a_told_entry_is_checked_like_the_command(self):
        mine = self.letter_id(self.hubbus("send", "--to", "box", "--type", "request", "--text", "a", cwd=self.ws["open"]).stdout)
        theirs = self.letter_id(self.hubbus("send", "--to", "open", "--type", "request", "--text", "b", cwd=self.ws["open"]).stdout)
        m = self.on_bus()
        c = m.db()
        self.addCleanup(c.close)
        m.record_presence(c, "s-box", "box", self.ws["box"])
        m.record_presence(c, "s-open", "open", self.ws["open"])
        self.drop({"v": 1, "op": "told", "ids": [theirs], "session": "s-box"}, name="1.json")
        self.drop({"v": 1, "op": "told", "ids": "x", "session": "s-box"}, name="2.json")
        self.drop({"v": 1, "op": "told", "ids": [mine], "session": "s-open"}, name="3.json")  # not this project's session
        self.drop({"v": 1, "op": "told", "ids": [mine], "session": "made-up"}, name="4.json")
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            m.take_outboxes(c)
        self.assertEqual(len(self.refusals()), 2)
        self.assertEqual(self.rows("type IN ('message.delivered','message.routed')"), [])

    def test_mcp_server_in_a_sandboxed_project(self):
        self.hubbus("send", "--to", "box", "--type", "info", "--text", "for box", cwd=self.ws["open"])
        self.dispatch()
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "inbox", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                    "name": "send", "arguments": {"to": "open", "type": "info", "text": "via mcp"}}}]
        shutil.move(self.tmp / "bus", self.tmp / "bus-away")
        r = subprocess.run([sys.executable, str(BIN / "mcp_server.py")], input="".join(json.dumps(m) + "\n" for m in msgs),
                           env=self.env, cwd=self.ws["box"], capture_output=True, text=True, timeout=60)
        out = {m["id"]: m for m in map(json.loads, r.stdout.splitlines())}
        self.assertIn("📬 1", out[0]["result"]["instructions"])
        self.assertIn("for box", out[1]["result"]["content"][0]["text"])
        self.assertFalse(out[2]["result"]["isError"], out[2])
        self.assertFalse((self.tmp / "bus").exists())
        shutil.move(self.tmp / "bus-away", self.tmp / "bus")
        self.dispatch()
        self.assertEqual([r["source"] for r in self.rows("type='message' AND to_project='open'")], ["box"])


class RunFailure(Fixture):
    """A mailbox run that fails records it: llm.py's own job_failed inherits the run's list of letters, and only the agent
    it starts is under the list's rules. The real llm.py and hubbus; the fixture's runtime has no agent, so the run fails."""

    def run_llm(self, point, cwd, **env):
        prompt = self.tmp / "prompt.txt"
        prompt.write_text("x")
        return subprocess.run([sys.executable, str(BIN / "llm.py"), "run", point, "--prompt-file", str(prompt)],
                              env={**self.env, **env}, cwd=cwd, capture_output=True, text=True, timeout=60)

    def failures(self):
        return [json.loads(r["payload"])["job"] for r in self.rows("type='job.failed'")]

    def test_a_handler_or_a_forks_failure_reaches_the_bus(self):
        self.letter_to("open", "a bus to be on")
        for point in ("mailbox-escalation", "mailbox-conversation"):
            for project in ("open", "box"):
                with self.subTest(point=point, project=project):
                    before = len(self.failures())
                    r = self.run_llm(point, self.ws[project], MAILBOX_PROJECT=project, MAILBOX_LETTERS='["m1"]')
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertEqual(self.failures()[before:], [f"llm:{point}"])

    def test_the_agent_it_starts_still_cannot_publish(self):
        self.letter_to("open", "a bus to be on")
        r = self.hubbus("publish", "job.failed", "--source", "llm", "--payload", "{}", cwd=self.ws["open"], check=False,
                        env={"HUB_LLM_POINT": "mailbox-escalation", "MAILBOX_LETTERS": '["m1"]'})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.failures(), [])


class McpPresence(Fixture):
    """docs/design/mailbox-runtimes.md step 1 (A3): a sandboxed project's MCP server records presence through its
    outbox (op presence), taken in only while that server process runs; its notice counts from the view."""

    def presence(self):
        db = self.tmp / "bus" / "bus.db"
        c = sqlite3.connect(db)
        try:
            return c.execute("SELECT session, project, runtime, via FROM presence").fetchall()
        finally:
            c.close()

    def test_presence_goes_through_the_outbox_and_counts_only_while_the_server_runs(self):
        self.letter_to("box", "for box")
        self.dispatch()   # the view now has the letter
        p = subprocess.Popen([sys.executable, str(BIN / "mcp_server.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, env=self.env, cwd=self.ws["box"], text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.kill)

        def rpc(i, method, params):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
            p.stdin.flush()
            return json.loads(p.stdout.readline())

        rpc(0, "initialize", {"clientInfo": {"name": "codex"}})
        text = rpc(1, "tools/call", {"name": "show", "arguments": {"id": "nothing"}})["result"]["content"][0]["text"]
        self.assertIn("📬 1", text, "the count comes from the view")
        ops = sorted(json.loads(f.read_text())["op"] for f in self.outbox().iterdir())
        self.assertEqual(ops, ["presence", "presence"])
        self.assertFalse(any("presence" in str(r) for r in self.rows()), "nothing written to the bus by the server")
        self.dispatch()
        rows = self.presence()
        self.assertEqual([r[1:] for r in rows], [("box", "mcp:codex", "tool")])
        self.assertRegex(rows[0][0], rf"^mcp:{p.pid}:\d+$")
        self.assertEqual(self.refusals(), [])
        p.stdin.close()
        p.wait(timeout=30)
        self.drop({"v": 1, "op": "presence", "session": rows[0][0], "cwd": str(self.ws["box"]), "via": "tool",
                   "runtime": "mcp:codex"}, name="late.json")
        self.hubbus("dispatch")
        self.assertEqual(self.refusals(), [], "a server that has exited since is dropped quietly")


class Policy(Fixture):
    def test_the_bus_is_in_no_sandbox_of_a_sandboxed_project(self):
        import policy
        import runtime_claude
        with mock.patch.object(hubconf, "BUS_DIR", self.tmp / "bus"):
            box = policy.policy("box", self.docs["box"], {"projects": self.docs})
            opn = policy.policy("open", self.docs["open"], {"projects": self.docs})
            sandbox, deny, _allow = runtime_claude.settings(box)
        bus = policy.tilde(self.tmp / "bus")
        self.assertNotIn(bus, box["write"])
        self.assertIn(self.tmp / "bus", box["deny_read"])
        self.assertIn(bus, sandbox["filesystem"]["denyRead"])
        self.assertNotIn(bus, sandbox["filesystem"]["allowWrite"])
        self.assertIn(bus, opn["write"], "nothing changes for a project that isn't sandboxed")


class Routing(Fixture):
    def test_platform_processes_in_a_project_folder_still_reach_the_bus(self):
        """A job's llm.py runs in the project's folder and publishes job.failed as itself: not the project's outbox."""
        self.hubbus("publish", "job.failed", "--source", "llm", "--payload", json.dumps({"job": "llm:x"}),
                    cwd=self.ws["box"])
        self.hubbus("send", "--from", "agent-hub", "--to", "box", "--type", "info", "--text", "from the platform",
                    cwd=self.ws["box"])
        self.assertEqual([(r["type"], r["source"]) for r in self.rows()],
                         [("job.failed", "llm"), ("message", "agent-hub")])
        self.assertFalse(self.outbox().exists())

    def test_a_letter_the_hook_delivered_can_be_answered_at_once(self):
        """The hook delivers from the bus; the view is written right there, not only at the next dispatch."""
        req = self.letter_id(self.hubbus("send", "--to", "box", "--type", "request", "--text", "ping",
                                         cwd=self.ws["open"]).stdout)
        m = load_hubbus()
        m.DB = self.tmp / "bus" / "bus.db"
        with mock.patch.object(m.hubconf, "projects", lambda: self.docs):
            self.assertIn("ping", m.mail_text("prompt", "s1", str(self.ws["box"])) or "")
        self.hubbus("send", "--to", "open", "--type", "done", "--reply-to", req, "--text", "pong", cwd=self.ws["box"])
        self.hubbus("done", req, cwd=self.ws["box"])

    def test_the_outbox_is_never_written_through_a_link(self):
        """Whoever runs it (a user's terminal in the folder has the user's authority)."""
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        names.repo_dir(self.ws["box"] / ".git").mkdir(parents=True)
        self.outbox().symlink_to(elsewhere)
        r = self.hubbus("send", "--to", "open", "--type", "info", "--text", "x", cwd=self.ws["box"], check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_task_from_an_outbox_keeps_its_texts_key(self):
        """With records on, a task's key is its text's (task_key): the letter id the outbox picks is not a key."""
        cfg = json.loads((self.tmp / "config" / "hub.json").read_text())
        cfg["mailbox"] = {"records": True}
        (self.tmp / "config" / "hub.json").write_text(json.dumps(cfg))
        self.hubbus("send", "--to", "owner", "--type", "task", "--text", "renew the token", cwd=self.ws["box"])
        self.hubbus("send", "--to", "owner", "--type", "task", "--text", "renew  the token", cwd=self.ws["box"])
        self.dispatch()
        m = load_hubbus()
        recs = [json.loads(r["payload"])["record"] for r in self.rows("type='record'")]
        self.assertEqual([(r["type"], r["key"], r["project"]) for r in recs],
                         [("raised", m.task_key("box", "renew the token"), "box")])
        self.assertEqual(self.refusals(), [])
