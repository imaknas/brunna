"""Linux: an installed service reaches only its own proxy, as on macOS (docs/design/service-ecosystem.md, step 9).

Landlock limits connect by port, not address, and the obvious shape (an empty network namespace) needs an
unprivileged user namespace, which Ubuntu 24.04 refuses by default. So every connect of the service goes to a
supervisor through seccomp's user notification, and the supervisor makes it, to the proxy only:

  run(plan, port, argv, env)   the sandboxed-run process becomes the supervisor: no_new_privs, a Landlock ruleset that
                               handles only TCP bind (so the child's domain nests under its own, which is what lets it
                               read the child), a subreaper; then it forks. The child sets no_new_privs, installs the
                               one filter below with seccomp(2) and a listener, hands the listener over, closes every
                               descriptor but 0-2, applies the service's Landlock plan (TCP connect handled, only the
                               proxy's port allowed: a port-only backstop, never reached while the filter holds, since
                               every connect is the supervisor's) and execs. The parent serves notifications until the
                               last process under the filter has ended, then exits with the child's code; stopping it,
                               or the child ending, stops every process below it.
  exec_no_network(plan, argv, env)
                               no proxy for it (not running, or this machine can't supervise): the same filter with
                               connect refused outright, Landlock handling TCP connect with no port allowed; no
                               supervisor, plain exec.
  probe() → None | why         the shipped path end to end, once per boot and version of this file (cached in the
                               platform's state): a real connect through a test proxy, each refusal. Only where it
                               passes does the adapter declare service-egress-proxied; elsewhere services get no network.

The filter, on top of the project services' (no AF_UNIX socket, stream and seqpacket socket pairs only, no io_uring,
no foreign architecture or x32): socket() only AF_INET/AF_INET6, exactly SOCK_STREAM once the flags are masked, protocol
0 or TCP (no UDP, so no DNS: the proxy resolves); listen() refused; MSG_FASTOPEN refused on sendto, sendmsg and sendmmsg;
setsockopt of a source route refused (IP_OPTIONS on either family, IPV6_RTHDR, IPV6_2292RTHDR, IPV6_2292PKTOPTIONS), and
of an interface binding (SO_BINDTODEVICE, SO_BINDTOIFINDEX: the loopback route skipped, out by that interface);
seccomp() with a listener refused (other filters stay allowed: tools that sandbox themselves); connect → the supervisor.

The supervisor, a thread per notification up to 32: the caller's thread → its thread group (Tgid), pidfd_open, the
notification still valid, the address copied once (process_vm_readv, at most sockaddr_storage), valid again; only
127.0.0.1 at the proxy's port (AF_INET), or ::ffff:127.0.0.1 there on an AF_INET6 socket, the family the socket's;
then pidfd_getfd, the socket checked to be TCP, connected by the supervisor to its own copy of the address (bounded at
CONNECT_SECONDS whatever the socket's mode), and the result returned as the caller would have had it. Anything else
EACCES; it never lets the kernel go on with the caller's arguments. Measured (11-29) on Ubuntu 24.04's 6.8 and on
GitHub's runners: the design's "Measured before building".

What it can't help: a non-dumpable process (or one whose thread group leader has exited) can't be read: its connects
are refused (no network, never open). Before Landlock ABI 6 the service can signal the supervisor and kill it: its
connects then fail with ENOSYS and its own listener is refused. Standard library only.
"""
from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import json
import os
import pathlib
import platform
import select
import signal
import socket
import struct
import subprocess
import sys
import threading

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402

