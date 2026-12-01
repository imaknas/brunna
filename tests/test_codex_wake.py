"""Waking a Codex session (docs/design/runtime-codex.md, Step 3 r4, D4): asked of the user's daemon over its control socket.

A stand-in daemon here speaks what 0.172's did when measured 12-01 (WebSocket over a unix socket, JSON-RPC: initialize,
thread/read, thread/queue/add, thread/queue/delete), so the adapter's client, its gaps and the take-back of a message queued
on a thread that unloaded meanwhile are tested without Codex. The real daemon: conformance_codex's session-wake.

    bin/py -m unittest tests.test_codex_wake
"""
import base64
import hashlib
import json
import os
import pathlib
import shutil
import socket
import struct
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import runtime_codex  # noqa: E402
import runtime_ports  # noqa: E402

SID = "01a23093-0fb1-7c63-9250-e01755415920"
GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class FakeDaemon:
    """threads: {id: "idle" | "active" | "notLoaded"}; unload_on_add: the thread unloads as a message is queued (the race
    r4 takes back); queue: {thread: [submission]}; calls: the methods asked, in order."""

    def __init__(self, path: str):
        self.threads, self.queue, self.calls = {}, {}, []
        self.unload_on_add = False
        self.refuse_delete = False
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(path)
        self.srv.listen(4)
        self.n = 0
        threading.Thread(target=self.serve, daemon=True).start()

    def close(self):
        self.srv.close()

    def serve(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self.client, args=(c,), daemon=True).start()

    @staticmethod
    def _need(c, buf, n):
        while len(buf[0]) < n:
            chunk = c.recv(65536)
            if not chunk:
                raise OSError("gone")
            buf[0] += chunk
        out, buf[0] = buf[0][:n], buf[0][n:]
        return out

    def client(self, c):
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                data += c.recv(4096)
            head, _s, rest = data.partition(b"\r\n\r\n")
            key = next(line.split(b":", 1)[1].strip() for line in head.split(b"\r\n")
                       if line.lower().startswith(b"sec-websocket-key"))
            acc = base64.b64encode(hashlib.sha1(key + GUID).digest())
            c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
            buf = [rest]
            while True:
                b0, b1 = self._need(c, buf, 2)
                n = b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._need(c, buf, 2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._need(c, buf, 8))[0]
                mask = self._need(c, buf, 4)
                body = bytes(b ^ mask[i % 4] for i, b in enumerate(self._need(c, buf, n)))
                if b0 & 0x0F == 0x8:
                    return
                msg = json.loads(body)
                if "id" not in msg:
                    continue
                self.calls.append(msg["method"])
                self.send(c, {"jsonrpc": "2.0", "id": msg["id"], **self.answer(msg["method"], msg.get("params") or {})})
        except OSError:
            pass
        finally:
            c.close()

    @staticmethod
    def send(c, obj):
        data = json.dumps(obj).encode()
        n = len(data)
        head = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n))
        c.sendall(head + data)

    def answer(self, method, p):
        tid = p.get("threadId")
        if method == "initialize":
            return {"result": {"userAgent": "fake"}}
        if method == "thread/read":
            if tid not in self.threads:
                return {"error": {"code": -32600, "message": f"thread not loaded: {tid}"}}
            return {"result": {"thread": {"id": tid, "status": {"type": self.threads[tid]}}}}
        if method == "thread/queue/add":
            self.n += 1
            sub = {"id": f"sub-{self.n}", "clientUserMessageId": p["clientUserMessageId"], "input": p["input"]}
            if self.threads.get(tid) in ("idle", "active") and not self.unload_on_add:
                return {"result": {"queuedSubmission": sub}}   # a loaded thread takes it at once
            if self.unload_on_add:
                self.threads[tid] = "notLoaded"
            self.queue.setdefault(tid, []).append(sub)
            return {"result": {"queuedSubmission": sub}}
        if method == "thread/queue/delete":
            if self.refuse_delete:
                return {"result": {"deleted": False}}
            before = len(self.queue.get(tid, []))
            self.queue[tid] = [s for s in self.queue.get(tid, []) if s["id"] != p["queuedSubmissionId"]]
            return {"result": {"deleted": len(self.queue[tid]) < before}}
        return {"error": {"code": -32601, "message": "unknown"}}


