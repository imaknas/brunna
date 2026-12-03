#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""The installed services' way out (docs/design/service-ecosystem.md, step 7): an HTTPS CONNECT proxy with one listening
socket on 127.0.0.1 per installed service and phase (run, setup), each with its own token and allowlist. A platform
service, kept running.

  CONNECT host:443 only, with the socket's token (Proxy-Authorization: Basic <service>:<token>); the host in the
  socket's allowlist (exact, or *.example.com for its subdomains); the name resolved here, only global addresses kept
  (IPv4-mapped, 6to4 and NAT64 unwrapped first: never loopback, private, link-local, the tailnet's 100.64/10,
  0.0.0.0/8, 198.18/15, multicast); connected to exactly that address; the TLS ClientHello's SNI must be the host.
  Header and idle timeouts, at most MAX_CONNS per socket. Each connection logged to <state>/services/proxy.jsonl.
Ports and tokens: <state>/services/proxy.json ({service: {run: {port, token}, setup: {port, token}}}), which
sandboxed-run reads for a service's environment and profile; re-read every RELOAD_S as services come and go.
Run: the run allowlist is granted.network; the setup one is policy.SETUP_HOSTS plus granted.network.
A project's capability runs (the uv capability: policy.runner_capability) get a socket too, keyed <cap>.<project>, phase
run, with the project's session domains as its allowlist (policy.runner_allowlists).

  service-proxy.py        serve (the platform service)
Standard library only (and the platform's modules).
"""
from __future__ import annotations

import base64
import datetime
import ipaddress
import json
import os
import pathlib
import secrets
import select
import socket
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402

STATE_FILE = hubconf.STATE / "services" / "proxy.json"
LOG = hubconf.STATE / "services" / "proxy.jsonl"
RELOAD_S = 30
RELOAD = hubconf.STATE / "services" / "proxy.reload"   # touched by brunna service add: re-read now
HEADER_S = 10
IDLE_S = 300
MAX_CONNS = 16
MAX_HEADER = 16 << 10
PORT = 443
# platform modules this file imports inside functions: imported at start (code_watch.preload; service-code.md D4)
PRELOAD = ("installed_services", "policy", "code_watch")


# ---------- the rules (pure, tested in-process) ----------

def allowed(host: str, allow: list[str]) -> bool:
    host = host.lower().rstrip(".")
    for a in allow:
        a = a.lower().rstrip(".")
        if a.startswith("*.") and host.endswith(a[1:]) and host != a[2:]:
            return True
        if host == a:
            return True
    return False


def unwrap(ip):
    """The address an IPv6 form carries (IPv4-mapped, 6to4, NAT64 64:ff9b::/96), else itself."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return ip.ipv4_mapped
        if ip.sixtofour:
            return ip.sixtofour
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip


BLOCKED = [ipaddress.ip_network(n) for n in ("0.0.0.0/8", "100.64.0.0/10", "198.18.0.0/15", "224.0.0.0/4",
                                             "240.0.0.0/4", "::/96")]   # ::/96: IPv4-compatible (::a.b.c.d)


def reachable(addr: str) -> bool:
    """A global address the proxy may connect to."""
    try:
        ip = unwrap(ipaddress.ip_address(addr))
    except ValueError:
        return False
    if any(ip in n for n in BLOCKED if n.version == ip.version):
        return False
    return ip.is_global and not ip.is_multicast


def sni(hello: bytes) -> str | None:
    """The server name in a TLS ClientHello record, or None."""
    try:
        if len(hello) < 5 or hello[0] != 0x16:
            return None
        body = hello[5:5 + int.from_bytes(hello[3:5], "big")]
        if body[0] != 0x01:
            return None
        i = 4 + 2 + 32                      # handshake header, version, random
        i += 1 + body[i]                    # session id
        i += 2 + int.from_bytes(body[i:i + 2], "big")   # cipher suites
        i += 1 + body[i]                    # compression
        end = i + 2 + int.from_bytes(body[i:i + 2], "big")
        i += 2
        while i + 4 <= end:
            etype, elen = int.from_bytes(body[i:i + 2], "big"), int.from_bytes(body[i + 2:i + 4], "big")
            ext = body[i + 4:i + 4 + elen]
            if etype == 0:   # server_name
                j = 2
                while j + 3 <= len(ext):
                    ntype, nlen = ext[j], int.from_bytes(ext[j + 1:j + 3], "big")
                    if ntype == 0:
                        return ext[j + 3:j + 3 + nlen].decode("ascii", "strict").lower()
                    j += 3 + nlen
                return None
            i += 4 + elen
    except (IndexError, UnicodeDecodeError):
        return None
    return None


def parse_connect(head: bytes, service: str, token: str, port: int = PORT) -> tuple[str | None, str]:
    """(the host asked for, or None, and why not)."""
    try:
        text = head.decode("latin-1")
    except UnicodeDecodeError:
        return None, "not text"
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or parts[0] != "CONNECT":
        return None, "only CONNECT"
    host = parts[1].rpartition(":")[0]
    if parts[1].rpartition(":")[2] != str(port) or not host or host.startswith("["):
        return None, "only host:443"
    want = "Basic " + base64.b64encode(f"{service}:{token}".encode()).decode()
    got = [line.split(":", 1)[1].strip() for line in lines[1:] if line.lower().startswith("proxy-authorization:")]
    if not got or not secrets.compare_digest(got[0], want):
        return None, "wrong token"
    return host.lower(), ""


# ---------- serving ----------

def _log(service: str, phase: str, host: str, ok: bool, why: str = "", sent: int = 0, got: int = 0) -> None:
    line = json.dumps({"at": datetime.datetime.now().isoformat(timespec="seconds"), "service": service,
                       "phase": phase, "host": host[:253], "ok": ok, "why": why, "sent": sent, "got": got}) + "\n"
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode())
        finally:
            os.close(fd)
    except OSError:
        pass