# per architecture: the audit arch and the syscalls the filter and the supervisor use
ARCH = {
    "x86_64": dict(audit=0xC000003E, socket=41, connect=42, sendto=44, sendmsg=46, listen=50, socketpair=53,
                   setsockopt=54, sendmmsg=307, seccomp=317, process_vm_readv=310, unshare=272, clone=56),
    "aarch64": dict(audit=0xC00000B7, socket=198, socketpair=199, listen=201, connect=203, sendto=206, setsockopt=208,
                    sendmsg=211, sendmmsg=269, seccomp=277, process_vm_readv=270, unshare=97, clone=220),
}
SYS_IO_URING_SETUP, SYS_PIDFD_OPEN, SYS_PIDFD_GETFD, SYS_CLONE3 = 425, 434, 438, 435
CLONE_NEWUSER = 0x10000000
PR_SET_NO_NEW_PRIVS, PR_SET_PDEATHSIG, PR_SET_CHILD_SUBREAPER, PR_SET_DUMPABLE = 38, 1, 36, 4
SECCOMP_SET_MODE_FILTER = 1
FLAG_NEW_LISTENER, FLAG_WAIT_KILLABLE_RECV = 1 << 3, 1 << 5
RET_ALLOW, RET_NOTIF, RET_ERRNO = 0x7FFF0000, 0x7FC00000, 0x00050000
NOTIF_RECV, NOTIF_SEND, NOTIF_ID_VALID = 0xC0502100, 0xC0182101, 0x40082102
X32_BIT = 0x40000000
AF_UNIX, AF_INET, AF_INET6 = 1, 2, 10
SOCK_STREAM, SOCK_SEQPACKET = 1, 5
SOCK_FLAGS = 0o4000 | 0o2000000   # SOCK_NONBLOCK | SOCK_CLOEXEC
IPPROTO_TCP = 6
MSG_FASTOPEN = 0x20000000
SO_DOMAIN, SO_PROTOCOL = 39, 38
SOCKADDR_MAX = 128
WORKERS = 32
CONNECT_SECONDS = 10
MAPPED_LOOPBACK = b"\0" * 10 + b"\xff\xff" + bytes([127, 0, 0, 1])

_libc = None


def libc():
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL(None, use_errno=True)
        _libc.syscall.restype = ctypes.c_long
    return _libc


def _err(what: str) -> OSError:
    e = ctypes.get_errno()
    return OSError(e, f"{what}: {os.strerror(e)}")


class _Data(ctypes.Structure):
    _fields_ = [("nr", ctypes.c_int), ("arch", ctypes.c_uint32), ("ip", ctypes.c_uint64),
                ("args", ctypes.c_uint64 * 6)]


class _Notif(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint64), ("pid", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("data", _Data)]


class _Resp(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint64), ("val", ctypes.c_int64), ("error", ctypes.c_int32),
                ("flags", ctypes.c_uint32)]


class _Iovec(ctypes.Structure):
    _fields_ = [("base", ctypes.c_void_p), ("len", ctypes.c_size_t)]


class _Fprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]


# ---------- the filter ----------

def assemble(rows: list) -> bytes:
    """BPF from rows (label?, code, jump-if-true label, jump-if-false label, k); labels resolved to offsets."""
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


