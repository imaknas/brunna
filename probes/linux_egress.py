#!/usr/bin/env python3
"""Measurements for docs/design/service-ecosystem.md step 9 (Linux egress through a seccomp user-notification
supervisor), run on a real Ubuntu 24.04 (GitHub's runner) before anything is built. Not the shipped code: a prototype of
the design's path, small enough to read, that prints what each step does on this kernel.

  linux_egress.py run [--core-only]     everything: facts, the refusals, the supervisor's path, the tools through a proxy
  linux_egress.py facts                 kernel, Landlock ABI, Yama, AppArmor's user-namespace switch
Internal modes: servers, supervise, inside.

Standard library only; x86_64 and aarch64.
"""
from __future__ import annotations

import ctypes
import errno
import json
import os
import platform
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

ARCH = {   # audit arch and the syscalls this uses
    "x86_64": dict(audit=0xC000003E, socket=41, connect=42, sendto=44, sendmsg=46, listen=50, socketpair=53,
                   setsockopt=54, sendmmsg=307, seccomp=317, io_uring_setup=425, process_vm_readv=310),
    "aarch64": dict(audit=0xC00000B7, socket=198, socketpair=199, listen=201, connect=203, sendto=206, setsockopt=208,
                    sendmsg=211, sendmmsg=269, seccomp=277, io_uring_setup=425, process_vm_readv=270),
}
SYS = ARCH.get(platform.machine(), {})
SYS_PIDFD_OPEN, SYS_PIDFD_GETFD = 434, 438
SYS_LL_CREATE, SYS_LL_ADD, SYS_LL_RESTRICT = 444, 445, 446
LL_NET_BIND, LL_NET_CONNECT, LL_RULE_NET_PORT = 1, 2, 2
PR_SET_NO_NEW_PRIVS, PR_SET_CHILD_SUBREAPER, PR_SET_DUMPABLE = 38, 36, 4
SECCOMP_SET_MODE_FILTER = 1
FLAG_NEW_LISTENER, FLAG_WAIT_KILLABLE_RECV = 1 << 3, 1 << 5
RET_ALLOW, RET_NOTIF, RET_ERRNO = 0x7FFF0000, 0x7FC00000, 0x00050000
NOTIF_RECV, NOTIF_SEND, NOTIF_ID_VALID = 0xC0502100, 0xC0182101, 0x40082102
X32_BIT = 0x40000000
AF_UNIX, AF_INET, AF_INET6 = 1, 2, 10
SOCK_STREAM, SOCK_DGRAM, SOCK_RAW, SOCK_SEQPACKET = 1, 2, 3, 5
SOCK_FLAGS = 0o4000 | 0o2000000
IPPROTO_TCP, IPPROTO_SCTP = 6, 132
MSG_FASTOPEN = 0x20000000
SOURCE_ROUTES = [(0, 4), (41, 57), (41, 5), (41, 6)]   # IP_OPTIONS; IPV6_RTHDR, IPV6_2292RTHDR, IPV6_2292PKTOPTIONS

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long


class Data(ctypes.Structure):
    _fields_ = [("nr", ctypes.c_int), ("arch", ctypes.c_uint32), ("ip", ctypes.c_uint64),
                ("args", ctypes.c_uint64 * 6)]


class Notif(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint64), ("pid", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("data", Data)]


class Resp(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint64), ("val", ctypes.c_int64), ("error", ctypes.c_int32),
                ("flags", ctypes.c_uint32)]


class Iovec(ctypes.Structure):
    _fields_ = [("base", ctypes.c_void_p), ("len", ctypes.c_size_t)]


class Fprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]


def err(what: str) -> OSError:
    e = ctypes.get_errno()
    return OSError(e, f"{what}: {os.strerror(e)}")


