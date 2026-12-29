"""An HTTP CONNECT proxy on a free loopback port that lets through only the hosts it is given, on port 443
(docs/design/runtime-antigravity.md A3): the one way out of a wall whose sandbox can't name hosts. It never sees what goes
through (TLS stays end to end). Standard library only.

  with AllowProxy(hosts) as p: p.port; p.refused → the hosts it refused, each once
"""
from __future__ import annotations

import socket
import threading

HEAD_MAX = 16 << 10
CONNECT_S = 30
CONNS = 64      # open at once


class AllowProxy:
    def __init__(self, hosts):
        self.hosts, self.refused = frozenset(hosts), []
        self._open, self._lock, self._closed = set(), threading.Lock(), False
        self._room = threading.BoundedSemaphore(CONNS)

    def __enter__(self) -> "AllowProxy":
        self._s = socket.create_server(("127.0.0.1", 0))
        self.port = self._s.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def __exit__(self, *_a) -> None:
        _shut(self._s)
        with self._lock:
            self._closed = True
            still = list(self._open)
        for c in still:
            _shut(c)

    def _accept(self) -> None:
        while not self._closed:
            try:
                c, _addr = self._s.accept()
            except OSError:
                return
            if not self._room.acquire(blocking=False):
                c.close()
                continue
            threading.Thread(target=self._one, args=(c,), daemon=True).start()

    def _keep(self, s) -> None:
        with self._lock:
            self._open.add(s)
            closed = self._closed
        if closed:
            _shut(s)

    def _one(self, c) -> None:
        up = None
        self._keep(c)
        try:
            c.settimeout(CONNECT_S)
            head = b""
            while b"\r\n\r\n" not in head:
                d = c.recv(4096)
                if not d or len(head) > HEAD_MAX:
                    return
                head += d
            head, rest = head.split(b"\r\n\r\n", 1)
            words = head.split(b"\r\n", 1)[0].decode("latin-1").split()
            host, _sep, port = (words[1] if len(words) == 3 else "").rpartition(":")
            if len(words) != 3 or words[0] != "CONNECT" or port != "443" or host.lower() not in self.hosts:
                if host and host not in self.refused and len(self.refused) < 100:
                    self.refused.append(host)
                c.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                return
            up = socket.create_connection((host, 443), CONNECT_S)
            self._keep(up)
            c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            for s in (c, up):
                s.settimeout(None)
            if rest:
                up.sendall(rest)
            t = threading.Thread(target=_copy, args=(up, c), daemon=True)
            t.start()
            _copy(c, up)
            t.join()
        except OSError:
            pass
        finally:
            for s in (c, up):
                if s is not None:
                    _shut(s)
                    with self._lock:
                        self._open.discard(s)
            self._room.release()


def _copy(a, b) -> None:
    try:
        while (d := a.recv(1 << 16)):
            b.sendall(d)
        b.shutdown(socket.SHUT_WR)
    except OSError:
        for s in (a, b):
            _shut(s)


def _shut(s) -> None:
    try:
        s.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    s.close()