def program(supervised: bool, connect_open: bool = False) -> bytes:
    """The installed service's one filter. supervised: connect goes to the listener; else it is refused, or with
    connect_open let through (a capability job that declares network: TCP out only, everything else as here). No user
    namespace is made inside (unshare or clone with CLONE_NEWUSER → EPERM; clone3, whose flags are behind a pointer,
    → ENOSYS, and the C library falls back to clone): in one it would hold every capability over a mount namespace of
    its own (landlock_mounts makes the job's namespace before this filter)."""
    s = ARCH[platform.machine()]
    LD, JEQ, JGE, JSET, RET, AND = 0x20, 0x15, 0x35, 0x45, 0x06, 0x54
    arg = (lambda i: 16 + 8 * i)   # the argument's low 32 bits (little endian)
    deny = RET_ERRNO | errno.EACCES
    rows = [
        (LD, None, None, 4), (JEQ, "nr", "deny", s["audit"]),
        ("nr", LD, None, None, 0),
        (JGE, "deny", None, X32_BIT),            # x32 on x86_64 (never reached on aarch64)
        (JEQ, "connect", None, s["connect"]),
        (JEQ, "socket", None, s["socket"]),
        (JEQ, "pair", None, s["socketpair"]),
        (JEQ, "deny", None, s["listen"]),
        (JEQ, "deny", None, SYS_IO_URING_SETUP),
        (JEQ, "userns", None, s["unshare"]),
        (JEQ, "userns", None, s["clone"]),
        (JEQ, "nosys", None, SYS_CLONE3),
        (JEQ, "flags3", None, s["sendto"]),
        (JEQ, "flags3", None, s["sendmmsg"]),
        (JEQ, "flags2", None, s["sendmsg"]),
        (JEQ, "sockopt", None, s["setsockopt"]),
        (JEQ, "seccomp", "allow", s["seccomp"]),
        ("socket", LD, None, None, arg(0)),
        (JEQ, "inet", None, AF_INET),
        (JEQ, "inet", "deny", AF_INET6),
        ("inet", LD, None, None, arg(1)),
        (AND, None, None, ~SOCK_FLAGS),
        (JEQ, None, "deny", SOCK_STREAM),
        (LD, None, None, arg(2)),
        (JEQ, "allow", None, 0),
        (JEQ, "allow", "deny", IPPROTO_TCP),
        ("pair", LD, None, None, arg(0)),
        (JEQ, None, "deny", AF_UNIX),
        (LD, None, None, arg(1)),
        (AND, None, None, ~SOCK_FLAGS),
        (JEQ, "allow", None, SOCK_STREAM),
        (JEQ, "allow", "deny", SOCK_SEQPACKET),
        ("flags3", LD, None, None, arg(3)),
        (JSET, "deny", "allow", MSG_FASTOPEN),
        ("flags2", LD, None, None, arg(2)),
        (JSET, "deny", "allow", MSG_FASTOPEN),
        ("sockopt", LD, None, None, arg(1)),     # level, then the option
        (JEQ, "ip", None, 0),
        (JEQ, "sol", None, 1),
        (JEQ, "ip6", "allow", 41),
        # a socket bound to an interface skips the loopback route: the supervisor's connect to 127.0.0.1 would leave
        # by that interface (review 11-29, as the source routes)
        ("sol", LD, None, None, arg(2)),
        (JEQ, "deny", None, 25),                 # SO_BINDTODEVICE
        (JEQ, "deny", "allow", 62),              # SO_BINDTOIFINDEX
        ("ip", LD, None, None, arg(2)),
        (JEQ, "deny", "allow", 4),               # IP_OPTIONS
        ("ip6", LD, None, None, arg(2)),
        (JEQ, "deny", None, 57),                 # IPV6_RTHDR
        (JEQ, "deny", None, 5),                  # IPV6_2292RTHDR
        (JEQ, "deny", "allow", 6),               # IPV6_2292PKTOPTIONS
        ("seccomp", LD, None, None, arg(1)),     # seccomp(op, flags, …)
        (JSET, "deny", "allow", FLAG_NEW_LISTENER),
        ("userns", LD, None, None, arg(0)),      # unshare's and clone's flags
        (JSET, "eperm", "allow", CLONE_NEWUSER),
        ("eperm", RET, None, None, RET_ERRNO | errno.EPERM),
        ("nosys", RET, None, None, RET_ERRNO | errno.ENOSYS),
        ("connect", RET, None, None, RET_NOTIF if supervised else RET_ALLOW if connect_open else deny),
        ("allow", RET, None, None, RET_ALLOW),
        ("deny", RET, None, None, deny),
    ]
    return assemble(rows)