def read(path: str) -> str | None:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def ll_abi() -> int:
    r = libc.syscall(SYS_LL_CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    return int(r) if r > 0 else 0


def facts() -> dict:
    tools = {}
    for t, a in [("python3", "--version"), ("node", "--version"), ("npm", "--version"), ("git", "--version"),
                 ("curl", "--version"), ("uv", "--version"), ("pip", "--version")]:
        p = shutil.which(t)
        tools[t] = subprocess.run([p, a], capture_output=True, text=True).stdout.splitlines()[0] if p else None
    return {"kernel": platform.release(), "machine": platform.machine(), "landlock_abi": ll_abi(),
            "os": (read("/etc/os-release") or "").split("PRETTY_NAME=")[-1].split("\n")[0],
            "yama_ptrace_scope": read("/proc/sys/kernel/yama/ptrace_scope"),
            "apparmor_restrict_unprivileged_userns": read("/proc/sys/kernel/apparmor_restrict_unprivileged_userns"),
            "seccomp_actions": read("/proc/sys/kernel/seccomp/actions_avail"),
            "lsm": read("/sys/kernel/security/lsm"), "in_container": os.path.exists("/.dockerenv"),
            "uid": os.getuid(), "tools": tools}


# --- the child's filter --------------------------------------------------------------------------------------------

def bpf(rows: list) -> bytes:
    """rows: (label?, code, jt label, jf label, k); labels resolved to offsets."""
    labels, plain = {}, []
    for i, r in enumerate(rows):
        if isinstance(r[0], str):
            labels[r[0]] = i
            r = r[1:]
        plain.append(r)
    out = b""
    for i, (code, jt, jf, k) in enumerate(plain):
        off = (lambda lab: 0 if lab is None else labels[lab] - (i + 1))
        out += struct.pack("=HBBI", code, off(jt), off(jf), k & 0xFFFFFFFF)
    return out


def child_filter() -> bytes:
    LD, JEQ, JGE, JSET, RET, AND = 0x20, 0x15, 0x35, 0x45, 0x06, 0x54
    arg = lambda i: 16 + 8 * i   # the low 32 bits (little endian)
    deny = RET_ERRNO | errno.EACCES
    s = SYS
    rows = [
        (LD, None, None, 4), (JEQ, "nr", "deny", s["audit"]),
        ("nr", LD, None, None, 0),
        (JGE, "deny", None, X32_BIT),
        (JEQ, "notify", None, s["connect"]),
        (JEQ, "socket", None, s["socket"]),
        (JEQ, "pair", None, s["socketpair"]),
        (JEQ, "deny", None, s["listen"]),
        (JEQ, "deny", None, s["io_uring_setup"]),
        (JEQ, "send3", None, s["sendto"]),
        (JEQ, "send3", None, s["sendmmsg"]),
        (JEQ, "send2", None, s["sendmsg"]),
        (JEQ, "sockopt", None, s["setsockopt"]),
        (JEQ, "seccomp", "allow", s["seccomp"]),
        # socket: AF_INET/AF_INET6, exactly SOCK_STREAM once the flags are masked, protocol 0 or TCP
        ("socket", LD, None, None, arg(0)),
        (JEQ, "inet", None, AF_INET),
        (JEQ, "inet", "deny", AF_INET6),
        ("inet", LD, None, None, arg(1)),
        (AND, None, None, ~SOCK_FLAGS),
        (JEQ, None, "deny", SOCK_STREAM),
        (LD, None, None, arg(2)),
        (JEQ, "allow", None, 0),
        (JEQ, "allow", "deny", IPPROTO_TCP),
        # socketpair: AF_UNIX stream or seqpacket
        ("pair", LD, None, None, arg(1)),
        (AND, None, None, ~SOCK_FLAGS),
        (JEQ, "allow", None, SOCK_STREAM),
        (JEQ, "allow", "deny", SOCK_SEQPACKET),
        ("send3", LD, None, None, arg(3)),
        (JSET, "deny", "allow", MSG_FASTOPEN),
        ("send2", LD, None, None, arg(2)),
        (JSET, "deny", "allow", MSG_FASTOPEN),
        # setsockopt(fd, level, optname): the source routes
        ("sockopt", LD, None, None, arg(1)),
        (JEQ, "lv_ip", None, 0),
        (JEQ, "lv_ip6", "allow", 41),
        ("lv_ip", LD, None, None, arg(2)),
        (JEQ, "deny", "allow", 4),
        ("lv_ip6", LD, None, None, arg(2)),
        (JEQ, "deny", None, 57), (JEQ, "deny", None, 5), (JEQ, "deny", "allow", 6),
        # seccomp(op, flags, …): no listener of its own
        ("seccomp", LD, None, None, arg(1)),
        (JSET, "deny", "allow", FLAG_NEW_LISTENER),
        ("notify", RET, None, None, RET_NOTIF),
        ("allow", RET, None, None, RET_ALLOW),
        ("deny", RET, None, None, deny),
    ]
    return bpf(rows)


def install(prog: bytes, flags: int) -> int:
    buf = ctypes.create_string_buffer(prog, len(prog))
    fp = Fprog(len(prog) // 8, ctypes.cast(buf, ctypes.c_void_p))
    r = libc.syscall(SYS["seccomp"], ctypes.c_uint(SECCOMP_SET_MODE_FILTER), ctypes.c_uint(flags), ctypes.byref(fp))
    if r < 0:
        raise err("seccomp")
    return int(r)


def landlock_net(connect_port: int | None) -> None:
    """A ruleset handling only TCP bind (the supervisor: connect_port None) or bind and connect, connect allowed only to
    connect_port (the child's second wall)."""
    handled = LL_NET_BIND | (LL_NET_CONNECT if connect_port else 0)
    attr = struct.pack("=QQ", 0, handled)
    fd = libc.syscall(SYS_LL_CREATE, ctypes.create_string_buffer(attr, len(attr)), ctypes.c_size_t(len(attr)),
                      ctypes.c_uint32(0))
    if fd < 0:
        raise err("landlock_create_ruleset")
    try:
        if connect_port:
            a = struct.pack("=QQ", LL_NET_CONNECT, connect_port)
            if libc.syscall(SYS_LL_ADD, ctypes.c_int(fd), ctypes.c_int(LL_RULE_NET_PORT),
                            ctypes.create_string_buffer(a, len(a)), ctypes.c_uint32(0)):
                raise err("landlock_add_rule")
        if libc.syscall(SYS_LL_RESTRICT, ctypes.c_int(fd), ctypes.c_uint32(0)):
            raise err("landlock_restrict_self")
    finally:
        os.close(fd)


def nnp() -> None:
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0):
        raise err("no_new_privs")


# --- the supervisor ------------------------------------------------------------------------------------------------

class Supervisor:
    def __init__(self, listener: int, port: int, events: list):
        self.fd, self.port, self.events = listener, port, events
        self.slots = threading.Semaphore(32)
        self.lock = threading.Lock()

    def valid(self, nid: int) -> bool:
        v = ctypes.c_uint64(nid)
        return libc.ioctl(self.fd, ctypes.c_ulong(NOTIF_ID_VALID), ctypes.byref(v)) == 0

    def reply(self, nid: int, error: int) -> None:
        r = Resp(nid, 0, -error if error else 0, 0)
        libc.ioctl(self.fd, ctypes.c_ulong(NOTIF_SEND), ctypes.byref(r))

    def note(self, **kw) -> None:
        with self.lock:
            self.events.append(kw)

    def allowed(self, raw: bytes) -> bool:
        if len(raw) < 2:
            return False
        fam = struct.unpack_from("=H", raw)[0]
        if fam == AF_INET and len(raw) >= 8:
            port, = struct.unpack_from("!H", raw, 2)
            return port == self.port and raw[4:8] == bytes([127, 0, 0, 1])
        if fam == AF_INET6 and len(raw) >= 24:
            port, = struct.unpack_from("!H", raw, 2)
            return port == self.port and raw[8:24] == b"\0" * 10 + b"\xff\xff" + bytes([127, 0, 0, 1])
        return False

    @staticmethod
    def describe(raw: bytes) -> str:
        if len(raw) < 2:
            return "short"
        fam = struct.unpack_from("=H", raw)[0]
        try:
            if fam == AF_INET and len(raw) >= 8:
                return f"{socket.inet_ntop(socket.AF_INET, raw[4:8])}:{struct.unpack_from('!H', raw, 2)[0]}"
            if fam == AF_INET6 and len(raw) >= 24:
                return f"[{socket.inet_ntop(socket.AF_INET6, raw[8:24])}]:{struct.unpack_from('!H', raw, 2)[0]}"
        except ValueError:
            pass
        return f"family {fam}"

    def handle(self, n: Notif) -> None:
        try:
            self._handle(n)
        finally:
            self.slots.release()

    def _handle(self, n: Notif) -> None:
        nid, tid = n.id, n.pid
        status = read(f"/proc/{tid}/status") or ""
        tgid = next((int(l.split()[1]) for l in status.splitlines() if l.startswith("Tgid:")), 0)
        if not tgid:
            self.note(step="tgid", tid=tid, ok=False)
            return self.reply(nid, errno.EACCES)
        pidfd = libc.syscall(SYS_PIDFD_OPEN, ctypes.c_int(tgid), ctypes.c_uint(0))
        if pidfd < 0:
            self.note(step="pidfd_open", errno=ctypes.get_errno())
            return self.reply(nid, errno.EACCES)
        try:
            if not self.valid(nid):
                return self.note(step="valid-1", ok=False)
            ln = min(int(n.data.args[2]), 128)
            buf = ctypes.create_string_buffer(ln)
            local, remote = Iovec(ctypes.cast(buf, ctypes.c_void_p), ln), Iovec(n.data.args[1], ln)
            got = libc.syscall(SYS["process_vm_readv"], ctypes.c_int(tgid), ctypes.byref(local), ctypes.c_ulong(1),
                               ctypes.byref(remote), ctypes.c_ulong(1), ctypes.c_ulong(0))
            if got != ln:
                self.note(step="process_vm_readv", errno=ctypes.get_errno(), got=got)
                return self.reply(nid, errno.EACCES)
            if not self.valid(nid):
                return self.note(step="valid-2", ok=False)
            raw = buf.raw[:ln]
            where = self.describe(raw)
            if not self.allowed(raw):
                self.note(step="refused", to=where)
                return self.reply(nid, errno.EACCES)
            fd = libc.syscall(SYS_PIDFD_GETFD, ctypes.c_int(pidfd), ctypes.c_int(int(n.data.args[0]) & 0xFFFFFFFF),
                              ctypes.c_uint(0))
            if fd < 0:
                self.note(step="pidfd_getfd", errno=ctypes.get_errno())
                return self.reply(nid, errno.EACCES)
            try:
                s = socket.socket(fileno=os.dup(fd))
                kinds = (s.getsockopt(socket.SOL_SOCKET, 39), s.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE),
                         s.getsockopt(socket.SOL_SOCKET, 38))
                s.close()
                if kinds[1] != SOCK_STREAM or kinds[2] != IPPROTO_TCP:
                    self.note(step="kind", kinds=kinds)
                    return self.reply(nid, errno.EACCES)
                rc = libc.connect(ctypes.c_int(fd), ctypes.create_string_buffer(raw, ln), ctypes.c_uint(ln))
                e = ctypes.get_errno() if rc else 0
            finally:
                os.close(fd)
            ok = self.valid(nid)
            self.note(step="connected", to=where, errno=e, still_valid=ok)
            self.reply(nid, e)
        finally:
            os.close(pidfd)

    def serve(self, done: threading.Event) -> None:
        # every filtered process gone: the listener reports POLLHUP, and a RECV then would block for good
        pl = select.poll()
        pl.register(self.fd, select.POLLIN)
        while not done.is_set():
            ev = dict(pl.poll(200)).get(self.fd, 0)
            if ev & (select.POLLHUP | select.POLLERR):
                self.note(step="listener hung up")
                return
            if not ev & select.POLLIN:
                continue
            n = Notif()
            if libc.ioctl(self.fd, ctypes.c_ulong(NOTIF_RECV), ctypes.byref(n)):
                e = ctypes.get_errno()
                if e in (errno.ENOENT, errno.EINTR):
                    continue
                self.note(step="recv", errno=e)
                return
            self.slots.acquire()
            threading.Thread(target=self.handle, args=(n,), daemon=True).start()