def _read_head(conn: socket.socket) -> bytes | None:
    end = time.monotonic() + HEADER_S   # the whole header within HEADER_S, not each read
    buf = b""
    while b"\r\n\r\n" not in buf:
        left = end - time.monotonic()
        if left <= 0:
            return None
        conn.settimeout(left)
        chunk = conn.recv(4096)
        if not chunk:
            return None
        buf += chunk
        if len(buf) > MAX_HEADER:
            return None
    return buf.split(b"\r\n\r\n", 1)[0]


def _peek_hello(conn: socket.socket) -> bytes:
    """The whole first TLS record (the ClientHello), peeked, within HEADER_S: one read may hold only part of it."""
    end = time.monotonic() + HEADER_S
    got = b""
    while time.monotonic() < end:
        conn.settimeout(max(0.1, end - time.monotonic()))
        got = conn.recv(MAX_HEADER, socket.MSG_PEEK)
        if not got:
            break
        if len(got) >= 5 and len(got) >= 5 + int.from_bytes(got[3:5], "big") or len(got) >= MAX_HEADER:
            break
        time.sleep(0.05)
    return got


def handle(conn: socket.socket, service: str, phase: str, token: str, allow: list[str],
           global_only: bool = True, port: int = PORT) -> None:
    """One client connection: checked, then relayed both ways until either side closes or IDLE_S passes.
    global_only and port: the test's own (a local upstream); the service never chooses them."""
    host = ""
    try:
        head = _read_head(conn)
        if head is None:
            return
        host, why = parse_connect(head, service, token, port)
        if host is None:
            conn.sendall(b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n" if why == "wrong token" else
                         b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
            _log(service, phase, "", False, why)
            return
        if not allowed(host, allow):
            conn.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            _log(service, phase, host, False, "not granted")
            return
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            _log(service, phase, host, False, "no address")
            return
        addrs = [i for i in infos if not global_only or reachable(i[4][0])]
        if not addrs:
            conn.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            _log(service, phase, host, False, "not a public address")
            return
        conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        hello = _peek_hello(conn)
        if sni(hello) != host:
            _log(service, phase, host, False, "TLS server name isn't the host asked for")
            return
        up = None
        for fam, stype, proto, _c, sa in addrs:   # each checked address in turn, exactly it: never resolved again
            s = socket.socket(fam, stype, proto)
            s.settimeout(HEADER_S)
            try:
                s.connect(sa)
                up = s
                break
            except OSError:
                s.close()
        if up is None:
            _log(service, phase, host, False, "can't connect")
            return
        sent = got = 0
        conn.settimeout(IDLE_S)   # a peer that stops reading can't hold a send forever
        up.settimeout(IDLE_S)
        last = time.monotonic()
        try:
            while time.monotonic() - last < IDLE_S:
                r, _w, _x = select.select([conn, up], [], [], 5)
                for s in r:
                    data = s.recv(65536)
                    if not data:
                        raise EOFError
                    (up if s is conn else conn).sendall(data)
                    if s is conn:
                        sent += len(data)
                    else:
                        got += len(data)
                    last = time.monotonic()
        except (EOFError, OSError):
            pass
        finally:
            up.close()
        _log(service, phase, host, True, "", sent, got)
    except OSError as e:
        _log(service, phase, host, False, f"{type(e).__name__}")
    finally:
        conn.close()


class Listener:
    def __init__(self, service: str, phase: str, port: int, token: str, allow: list[str]):
        self.service, self.phase, self.token, self.allow = service, phase, token, allow
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", port))
        self.sock.listen(32)
        self.port = self.sock.getsockname()[1]
        self.active = 0
        self.lock = threading.Lock()
        self.closed = False
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        while not self.closed:
            try:
                conn, _a = self.sock.accept()
            except OSError:
                return
            with self.lock:
                if self.active >= MAX_CONNS:
                    conn.close()
                    continue
                self.active += 1
            try:
                threading.Thread(target=self._one, args=(conn,), daemon=True).start()
            except RuntimeError:   # no thread to be had: this one is dropped, the loop goes on
                with self.lock:
                    self.active -= 1
                conn.close()

    def _one(self, conn) -> None:
        try:
            handle(conn, self.service, self.phase, self.token, self.allow)
        finally:
            with self.lock:
                self.active -= 1

    def close(self) -> None:
        self.closed = True
        self.sock.close()


def sockets(entries: dict) -> dict[tuple[str, str], list[str]]:
    """{(key, phase): allowlist}: each installed service's run and setup, and each project capability's runs (their
    key has a dot, which no service name has; phase run; policy.runner_allowlists)."""
    import policy
    out = {(name, phase): allow for name, e in sorted(entries.items()) for phase, allow in allowlists(e).items()}
    out.update({(key, "run"): allow for key, allow in policy.runner_allowlists().items()})
    return out


def allowlists(entry: dict) -> dict[str, list[str]]:
    import policy
    granted = list((entry.get("granted") or {}).get("network") or [])
    return {"run": granted, "setup": sorted({*policy.SETUP_HOSTS, *granted})}


def _taken_ports() -> set[int]:
    """Ports the registry gives projects' services (expose.local_port): never bound here."""
    out = set()
    for doc in (hubconf.projects() or {}).values():
        for s in doc.get("services") or []:
            port = ((s or {}).get("expose") or {}).get("local_port") if isinstance(s, dict) else None
            if isinstance(port, int):
                out.add(port)
    return out


def serve() -> int:
    import code_watch
    import installed_services as svc
    code_watch.preload(PRELOAD)
    listeners: dict[tuple[str, str], Listener] = {}
    # the checkout moved on (docs/design/service-code.md D3): exit once no connection is open, and the service manager
    # starts the new code, which binds the same ports with the same tokens (proxy.json)
    watch = code_watch.Watch("service-proxy")
    while True:
        entries = svc.entries()
        try:
            known = json.loads(STATE_FILE.read_text())
        except (OSError, ValueError):
            known = {}
        taken = _taken_ports()
        state: dict[str, dict] = {}
        wanted = sockets(entries)
        for (name, phase), allow in wanted.items():
            key = (name, phase)
            old = (known.get(name) or {}).get(phase) or {}
            if key in listeners and listeners[key].port in taken:   # a project's service now wants this port
                listeners.pop(key).close()
            if key in listeners:
                listeners[key].allow = allow
            else:
                token = old.get("token") or secrets.token_urlsafe(24)
                port = old.get("port") if isinstance(old.get("port"), int) and old["port"] not in taken else 0
                try:
                    listeners[key] = Listener(name, phase, port, token, allow)
                except OSError:
                    try:
                        listeners[key] = Listener(name, phase, 0, token, allow)
                    except OSError as err:
                        print(f"service-proxy: {name} {phase}: can't listen ({err})", file=sys.stderr, flush=True)
                        continue
                if listeners[key].port in taken:
                    listeners.pop(key).close()
                    continue
            lis = listeners[key]
            state.setdefault(name, {})[phase] = {"port": lis.port, "token": lis.token}
        for key in [k for k in listeners if k not in wanted]:
            listeners.pop(key).close()
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(state, fh)
        os.replace(tmp, STATE_FILE)
        end = time.monotonic() + RELOAD_S
        while time.monotonic() < end:   # brunna service add asks for a new service's sockets at once
            if RELOAD.exists():
                RELOAD.unlink(missing_ok=True)
                break
            if watch.stale():
                if not any(lis.active for lis in listeners.values()):
                    for lis in listeners.values():
                        lis.close()
                    return 0
                watch.draining("connections open")
            time.sleep(1)


if __name__ == "__main__":
    sys.exit(serve())