def install(prog: bytes, flags: int) -> int:
    """seccomp(2) (prctl can't pass the listener flags); the listener's descriptor, or 0."""
    buf = ctypes.create_string_buffer(prog, len(prog))
    fp = _Fprog(len(prog) // 8, ctypes.cast(buf, ctypes.c_void_p))
    r = libc().syscall(ARCH[platform.machine()]["seccomp"], ctypes.c_uint(SECCOMP_SET_MODE_FILTER),
                       ctypes.c_uint(flags), ctypes.byref(fp))
    if r < 0:
        raise _err("seccomp")
    return int(r)


def _prctl(op: int, value: int, what: str) -> None:
    if libc().prctl(op, value, 0, 0, 0):
        raise _err(what)


# ---------- the supervisor ----------

def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _sockopt(fd: int, level: int, opt: int) -> int:
    v, n = ctypes.c_int(0), ctypes.c_uint(4)
    if libc().getsockopt(ctypes.c_int(fd), ctypes.c_int(level), ctypes.c_int(opt), ctypes.byref(v), ctypes.byref(n)):
        raise _err("getsockopt")
    return v.value


def allowed(raw: bytes, domain: int, port: int) -> bool:
    """The only addresses let through: the proxy's, in the socket's own family."""
    if len(raw) < 8:
        return False
    fam, = struct.unpack_from("=H", raw)
    p, = struct.unpack_from("!H", raw, 2)
    if fam != domain or p != port:
        return False
    if fam == AF_INET:
        return raw[4:8] == bytes([127, 0, 0, 1])
    if fam == AF_INET6:
        return len(raw) >= 24 and raw[8:24] == MAPPED_LOOPBACK
    return False


class Supervisor:
    def __init__(self, listener: int, port: int):
        self.fd, self.port = listener, port
        self.slots = threading.Semaphore(WORKERS)

    def _ioctl(self, req: int, arg) -> int:
        return libc().ioctl(ctypes.c_int(self.fd), ctypes.c_ulong(req), ctypes.byref(arg))

    def valid(self, nid: int) -> bool:
        return self._ioctl(NOTIF_ID_VALID, ctypes.c_uint64(nid)) == 0

    def reply(self, nid: int, error: int) -> None:
        self._ioctl(NOTIF_SEND, _Resp(nid, 0, -error if error else 0, 0))

    def handle(self, n: _Notif) -> None:
        try:
            self.reply(n.id, self.decide(n))
        except Exception:   # noqa: BLE001 — never let a worker die without an answer
            self.reply(n.id, errno.EACCES)
        finally:
            self.slots.release()

    def decide(self, n: _Notif) -> int:
        """The errno the caller gets (0: connected)."""
        nid = n.id
        tgid = next((int(x.split()[1]) for x in _read(f"/proc/{n.pid}/status").splitlines()
                     if x.startswith("Tgid:")), 0)
        if not tgid:
            return errno.EACCES
        pidfd = libc().syscall(SYS_PIDFD_OPEN, ctypes.c_int(tgid), ctypes.c_uint(0))
        if pidfd < 0:
            return errno.EACCES
        try:
            if not self.valid(nid):
                return errno.EACCES
            ln = int(n.data.args[2])
            if ln < 8 or ln > SOCKADDR_MAX:
                return errno.EACCES
            buf = ctypes.create_string_buffer(ln)
            local, remote = _Iovec(ctypes.cast(buf, ctypes.c_void_p), ln), _Iovec(n.data.args[1], ln)
            got = libc().syscall(ARCH[platform.machine()]["process_vm_readv"], ctypes.c_int(tgid), ctypes.byref(local),
                                 ctypes.c_ulong(1), ctypes.byref(remote), ctypes.c_ulong(1), ctypes.c_ulong(0))
            if got != ln or not self.valid(nid):   # valid again: the pid read could have been reused
                return errno.EACCES
            raw = buf.raw[:ln]
            target = int(n.data.args[0]) & 0xFFFFFFFF
            if target & 0x80000000:   # a negative int: the kernel's own connect would say EBADF
                return errno.EBADF
            fd = libc().syscall(SYS_PIDFD_GETFD, ctypes.c_int(pidfd), ctypes.c_int(target), ctypes.c_uint(0))
            if fd < 0:
                return errno.EACCES
            try:
                domain = _sockopt(fd, socket.SOL_SOCKET, SO_DOMAIN)
                if (_sockopt(fd, socket.SOL_SOCKET, socket.SO_TYPE) != SOCK_STREAM
                        or _sockopt(fd, socket.SOL_SOCKET, SO_PROTOCOL) != IPPROTO_TCP
                        or not allowed(raw, domain, self.port)):
                    return errno.EACCES
                e = self.connect(fd, raw)
            finally:
                os.close(fd)
            return e if self.valid(nid) else errno.EACCES
        finally:
            os.close(pidfd)

    @staticmethod
    def connect(fd: int, raw: bytes) -> int:
        """Connect the caller's socket to its own copy of the address, waiting at most CONNECT_SECONDS: a blocking
        socket is made non-blocking for the call (the caller is parked in connect meanwhile) and its O_NONBLOCK put
        back. Another thread of the service clearing O_NONBLOCK meanwhile makes the wait the kernel's own (about two
        minutes): it holds up only the service's own workers."""
        flags = fcntl.fcntl(fd, fcntl.F_GETFL)
        blocking = not flags & os.O_NONBLOCK
        if blocking:
            fcntl.fcntl(fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
        try:
            rc = libc().connect(ctypes.c_int(fd), ctypes.create_string_buffer(raw, len(raw)), ctypes.c_uint(len(raw)))
            e = ctypes.get_errno() if rc else 0
            if blocking and e == errno.EINPROGRESS:
                p = select.poll()
                p.register(fd, select.POLLOUT)
                e = _sockopt(fd, socket.SOL_SOCKET, socket.SO_ERROR) if p.poll(CONNECT_SECONDS * 1000) \
                    else errno.ETIMEDOUT
            return e
        finally:
            if blocking:
                fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) & ~os.O_NONBLOCK)

    def serve(self, done: threading.Event) -> None:
        """Until every filtered process is gone: the listener then hangs up, and a receive after that would block for
        good (measured), so it polls and stops on the hang-up. However it stops, the listener is closed: a connect
        then fails (ENOSYS) instead of waiting for an answer that never comes."""
        try:
            self._serve(done)
        finally:
            os.close(self.fd)

    def _serve(self, done: threading.Event) -> None:
        pl = select.poll()
        pl.register(self.fd, select.POLLIN)
        while not done.is_set():
            ev = dict(pl.poll(500)).get(self.fd, 0)
            if ev & (select.POLLHUP | select.POLLERR | select.POLLNVAL):
                return
            if not ev & select.POLLIN:
                continue
            n = _Notif()
            if self._ioctl(NOTIF_RECV, n):
                if ctypes.get_errno() in (errno.ENOENT, errno.EINTR):
                    continue   # the caller went away before it was read
                return
            self.slots.acquire()
            try:
                threading.Thread(target=self.handle, args=(n,), daemon=True).start()
            except RuntimeError:   # no thread to be had: refused, not left waiting
                self.slots.release()
                self.reply(n.id, errno.EACCES)