def supervise(port: int, events_path: str, argv: list[str], no_listener: bool) -> int:
    events: list = []
    try:
        nnp()
        landlock_net(None)
        if libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0):
            raise err("subreaper")
    except OSError as e:
        json.dump({"setup": f"supervisor: {e}"}, open(events_path, "w"))
        return 90
    mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    pid = os.fork()
    if pid == 0:
        try:
            mine.close()
            nnp()
            lfd = install(child_filter(), FLAG_NEW_LISTENER | FLAG_WAIT_KILLABLE_RECV)
            socket.send_fds(theirs, [b"L"], [lfd])
            os.close(lfd)
            theirs.close()
            landlock_net(port)
            os.closerange(3, 1 << 16)
            os.execvp(argv[0], argv)
        except BaseException as e:   # noqa: BLE001
            os.write(2, f"child setup: {e}\n".encode())
            os._exit(91)
    theirs.close()
    _, fds, _, _ = socket.recv_fds(mine, 8, 1)
    mine.close()
    if not fds:
        events.append({"setup": "no listener received"})
    done = threading.Event()
    status = {}

    def reap():
        while True:
            try:
                p, st = os.waitpid(-1, 0)
            except ChildProcessError:
                break
            if p == pid:
                status["rc"] = os.waitstatus_to_exitcode(st)
        done.set()
    threading.Thread(target=reap, daemon=True).start()
    if fds and no_listener:
        os.close(fds[0])
        events.append({"step": "listener closed on purpose"})
        done.wait()
    elif fds:
        Supervisor(fds[0], port, events).serve(done)
        done.wait(60)   # the hang-up can come before the last exit is reaped
    json.dump({"events": events}, open(events_path, "w"))
    return status.get("rc", 92)