class Wake(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # the socket where a unix socket path fits, the home's link pointing at it (as Codex's does)
        self.sockdir = tempfile.mkdtemp(prefix="cw", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.sockdir, ignore_errors=True)
        real = os.path.join(self.sockdir, "s")
        self.d = FakeDaemon(real)
        self.addCleanup(self.d.close)
        self.home = self.tmp / "codex-home"
        (self.home / "app-server-control").mkdir(parents=True)
        (self.home / "app-server-control" / "app-server-control.sock").symlink_to(real)
        self.record = {"runtime": "codex", "version": "0.172.0", "project": "proj"}
        self.sandboxed = set()
        for p in (mock.patch.object(runtime_codex, "codex_home", lambda: self.home),
                  mock.patch.object(runtime_ports, "session_version", lambda s, rec=None: self.record),
                  mock.patch.object(runtime_ports, "_sessions_sandboxed", lambda proj: proj in self.sandboxed)):
            p.start()
            self.addCleanup(p.stop)

    def test_a_loaded_thread_of_an_unsandboxed_project_is_woken(self):
        self.d.threads[SID] = "idle"
        self.assertTrue(runtime_codex.can_wake(SID))
        self.assertIsNone(runtime_codex.wake_gap(SID))
        self.assertTrue(runtime_codex.wake(SID, "📬 brunna: 1 letter"))
        self.assertIn("thread/queue/add", self.d.calls)
        self.assertNotIn("thread/queue/delete", self.d.calls)
        self.assertEqual(self.d.queue.get(SID, []), [])

    def test_a_sandboxed_projects_session_is_never_woken(self):
        self.d.threads[SID] = "idle"
        self.sandboxed.add("proj")
        self.assertFalse(runtime_codex.can_wake(SID))
        self.assertEqual(runtime_codex.wake_gap(SID), "not_armed")
        self.assertFalse(runtime_codex.wake(SID, "x"))
        self.assertNotIn("thread/queue/add", self.d.calls)

    def test_a_record_with_no_project_or_an_older_version_isnt_armed(self):
        self.d.threads[SID] = "idle"
        for rec in ({"runtime": "codex", "version": "0.172.0"}, {"runtime": "codex", "version": "0.171.9", "project": "proj"},
                    {"runtime": "claude", "version": "0.172.0", "project": "proj"}, {}):
            with self.subTest(rec=rec):
                self.record = rec
                self.assertEqual(runtime_codex.wake_gap(SID), "not_armed")
                self.assertFalse(runtime_codex.wake(SID, "x"))
        self.assertNotIn("thread/queue/add", self.d.calls)

    def test_an_unloaded_or_unknown_thread_is_stopped_and_no_daemon_isnt_armed(self):
        self.d.threads[SID] = "notLoaded"
        self.assertEqual(runtime_codex.wake_gap(SID), "stopped")
        del self.d.threads[SID]   # the daemon never had it ("thread not loaded")
        self.assertEqual(runtime_codex.wake_gap(SID), "stopped")
        (self.home / "app-server-control" / "app-server-control.sock").unlink()
        self.assertEqual(runtime_codex.wake_gap(SID), "not_armed")
        self.assertFalse(runtime_codex.wake(SID, "x"))

    def test_a_message_queued_as_the_thread_unloaded_is_taken_back(self):
        self.d.threads[SID] = "idle"
        self.d.unload_on_add = True
        self.assertFalse(runtime_codex.wake(SID, "x"))
        self.assertEqual(self.d.calls[-1], "thread/queue/delete")
        self.assertEqual(self.d.queue[SID], [])

    def test_a_take_back_that_fails_is_said_not_left_silent(self):
        self.d.threads[SID] = "idle"
        self.d.unload_on_add = True
        self.d.refuse_delete = True
        with self.assertRaises(runtime_codex.DaemonError):
            runtime_codex.wake(SID, "x")

    def test_an_id_of_the_wrong_form_is_never_asked(self):
        self.assertEqual(runtime_codex.wake_gap("../x"), "not_armed")
        self.assertFalse(runtime_codex.wake("../x", "x"))
        self.assertEqual(self.d.calls, [])

    def test_the_queued_message_is_the_notice_as_text_under_the_platforms_id(self):
        seen = []
        orig = self.d.answer

        def spy(method, p):
            if method == "thread/queue/add":
                seen.append(p)
            return orig(method, p)
        self.d.answer = spy
        self.d.threads[SID] = "active"
        self.assertTrue(runtime_codex.wake(SID, "the notice"))
        self.assertEqual(seen[0]["input"], [{"type": "text", "text": "the notice"}])
        self.assertTrue(seen[0]["clientUserMessageId"].startswith(runtime_codex.WAKE_ID))

    def test_a_daemon_that_doesnt_answer_isnt_asked_again_at_once(self):
        """A hung daemon costs one timeout, not one per session a dispatch tick asks about (r4's review, should-fix 3)."""
        self.d.threads[SID] = "idle"
        self.addCleanup(runtime_codex._QUIET.__setitem__, 0, 0.0)
        with mock.patch.object(runtime_codex, "DAEMON_TIMEOUT_S", 0.2):
            hang = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            path = os.path.join(self.sockdir, "h")
            hang.bind(path)
            hang.listen(4)
            self.addCleanup(hang.close)
            link = self.home / "app-server-control" / "app-server-control.sock"
            link.unlink()
            link.symlink_to(path)
            self.assertEqual(runtime_codex.wake_gap(SID), "not_armed")
            self.assertGreater(runtime_codex._QUIET[0], 0)
            calls = len(self.d.calls)
            self.assertEqual(runtime_codex.wake_gap(SID), "not_armed")
            self.assertEqual(len(self.d.calls), calls)

    def test_the_port_is_there(self):
        self.assertIn("wake", runtime_ports.capabilities("codex"))
        self.assertIsNone(runtime_codex.unsupported("wake"))
        self.assertTrue(runtime_codex.note("wake"))


if __name__ == "__main__":
    unittest.main()