# ---------- running a service ----------

def _supervisor_ruleset() -> None:
    """A Landlock domain of the supervisor's own (the child's nests under it, which Landlock's ptrace rule needs for
    the reads): handling only TCP bind, with no rule. It limits no file and no connect: nested domains intersect, so
    anything more here would limit the service too, and the supervisor's own connect to the proxy must work."""
    import landlock
    attr = struct.pack("=QQ", 0, landlock.NET_BIND_TCP)
    fd = libc().syscall(landlock.SYS_CREATE_RULESET, ctypes.create_string_buffer(attr, len(attr)),
                        ctypes.c_size_t(len(attr)), ctypes.c_uint32(0))
    if fd < 0:
        raise _err("landlock_create_ruleset")
    try:
        if libc().syscall(landlock.SYS_RESTRICT_SELF, ctypes.c_int(fd), ctypes.c_uint32(0)):
            raise _err("landlock_restrict_self")
    finally:
        os.close(fd)


def _exec(argv: list[str], env: dict):
    try:
        os.execvpe(argv[0], argv, env)
    except OSError as e:
        os.write(2, f"sandboxed-run: {argv[0]}: {e.strerror}\n".encode())
        os._exit(127)


def exec_no_network(plan: dict, argv: list[str], env: dict):
    """No connect at all: the filter refuses it, Landlock handles TCP connect with no port allowed."""
    import landlock
    landlock.restrict({**plan, "connect": []}, seccomp=lambda: install(program(False), 0))
    os.closerange(3, _maxfd())
    _exec(argv, env)