# --- what runs inside ------------------------------------------------------------------------------------------------

def attempt(fn) -> str:
    try:
        r = fn()
        return "ok" if r is None else str(r)
    except OSError as e:
        return errno.errorcode.get(e.errno, str(e.errno)) if e.errno else str(e)


def raw_connect(fd: int, addr: bytes) -> None:
    if libc.connect(ctypes.c_int(fd), ctypes.create_string_buffer(addr, len(addr)), ctypes.c_uint(len(addr))):
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e))


def v4(port: int, ip=(127, 0, 0, 1)) -> bytes:
    return struct.pack("=H", AF_INET) + struct.pack("!H", port) + bytes(ip) + b"\0" * 8


def inside(port: int, other: int, no_listener: bool) -> None:
    out = {}

    def tcp(addr, fam=socket.AF_INET):
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            s.settimeout(10)
            s.connect(addr)

    if no_listener:
        out["connect to the proxy, supervisor gone"] = attempt(lambda: tcp(("127.0.0.1", port)))
        out["seccomp NEW_LISTENER, supervisor gone"] = attempt(lambda: install(bpf([(0x06, None, None, RET_NOTIF)]),
                                                                              FLAG_NEW_LISTENER))
        print(json.dumps(out))
        return
    out["connect 127.0.0.1:proxy"] = attempt(lambda: tcp(("127.0.0.1", port)))

    def nonblocking():
        s = socket.socket()
        s.setblocking(False)
        r = s.connect_ex(("127.0.0.1", port))
        select.select([], [s], [], 10)
        e = s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        s.close()
        return f"{errno.errorcode.get(r, r)} then SO_ERROR {e}"
    out["non-blocking connect to the proxy"] = attempt(nonblocking)
    out["connect [::ffff:127.0.0.1]:proxy"] = attempt(lambda: tcp(("::ffff:127.0.0.1", port), socket.AF_INET6))
    out["connect [::1]:proxy"] = attempt(lambda: tcp(("::1", port), socket.AF_INET6))
    out["connect 127.0.0.1:other port"] = attempt(lambda: tcp(("127.0.0.1", other)))
    out["connect 1.1.1.1:443"] = attempt(lambda: tcp(("1.1.1.1", 443)))

    def unspec():
        s = socket.socket()
        try:
            raw_connect(s.fileno(), struct.pack("=H", 0) + b"\0" * 14)
        finally:
            s.close()
    out["connect AF_UNSPEC"] = attempt(unspec)
    out["socket UDP"] = attempt(lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).close())
    out["socket UDP v6"] = attempt(lambda: socket.socket(socket.AF_INET6, socket.SOCK_DGRAM).close())
    out["socket SCTP"] = attempt(lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM, IPPROTO_SCTP).close())
    out["socket MPTCP"] = attempt(lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM, 262).close())
    out["socket raw"] = attempt(lambda: socket.socket(socket.AF_INET, socket.SOCK_RAW, 1).close())
    out["socket AF_UNIX"] = attempt(lambda: socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).close())
    out["socket AF_NETLINK"] = attempt(lambda: socket.socket(16, socket.SOCK_RAW, 0).close())
    out["socketpair stream"] = attempt(lambda: [s.close() for s in socket.socketpair()] and None)
    out["socketpair dgram"] = attempt(lambda: [s.close() for s in socket.socketpair(socket.AF_UNIX,
                                                                                    socket.SOCK_DGRAM)] and None)

    def listen():
        with socket.socket() as s:
            s.listen(1)
    out["listen without bind"] = attempt(listen)

    def fastopen(call):
        with socket.socket() as s:
            if call == "sendto":
                s.sendto(b"x", MSG_FASTOPEN, ("127.0.0.1", port))
            else:
                s.sendmsg([b"x"], [], MSG_FASTOPEN, ("127.0.0.1", port))
    out["sendto MSG_FASTOPEN"] = attempt(lambda: fastopen("sendto"))
    out["sendmsg MSG_FASTOPEN"] = attempt(lambda: fastopen("sendmsg"))

    def route(level, opt, fam):
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            s.setsockopt(level, opt, b"\x01\x01\x01\x01" if opt == 4 else b"\0" * 8)
    out["setsockopt IP_OPTIONS"] = attempt(lambda: route(0, 4, socket.AF_INET))
    out["setsockopt IP_OPTIONS on v6"] = attempt(lambda: route(0, 4, socket.AF_INET6))
    out["setsockopt IPV6_RTHDR"] = attempt(lambda: route(41, 57, socket.AF_INET6))
    out["setsockopt TCP_NODELAY (allowed)"] = attempt(lambda: socket.socket().setsockopt(6, 1, 1))

    # a second thread rewriting the address during the check: it must never reach the other port
    def race():
        buf = ctypes.create_string_buffer(v4(port), 16)
        stop = threading.Event()

        def flip():
            a, b = struct.pack("!H", port), struct.pack("!H", other)
            while not stop.is_set():
                ctypes.memmove(ctypes.addressof(buf) + 2, b, 2)
                ctypes.memmove(ctypes.addressof(buf) + 2, a, 2)
        t = threading.Thread(target=flip, daemon=True)
        t.start()
        res = {}
        for _ in range(300):
            s = socket.socket()
            r = libc.connect(ctypes.c_int(s.fileno()), buf, ctypes.c_uint(16))
            e = "ok" if r == 0 else errno.errorcode.get(ctypes.get_errno(), "?")
            if r == 0:
                e += ":" + str(s.getpeername()[1] == port and "proxy" or "OTHER")
            res[e] = res.get(e, 0) + 1
            s.close()
        stop.set()
        return json.dumps(res)
    out["address rewritten during the check (300 tries)"] = attempt(race)

    def grandchild():
        r, w = os.pipe()
        p = os.fork()
        if p == 0:
            if os.fork() == 0:
                os.close(r)
                time.sleep(0.5)   # its parent has exited: reparented to the subreaper
                os.write(w, attempt(lambda: tcp(("127.0.0.1", port))).encode())
                os._exit(0)
            os._exit(0)
        os.waitpid(p, 0)
        os.close(w)
        return os.read(r, 100).decode() or "nothing"
    out["double-forked grandchild to the proxy"] = attempt(grandchild)

    def nondumpable():
        r, w = os.pipe()
        p = os.fork()
        if p == 0:
            libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)
            os.write(w, attempt(lambda: tcp(("127.0.0.1", port))).encode())
            os._exit(0)
        os.waitpid(p, 0)
        os.close(w)
        return os.read(r, 100).decode()
    out["non-dumpable caller to the proxy"] = attempt(nondumpable)
    out["seccomp NEW_LISTENER"] = attempt(lambda: install(bpf([(0x06, None, None, RET_NOTIF)]), FLAG_NEW_LISTENER))
    out["seccomp filter without a listener (a self-sandboxing tool)"] = attempt(
        lambda: install(bpf([(0x06, None, None, RET_ALLOW)]), 0) and None)
    out["connect to the proxy after that"] = attempt(lambda: tcp(("127.0.0.1", port)))
    print(json.dumps(out))


# --- a CONNECT proxy and a server on another port, outside the sandbox ----------------------------------------------

def servers(port: int, other: int, log: str) -> None:
    lock = threading.Lock()

    def note(**kw):
        with lock, open(log, "a") as f:
            f.write(json.dumps(kw) + "\n")

    def pipe(a, b):
        try:
            while d := a.recv(65536):
                b.sendall(d)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def client(c):
        c.settimeout(60)
        try:
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 65536:
                d = c.recv(4096)
                if not d:
                    return note(proxy="closed before a request")
                head += d
            line, *rest = head.split(b"\r\n")
            parts = line.decode(errors="replace").split()
            auth = any(h.lower().startswith(b"proxy-authorization:") for h in rest)
            if len(parts) < 2 or parts[0] != "CONNECT":
                note(proxy="not CONNECT", line=line.decode(errors="replace")[:200], auth=auth)
                return c.sendall(b"HTTP/1.1 405 only CONNECT\r\nContent-Length: 0\r\n\r\n")
            host, _, p = parts[1].rpartition(":")
            note(proxy="CONNECT", target=parts[1], auth=auth)
            up = socket.create_connection((host.strip("[]"), int(p)), timeout=30)
            c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            c.settimeout(None)
            up.settimeout(None)
            threading.Thread(target=pipe, args=(up, c), daemon=True).start()
            pipe(c, up)
        except OSError as e:
            note(proxy="error", error=str(e))
        finally:
            c.close()

    def accept(srv, fn):
        while True:
            c, _ = srv.accept()
            threading.Thread(target=fn, args=(c,), daemon=True).start()

    def other_conn(c):
        note(other="accepted")
        c.close()
    ps, os_ = socket.create_server(("127.0.0.1", port)), socket.create_server(("127.0.0.1", other))
    threading.Thread(target=accept, args=(os_, other_conn), daemon=True).start()
    accept(ps, client)