def exec_tcp_out(plan: dict, argv: list[str], env: dict):
    """TCP out only (a capability job that declares network; bin/landlock-exec): the same filter with connect let
    through, so no listen (which would bind a port by itself, past Landlock's bind rule), no UDP, no unix-domain socket
    but a stream or seqpacket pair; Landlock handles TCP bind with no port allowed and leaves connect alone."""
    import landlock
    landlock.restrict(plan, seccomp=lambda: install(program(False, connect_open=True), 0))
    os.closerange(3, _maxfd())
    _exec(argv, env)


def _maxfd() -> int:
    n = os.sysconf("SC_OPEN_MAX")
    return n if n > 0 else 1 << 16


def run(plan: dict, port: int, argv: list[str], env: dict):
    """This process becomes the supervisor of argv under plan, its connects going only to 127.0.0.1:port; exits with
    the child's code once every process under the filter has ended. Raises OSError (nothing run) when it can't."""
    import landlock
    _prctl(PR_SET_NO_NEW_PRIVS, 1, "no_new_privs")
    _supervisor_ruleset()
    _prctl(PR_SET_CHILD_SUBREAPER, 1, "subreaper")
    mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    parent = os.getpid()
    pid = os.fork()
    if pid == 0:
        try:
            mine.close()
            _prctl(PR_SET_PDEATHSIG, signal.SIGKILL, "pdeathsig")   # the supervisor gone: so is the service
            if os.getppid() != parent:
                os._exit(70)
            def handover():
                lfd = install(program(True), FLAG_NEW_LISTENER | FLAG_WAIT_KILLABLE_RECV)
                socket.send_fds(theirs, [b"L"], [lfd])
                os.close(lfd)
                theirs.close()
            landlock.restrict({**plan, "connect": [port]}, seccomp=handover)
            os.closerange(3, _maxfd())
        except BaseException as e:   # noqa: BLE001
            os.write(2, f"sandboxed-run: the sandbox could not be applied ({e})\n".encode())
            os._exit(71)
        _exec(argv, env)
    theirs.close()
    try:
        _, fds, _, _ = socket.recv_fds(mine, 8, 1)
    except OSError:
        fds = []
    mine.close()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):   # stopping the service stops all of it, not just us
        signal.signal(sig, lambda s, _f: _signal_all(s))
    done = threading.Event()
    if fds:
        threading.Thread(target=Supervisor(fds[0], port).serve, args=(done,), daemon=True).start()
    code = 71
    while True:
        try:
            p, st = os.waitpid(-1, 0)
        except ChildProcessError:
            break
        if p == pid:   # the service has ended: what it left behind goes too (they are ours, as the subreaper)
            code = os.waitstatus_to_exitcode(st)
            _signal_all(signal.SIGTERM)
            threading.Timer(5, _signal_all, args=(signal.SIGKILL,)).start()
    done.set()
    os._exit(128 - code if code < 0 else code)


def _descendants(pid: int) -> list[int]:
    """Every process below pid (each thread's children, recursively); the supervisor is a subreaper, so an orphaned
    grandchild is still below it."""
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        try:
            tasks = os.listdir(f"/proc/{p}/task")
        except OSError:
            continue
        for t in tasks:
            for c in _read(f"/proc/{p}/task/{t}/children").split():
                if c.isdigit() and int(c) not in out:
                    out.append(int(c))
                    todo.append(int(c))
    return out