# --- the run -------------------------------------------------------------------------------------------------------

TOOLS = [
    ("curl", "curl -sS -o /dev/null -w '%{http_code}' https://pypi.org/simple/six/"),
    ("python urllib", "python3 -c \"import urllib.request as u; print(u.urlopen('https://pypi.org/simple/six/').status)\""),
    ("node fetch", "node -e \"fetch('https://registry.npmjs.org/left-pad').then(r=>console.log(r.status))\""),
    ("node https.get", "node -e \"require('https').get('https://registry.npmjs.org/left-pad',r=>console.log(r.statusCode))\""),
    ("npm view", "npm view left-pad version"),
    ("git ls-remote", "git ls-remote https://github.com/git/git HEAD"),
    ("pip download", "python3 -m pip download --no-deps --no-cache-dir -q -d \"$TMPDIR/pip\" six"),
    ("uv pip install", "uv pip install --no-cache --target \"$TMPDIR/uvt\" six"),
    ("uv python install", "uv python install 3.12 --install-dir \"$TMPDIR/uvpy\""),
]


def run(core_only: bool) -> int:
    me = os.path.abspath(__file__)
    work = tempfile.mkdtemp(prefix="egress-")
    port, other = free_port(), free_port()
    log = os.path.join(work, "servers.jsonl")
    srv = subprocess.Popen([sys.executable, me, "servers", str(port), str(other), log])
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            break
        except OSError:
            time.sleep(0.1)
    report = {"facts": facts()}
    open(log, "w").close()

    def scenario(argv, env=None, no_listener=False, timeout=180):
        ev = os.path.join(work, f"ev-{time.monotonic_ns()}.json")
        cmd = [sys.executable, me, "supervise", str(port), ev, *(["--no-listener"] if no_listener else []), "--", *argv]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            outp, errp = p.communicate(timeout=timeout)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            rc = {"timeout": procs()}
            p.kill()
            outp, errp = p.communicate()
        try:
            events = json.load(open(ev))
        except (OSError, ValueError):
            events = {}
        return {"rc": rc, "stdout": outp[-3000:], "stderr": errp[-3000:], **events}

    core = scenario([sys.executable, me, "inside", str(port), str(other)], timeout=60)
    try:
        core["results"] = json.loads(core["stdout"].strip().splitlines()[-1])
    except (ValueError, IndexError):
        pass
    report["core"] = core
    gone = scenario([sys.executable, me, "inside", str(port), str(other), "--no-listener"], no_listener=True)
    try:
        gone["results"] = json.loads(gone["stdout"].strip().splitlines()[-1])
    except (ValueError, IndexError):
        pass
    report["supervisor gone"] = gone
    lines = [json.loads(l) for l in open(log)] if os.path.exists(log) else []
    report["other port accepted"] = sum(1 for l in lines if l.get("other"))
    if not core_only:
        url = f"http://svc:token@127.0.0.1:{port}"
        tools = {}
        for name, cmd in TOOLS:
            if not shutil.which(cmd.split()[0]):
                tools[name] = {"skipped": "not installed"}
                continue
            tmp = tempfile.mkdtemp(dir=work)
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "TMPDIR": tmp, "LANG": "C.UTF-8",
                   "NO_PROXY": "", "no_proxy": "", "NODE_USE_ENV_PROXY": "1", "npm_config_cache": f"{tmp}/npm",
                   "UV_CACHE_DIR": f"{tmp}/uv", "XDG_CACHE_HOME": f"{tmp}/cache"}
            for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
                env[k] = env[k.lower()] = url
            open(log, "w").close()
            r = scenario(["sh", "-c", cmd], env=env, timeout=240)
            r["proxy"] = [json.loads(l) for l in open(log)]
            tools[name] = r
        report["tools"] = tools
    srv.kill()
    print(json.dumps(report, indent=1))
    return 0


def procs() -> list[str]:
    """What still runs (a timeout's evidence): pid, ppid, state, the syscall it waits in, its command."""
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        st = read(f"/proc/{d}/stat") or ""
        cmd = (read(f"/proc/{d}/cmdline") or "").replace("\0", " ")[:150]
        f = st.rsplit(")", 1)[-1].split()
        out.append(f"{d} ppid={f[1] if len(f) > 1 else '?'} {f[0] if f else '?'} sys={(read(f'/proc/{d}/syscall') or '?').split()[0]} "
                   f"wchan={read(f'/proc/{d}/wchan')} {cmd}")
    return out


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main(a: list[str]) -> int:
    if not a or a[0] == "facts":
        print(json.dumps(facts(), indent=1))
        return 0
    if a[0] == "run":
        return run("--core-only" in a)
    if a[0] == "servers":
        servers(int(a[1]), int(a[2]), a[3])
        return 0
    if a[0] == "supervise":
        no = "--no-listener" in a
        argv = a[a.index("--") + 1:]
        return supervise(int(a[1]), a[2], argv, no)
    if a[0] == "inside":
        inside(int(a[1]), int(a[2]), "--no-listener" in a)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