def _signal_all(sig: int) -> None:
    for p in _descendants(os.getpid()):
        try:
            os.kill(p, sig)
        except (ProcessLookupError, PermissionError):
            pass


# ---------- the probe ----------

PROBE_TIMEOUT = 30
TRANSIENT = "didn't finish in time"
_probed: dict = {}


def _key() -> str:
    """What the cached answer holds for: this boot, this kernel, this file."""
    here = pathlib.Path(__file__).resolve().parent
    src = hashlib.sha256(b"".join((here / f).read_bytes() for f in ("landlock_egress.py", "landlock.py"))).hexdigest()[:16]
    return f"{_read('/proc/sys/kernel/random/boot_id').strip()}/{platform.release()}/{src}"


def _cache() -> pathlib.Path:
    return hubconf.STATE / "isolation" / "egress-probe.json"


def probe() -> str | None:
    """None when the supervised path works here end to end; else why not (services then get no network)."""
    if "why" in _probed:
        return _probed["why"]
    key = _key()
    try:
        c = json.loads(_cache().read_text())
        if c.get("key") == key:
            _probed["why"] = c.get("why")
            return _probed["why"]
    except (OSError, ValueError, AttributeError):
        pass
    try:
        why = _probe()
    except Exception as e:   # noqa: BLE001 — a probe that can't run here is a no, never an error for its caller
        why = f"the connect supervisor's probe could not run ({e})"
    _probed["why"] = why
    if why and why.endswith(TRANSIENT):   # a slow machine at boot: asked again next time, not held for the boot
        return why
    try:
        f = _cache()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"key": key, "why": why}))
        tmp.replace(f)
    except OSError:
        pass
    return why


# what each attempt must get; a non-dumpable caller is refused (it can't be read) or, where the supervisor may read it
# anyway (root with CAP_SYS_PTRACE), served like any other: either way it reaches only the proxy
EXPECT = {"proxy": {"ok"}, "other": {"EACCES"}, "elsewhere": {"EACCES"}, "udp": {"EACCES"}, "sctp": {"EACCES"},
          "listen": {"EACCES"}, "dgram-pair": {"EACCES"}, "fastopen": {"EACCES"}, "source-route": {"EACCES"},
          "listener": {"EACCES"}, "non-dumpable": {"EACCES", "ok"}, "rthdr": {"EACCES"}, "fastopen-msg": {"EACCES"},
          "bind-device": {"EACCES"}}


def _probe() -> str | None:
    if platform.machine() not in ARCH:
        return f"the connect supervisor has no entry for {platform.machine()}"
    scope = _read("/proc/sys/kernel/yama/ptrace_scope").strip()
    if scope in ("2", "3"):
        return f"Yama's ptrace_scope is {scope}: the supervisor can't read a service's connect"
    if "user_notif" not in _read("/proc/sys/kernel/seccomp/actions_avail"):
        return "the kernel has no seccomp user notification"
    proxy, other = socket.create_server(("127.0.0.1", 0)), socket.create_server(("127.0.0.1", 0))
    accepted = {"proxy": 0, "other": 0}

    def count(s, k):
        s.settimeout(0.2)
        while not stop.is_set():
            try:
                c, _ = s.accept()
                accepted[k] += 1
                c.close()
            except OSError:
                continue
    stop = threading.Event()
    threads = [threading.Thread(target=count, args=(s, k), daemon=True) for s, k in ((proxy, "proxy"), (other, "other"))]
    for t in threads:
        t.start()
    pp, op = proxy.getsockname()[1], other.getsockname()[1]
    try:
        r = subprocess.run([sys.executable, "-I", __file__, "--probe", str(pp), str(op)], capture_output=True,
                           text=True, timeout=PROBE_TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "the connect supervisor's probe " + TRANSIENT
    finally:
        stop.set()
        for t in threads:
            t.join()
        proxy.close()
        other.close()
    try:
        got = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        tail = (r.stderr.strip().splitlines() or ["no output"])[-1]
        return f"the connect supervisor didn't run here ({tail})"
    wrong = [f"{k}: {got.get(k)}" for k, v in EXPECT.items() if got.get(k) not in v]
    if accepted["other"]:
        wrong.append("a connection reached another port")
    if not accepted["proxy"]:
        wrong.append("nothing reached the proxy")
    return f"the connect supervisor's probe failed ({'; '.join(wrong)})" if wrong else None


def _probe_plan() -> dict:
    """What the probe's child may read: the system's folders and this Python; writes nothing."""
    import landlock
    read = [pathlib.Path(s) for s in landlock.SERVICE_SYSTEM_READ if os.path.exists(s)]
    read += [pathlib.Path(os.path.realpath(p)) for p in {sys.prefix, sys.base_prefix, str(pathlib.Path(__file__).parent)}]
    return {"read": read, "write": [], "devices": [pathlib.Path(d) for d in landlock.DEVICES], "bind": []}


def _probe_child(pp: int, op: int) -> dict:
    """Inside: what each attempt gets (ok or the errno's name)."""
    def attempt(fn) -> str:
        try:
            fn()
            return "ok"
        except OSError as e:
            return errno.errorcode.get(e.errno, str(e.errno))

    def tcp(addr, fam=socket.AF_INET):
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(addr)

    def opt():
        with socket.socket() as s:
            s.setsockopt(0, 4, b"\x01\x01\x01\x01")

    def fastopen():
        with socket.socket() as s:
            s.sendto(b"x", MSG_FASTOPEN, ("127.0.0.1", pp))

    def listen():
        with socket.socket() as s:
            s.listen(1)

    def rthdr():
        with socket.socket(socket.AF_INET6) as s:
            s.setsockopt(41, 57, b"\0" * 8)

    def fastopen_msg():
        with socket.socket() as s:
            s.sendmsg([b"x"], [], MSG_FASTOPEN, ("127.0.0.1", pp))

    def bind_device():
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, 25, b"lo\0")

    def nondumpable() -> str:
        r, w = os.pipe()
        p = os.fork()
        if p == 0:
            libc().prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)
            os.write(w, attempt(lambda: tcp(("127.0.0.1", pp))).encode())
            os._exit(0)
        os.waitpid(p, 0)
        os.close(w)
        return os.read(r, 64).decode()
    return {"proxy": attempt(lambda: tcp(("127.0.0.1", pp))),
            "other": attempt(lambda: tcp(("127.0.0.1", op))),
            "elsewhere": attempt(lambda: tcp(("192.0.2.1", 443))),
            "udp": attempt(lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).close()),
            "sctp": attempt(lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM, 132).close()),
            "listen": attempt(listen),
            "dgram-pair": attempt(lambda: [s.close() for s in socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)]),
            "fastopen": attempt(fastopen),
            "source-route": attempt(opt),
            "rthdr": attempt(rthdr),
            "fastopen-msg": attempt(fastopen_msg),
            "bind-device": attempt(bind_device),
            "listener": attempt(lambda: install(assemble([(0x06, None, None, RET_NOTIF)]), FLAG_NEW_LISTENER)),
            "non-dumpable": nondumpable()}


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:   # the supervisor, as a service's (run() exits with the child's code)
        pp, op = int(sys.argv[2]), int(sys.argv[3])
        os.closerange(3, 1 << 16)
        try:
            run(_probe_plan(), pp, [sys.executable, "-I", __file__, "--probe-child", str(pp), str(op)],
                {"PATH": "/usr/bin:/bin"})
        except OSError as e:
            print(f"the supervisor could not start ({e.strerror or e})", file=sys.stderr)
            sys.exit(72)
    elif sys.argv[1:2] == ["--probe-child"]:
        print(json.dumps(_probe_child(int(sys.argv[2]), int(sys.argv[3]))))
    elif sys.argv[1:2] == ["--check"]:
        why = probe()
        print(why or "ok")
        sys.exit(1 if why else 0)
