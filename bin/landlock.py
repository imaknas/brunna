"""The Linux backend for a sandboxed project's own services and command jobs (bin/sandboxed-run, through
isolation.py): neutral policy (policy.py) → Landlock rules + a small seccomp filter, applied to the sandboxed-run
process itself right before it execs the command (inherited by every child, can't be undone). Unprivileged, standard
library only (ctypes); no bubblewrap. Before them, the process enters a user and mount namespace of its own where what
its project's sessions load settings and hooks from is bound read-only (landlock_mounts.py; refused where that can't
be made). Design and what was measured: docs/design/capabilities.md, "10-31 (Linux)" and "12-04: the protected files
on Linux".

Why Landlock and not the unit's own sandboxing or bubblewrap (measured 10-31, Ubuntu kernel 6.8 with
kernel.apparmor_restrict_unprivileged_userns=1, the Ubuntu 24.04 default): unprivileged user namespaces are refused,
so bubblewrap can't start, and a systemd *user* unit silently drops every mount-namespace directive (ProtectSystem,
ProtectHome, ReadWritePaths, InaccessiblePaths, PrivateTmp, PrivateUsers: "Failed to set up namespace, assuming
containerized execution and ignoring") as well as SocketBindAllow/Deny and IPAddressAllow/Deny (no BPF for a user
manager) and starts the service anyway. Landlock needs neither and works the same for services and scheduler jobs.

What it enforces:
  write    only its own runtime/workspace, policy.write (allow_write), the temp areas and a few devices; not the bus
           (its letters go through its outbox: docs/design/bus-sender.md)
  read     everything except: workspace_root and services_root (own folders allowed again), other projects, platform
           state (.state, policy.platform_state: .logs, the data and evals dirs) and the bus directory, policy.deny_read (the memory copies' raw notes, the platform's secrets),
           credentials (directories and files). Landlock only allows, it
           can't carve a hole in an allowed tree, so a denied path is cut out by allowing its siblings at every level
           instead (the walk below); anything created later next to a denied path is not readable (fail closed)
  network  bind: only expose.local_port (TCP; Landlock ABI ≥ 4 = kernel 6.7); a project's own services' outbound open,
           like macOS (an installed service's goes only to its own proxy: landlock_egress.py) (no domain
           filtering without a network namespace + proxy, which needs user namespaces)
  other    unix-domain sockets can't be created (seccomp: socket(AF_UNIX) → EACCES; a stream or seqpacket socketpair still
           works, a datagram one doesn't: it could sendto any local datagram socket by path or abstract name), which
           keeps it off the user's D-Bus and systemd's private socket (otherwise `systemd-run --user` would start an
           unsandboxed program; Landlock on 6.8 doesn't cover connecting to a pathname socket); io_uring is refused (it
           can create sockets without socket()); no_new_privs (setuid/setgid programs such as crontab gain nothing);
           ptrace and /proc/<pid>/environ of processes outside the sandbox are refused by Landlock itself (measured);
           signals to other processes and abstract unix sockets are scoped only with ABI ≥ 6 (kernel 6.12)
  mounts   none: a landlocked process can't change the file-system topology at all (mount, umount, pivot_root are
           refused by Landlock itself, every ABI); a setuid helper (fusermount3, mount's `user` entries) gains nothing
           under no_new_privs; udisks, gvfs and systemd-mount are reached over D-Bus, a unix socket (refused); a mount
           in a user namespace of its own is seen only inside it (docs/design/capabilities.md, "11-15: no mounts")
  locked   policy.protect_roots and policy.protect (what the project's sessions load settings and hooks from), inside
           its own writable folder: Landlock can only allow, and a write right on a folder covers everything under it,
           so they are bound read-only in a mount namespace of the process's own (landlock_mounts.py): each runtime's
           own folder in the workspace whole (made when missing; its writable entries read-write again) and in each
           checkout in those, and each other protected name present at the workspace and in those checkouts
           (runtime-folders-locked, declared only where landlock_mounts.probe() made one). A policy that has them is
           refused where it can't be made (isolation.NEEDS), never run with them writable
Can't enforce (the adapter's limits): a protected name made later where nothing was (outside the runtime folders), or
deeper than the workspace and its checkouts (a bind needs something there; Seatbelt denies those by name, so this
doesn't declare runtime-files-locked; there the platform's renderer removes hooks it didn't write), the listening
address (a service may bind 0.0.0.0:<its port>; macOS accepts only localhost), UDP binds, the network allowlist
(policy.network), signals to the owner's other processes below ABI 6.
policy.git_fence (no .git or HEAD anywhere it may write: the same limit, a name inside a writable tree can't be denied),
so it doesn't declare git-dirs-fenced, and a project whose git goes through the platform has its services and jobs
refused here (isolation.unmet), never run unfenced (docs/design/git-broker.md, "Linux").

  can_sandbox() → None | why not       guarantees() → set[str]       plan(pol, dirs, port) → {read, write, bind}
  exec_service(pol, dirs, port, argv, entry)
  cap_plan(pol, spec), cap_render, cap_argv, load_plan, job_tmpdir
                                       the capability runner's jobs: written by cap-runner, applied by bin/landlock-exec
                                       (docs/design/capabilities.md, "12-04: the runner on Linux")
"""
from __future__ import annotations

import ctypes
import glob
import os
import pathlib
import platform
import stat
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import landlock_mounts  # noqa: E402

# syscalls (the same numbers on every architecture: added after the unified table)
SYS_CREATE_RULESET, SYS_ADD_RULE, SYS_RESTRICT_SELF = 444, 445, 446
SYS_IO_URING_SETUP = 425
CREATE_RULESET_VERSION = 1
RULE_PATH_BENEATH, RULE_NET_PORT = 1, 2

FS = {"execute": 1 << 0, "write_file": 1 << 1, "read_file": 1 << 2, "read_dir": 1 << 3, "remove_dir": 1 << 4,
      "remove_file": 1 << 5, "make_char": 1 << 6, "make_dir": 1 << 7, "make_reg": 1 << 8, "make_sock": 1 << 9,
      "make_fifo": 1 << 10, "make_block": 1 << 11, "make_sym": 1 << 12, "refer": 1 << 13, "truncate": 1 << 14,
      "ioctl_dev": 1 << 15}
FS_BY_ABI = {1: (1 << 13) - 1, 2: (1 << 14) - 1, 3: (1 << 15) - 1, 5: (1 << 16) - 1}   # 4 adds net only, 6 scopes
NET_BIND_TCP, NET_CONNECT_TCP = 1, 2
SCOPE_ABSTRACT_UNIX, SCOPE_SIGNAL = 1, 2
FILE_ONLY = FS["execute"] | FS["write_file"] | FS["read_file"] | FS["truncate"] | FS["ioctl_dev"]
READ = FS["execute"] | FS["read_file"] | FS["read_dir"]
MIN_ABI = 4   # TCP bind rules
SIGNAL_ABI = 6   # signals and abstract unix sockets scoped to the sandbox

TMP = ["/tmp", "/var/tmp", "/dev/shm"]
DEVICES = ["/dev/null", "/dev/zero", "/dev/random", "/dev/urandom", "/dev/tty", "/dev/full"]

# seccomp: per architecture (audit arch, socket's number)
PR_SET_NO_NEW_PRIVS, PR_SET_SECCOMP, SECCOMP_MODE_FILTER = 38, 22, 2
PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL = 47, 4
# audit arch, socket, socketpair, unshare, clone
ARCH = {"x86_64": (0xC000003E, 41, 53, 272, 56), "aarch64": (0xC00000B7, 198, 199, 97, 220)}
SYS_CLONE3 = 435   # unified table
CLONE_NEWUSER = 0x10000000
EPERM, ENOSYS = 1, 38
X32_BIT = 0x40000000
AF_UNIX = 1
SOCK_STREAM, SOCK_SEQPACKET = 1, 5
SOCK_FLAGS = 0o4000 | 0o2000000   # SOCK_NONBLOCK | SOCK_CLOEXEC, masked off socketpair's type
EACCES = 13

_libc = None


def libc():
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL(None, use_errno=True)
        _libc.syscall.restype = ctypes.c_long
    return _libc


def abi() -> int:
    """The kernel's Landlock ABI version; 0 = none (not Linux, compiled out, or disabled at boot)."""
    if not sys.platform.startswith("linux"):
        return 0
    r = libc().syscall(SYS_CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(CREATE_RULESET_VERSION))
    return int(r) if r > 0 else 0


def can_sandbox() -> str | None:
    """None when services and jobs can run under these rules here; otherwise why not (the caller refuses)."""
    if not sys.platform.startswith("linux"):
        return f"Landlock is Linux only ({sys.platform})"
    if platform.machine() not in ARCH:
        return f"the seccomp filter has no entry for {platform.machine()}"
    v = abi()
    if v < MIN_ABI:
        return (f"the kernel's Landlock ABI is {v or 'missing'}, ports need ≥ {MIN_ABI} (Linux 6.7, and landlock in "
                "the lsm= boot list)")
    return None


def confined_now(marked: bool = False) -> bool:
    """isolation.py's backend interface: whether this process runs under this adapter's rules, as far as the kernel
    shows it: no_new_privs and a seccomp filter, both of which sandboxed-run sets before it execs (Landlock itself
    can't be queried). Flatpak, bubblewrap and hardened systemd units show the same, so it counts only when the process
    was also started through sandboxed-run (marked); isolation.confined_now then probes the reads too. Landlock stacks,
    so a "no" only nests a second sandbox."""
    if not marked:
        return False
    try:
        status = pathlib.Path("/proc/self/status").read_text()
    except OSError:
        return False
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    return fields.get("NoNewPrivs", "").strip() == "1" and fields.get("Seccomp", "").strip() == "2"


def guarantees() -> set[str]:
    """isolation.py's backend interface: what plan + the seccomp filter enforce on this kernel (capabilities.md,
    "What each OS enforces"); not the listening address, so not localhost-inbound-only."""
    return {"own-writes-only", "isolated-reads", "declared-port-only", "unix-sockets-blocked", "no-mounts",
            *(["signals-blocked"] if abi() >= SIGNAL_ABI else []),
            # where a namespace can be made, or nested in one of the platform's sandboxes, which holds the binds
            # already (landlock_mounts.enter then checks they are there, held, and refuses the run otherwise)
            *(["runtime-folders-locked"] if landlock_mounts.inherited() or landlock_mounts.probe() is None else [])}


def lock_snapshot(pol: dict, prepare: bool = False) -> dict:
    """isolation.py's backend interface (optional): what a service's binds would hold, by identity
    (landlock_mounts.snapshot), recorded when it starts (prepare: its folders made first, as the binds will find
    them) and compared by render-services (which makes nothing)."""
    sp = landlock_mounts.spec(pol)
    if prepare and sp and os.path.isdir(sp["workspace"]):
        landlock_mounts.prepare(sp)
    return landlock_mounts.snapshot(sp)


def lock_problems(pol: dict) -> list[str]:
    """isolation.py's backend interface (optional): what keeps the binds from being made (landlock_mounts.planted)."""
    return landlock_mounts.planted(landlock_mounts.spec(pol))


def guarantee_problem(g: str) -> str | None:
    """isolation.py's backend interface (optional): why a guarantee this adapter can give isn't given on this machine,
    with what to do."""
    return landlock_mounts.problem() if g == "runtime-folders-locked" else None


def egress_proxied() -> bool:
    """service-egress-proxied, established lazily (isolation.egress_proxied): only the installed services' paths ask,
    so a project's services and jobs never wait on the connect supervisor's probe."""
    import landlock_egress
    return sys.platform.startswith("linux") and landlock_egress.probe() is None


def egress_problem() -> str | None:
    """Why an installed service gets no network on this machine (the supervisor's probe failed), else None."""
    import landlock_egress
    return landlock_egress.probe()


def fs_handled(v: int) -> int:
    return FS_BY_ABI[max(k for k in FS_BY_ABI if k <= v)]


# ---------- the plan: pure path computation, testable anywhere ----------

def _under(p: pathlib.Path, root: pathlib.Path) -> bool:
    return p == root or root in p.parents


def denied(pol: dict) -> list[pathlib.Path]:
    """Every path the service may not read (resolved), globs expanded now; paths that don't exist yet still count: their
    parents are walked instead of allowed whole, so they stay unreadable if created later."""
    # .state in its own fixed list as well as the policy's platform_state (.logs, the data and evals dirs): a plan built
    # from any policy still denies it
    out = [hubconf.p("workspace_root"), hubconf.p("services_root"), *pol["other_projects"], *pol["credentials"],
           *pol["credential_files"], hubconf.STATE, hubconf.BUS_DIR, *(pol.get("platform_state") or [])]
    for p in pol["deny_read"]:
        # a glob: what matches now, plus the pattern itself, so the folder holding the matches is walked rather than
        # allowed whole even while nothing matches (a later match stays unreadable)
        out += [p, *glob.glob(str(p))]
    return sorted({pathlib.Path(os.path.realpath(x)) for x in out if x})


def read_roots(deny: list[pathlib.Path], root: pathlib.Path = pathlib.Path("/")) -> list[pathlib.Path]:
    """The complement of `deny` under `root` as a list of paths to allow whole: a path with no denied path inside it is
    allowed; one that is denied is skipped; one with something denied inside is walked into (its entries, not itself).
    A symlink is allowed only if what it points to is allowed on the same terms (Landlock follows it)."""
    out: list[pathlib.Path] = []

    def ok_target(p: pathlib.Path) -> bool:
        t = pathlib.Path(os.path.realpath(p))
        return not any(_under(t, d) or _under(d, t) for d in deny)

    def walk(p: pathlib.Path):
        if any(_under(p, d) for d in deny):
            return
        if not any(_under(d, p) for d in deny):
            if not p.is_symlink() or ok_target(p):
                out.append(p)
            return
        if p.is_symlink() or not p.is_dir():
            return
        try:
            entries = sorted(p.iterdir())
        except OSError:
            return
        for e in entries:
            walk(e)

    walk(root)
    return out


def refuse_link_roots(roots) -> None:
    """A writable root that is a link the sandbox could have made itself (its entry inside one of the roots or the temp
    area) is refused with OSError, and nothing is run: the allow would name what the link points to, so a process that
    put a link where a root was would be given that target. A link the owner made elsewhere (a folder named through
    an alias) is followed as before; folders above a root may be links (/var, /tmp)."""
    import errno
    import os
    roots = [pathlib.Path(r) for r in roots]
    areas = [pathlib.Path(os.path.realpath(a)) for a in [*roots, *TMP]]
    for r in roots:
        if not os.path.islink(r):
            continue
        where = pathlib.Path(os.path.realpath(r.parent))
        if any(where == a or where.is_relative_to(a) for a in areas):
            raise OSError(errno.ELOOP, f"a writable folder of the sandbox is a link it could have made itself: {r} "
                                       f"-> {os.readlink(r)}; put the real folder back")


def plan(pol: dict, dirs: list, port: int | None = None) -> dict:
    """{read: [Path] (read + execute), write: [Path] (everything), bind: [port]}: what exec_service turns into rules.
    A writable root that is itself a link is refused (OSError): the rule would grant what it points to, and a root
    inside another writable folder (the workspace's runtime folders) can be moved and replaced by its own process."""
    roots = [*map(pathlib.Path, dirs), *(pathlib.Path(hubconf.path(w)) for w in pol["write"])]
    refuse_link_roots(roots)
    own = [pathlib.Path(os.path.realpath(d)) for d in dirs]
    extra = [pathlib.Path(os.path.realpath(hubconf.path(w))) for w in pol["write"]]
    write = [*own, *extra, *[pathlib.Path(t) for t in TMP]]
    readable = [pathlib.Path(os.path.realpath(r)) for r in pol.get("read") or []]   # the registry index (policy.read)
    return {"read": [*read_roots(denied(pol)), *readable], "write": write, "devices": [pathlib.Path(d) for d in DEVICES],
            "bind": [int(port)] if port else [],
            # the checkouts' folder read-only unless the caller says it may write there (sandboxed-run: the platform's
            # own work as the project, not a service or a scheduled job)
            "locks": landlock_mounts.spec(pol, open_entries=bool(pol.get("checkouts_open")))}


# ---------- the capability runner's jobs (docs/design/capabilities.md, "12-04: the runner on Linux") ----------

def cap_plan(pol: dict, spec: dict) -> dict:
    """One cap-runner job's plan: writes only to the project folder, the temp area and the capability's writable
    folders (not policy.write: like Seatbelt's, a job writes neither the bus nor the shared caches); reads what a
    sandboxed project's service reads, plus the capability's readable folders; binds nothing. network: whether it may
    connect out (bin/landlock-exec: otherwise no network at all, landlock_egress.exec_no_network). A writable root
    that is a link the sandbox could have made (refuse_link_roots: the project folder, a capability folder inside it
    or the temp area) is refused with OSError, as for services: the rule would grant what it points to."""
    roots = [pathlib.Path(pol["workspace"]), *map(pathlib.Path, spec.get("write") or [])]
    refuse_link_roots(roots)
    ws = pathlib.Path(os.path.realpath(pol["workspace"]))
    write = [ws, *[pathlib.Path(os.path.realpath(w)) for w in spec.get("write") or []], *[pathlib.Path(t) for t in TMP]]
    readable = [pathlib.Path(os.path.realpath(r)) for r in [*(pol.get("read") or []), *(spec.get("read") or [])]]
    return {"read": [*read_roots(denied(pol)), *readable], "write": write, "devices": [pathlib.Path(d) for d in DEVICES],
            "bind": [], "network": bool(spec.get("network")), "locks": landlock_mounts.spec(pol, open_entries=True)}


def cap_render(pol: dict, cap: str, spec: dict) -> tuple[str, str]:
    """isolation.py's capability-job interface: the plan cap-runner writes and bin/landlock-exec applies."""
    import json
    p = cap_plan(pol, spec)
    return ".plan.json", json.dumps({"v": PLAN_V, "cap": cap, **{k: [str(x) for x in v] if isinstance(v, list) and k != "bind"
                                                             else v for k, v in p.items()}}, indent=1) + "\n"


def cap_argv(rendered: pathlib.Path, argv: list[str]) -> list[str]:
    """The platform's Python, isolated (-I -B: only the platform's code runs before the rules are in force)."""
    py, script = hubconf.launch(hubconf.ROOT / "bin" / "landlock-exec")
    return [py, "-I", "-B", script, str(rendered), "--", *argv]


PLAN_V = 2   # 2: with locks (a plan of 1, from before, carries none and is refused, never run without them)


def load_plan(path) -> dict:
    """A plan cap_render wrote, back as restrict() takes it. Raises ValueError when it isn't one."""
    import json
    d = json.loads(pathlib.Path(path).read_text())
    if not isinstance(d, dict) or d.get("v") != PLAN_V or not isinstance(d.get("network"), bool) or "locks" not in d:
        raise ValueError("not a capability plan of this version")
    out = {"network": d["network"], "bind": [],
           "locks": None if d["locks"] is None else landlock_mounts.check_spec(d["locks"])}
    for k in ("read", "write", "devices"):
        if not (isinstance(d.get(k), list) and all(isinstance(x, str) and x.startswith("/") for x in d[k])):
            raise ValueError(f"the plan's {k} is not a list of absolute paths")
        out[k] = [pathlib.Path(x) for x in d[k]]
    return out


def job_tmpdir() -> str:
    """The runner's TMPDIR when it is in the temp area a job may write, else /tmp."""
    t = os.environ.get("TMPDIR")
    if t and any(os.path.realpath(t) == os.path.realpath(x) or os.path.realpath(t).startswith(os.path.realpath(x) + "/")
                 for x in TMP):
        return t
    return "/tmp"


# ---------- installed services (docs/design/service-ecosystem.md, step 2a) ----------
# A stranger's code reads only these of the system (an allow-list, unlike a project's plan, which reads / minus the
# denies): /run/systemd/resolve is where Ubuntu's resolv.conf points; /proc whole, since each child needs its own
# /proc/self (another process's environ stays refused: ptrace rules); the CPU and cgroup files report the CPU count.
# No /dev/shm (no shared temp): Python's multiprocessing locks don't work inside (docs/service-authors.md)
SERVICE_SYSTEM_READ = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/lib32", "/etc", "/run/systemd/resolve", "/proc",
                       "/sys/devices/system/cpu", "/sys/fs/cgroup"]


def plan_installed(pol: dict) -> dict:
    """The plan of an installed service (policy.service_policy): reads the system's folders above, its own folders and
    its tools; writes only its writable folders (no shared temp); binds nothing."""
    inst = pol["installed"]
    refuse_link_roots(map(pathlib.Path, inst["write"]))
    write = [pathlib.Path(os.path.realpath(w)) for w in inst["write"]]
    read = [pathlib.Path(os.path.realpath(r)) for r in [*inst["read"], *inst["tool_files"], *inst["tool_dirs"]]]
    system = [pathlib.Path(s) for s in SERVICE_SYSTEM_READ if os.path.exists(s)]
    return {"read": [*system, *read], "write": write, "devices": [pathlib.Path(d) for d in DEVICES], "bind": []}


def exec_installed(pol: dict, argv: list[str]):
    """Run argv (looked up on PATH) under plan_installed in this process's environment (the launcher's, built from
    nothing), its outbound only to its own proxy (landlock_egress: this process becomes its supervisor), or, with no
    proxy for it, with no network at all. Raises OSError when the sandbox can't be applied (nothing was run)."""
    import landlock_egress
    port = pol["installed"].get("proxy_port")
    if port and egress_proxied():
        landlock_egress.run(plan_installed(pol), int(port), argv, dict(os.environ))
    landlock_egress.exec_no_network(plan_installed(pol), argv, dict(os.environ))


# ---------- applying it ----------

def _add_path(fd: int, path: pathlib.Path, access: int, nofollow: bool = False) -> None:
    """nofollow (a writable root, planned as what it resolved to): a link found there now was put in its place since
    the plan was made, and is refused (OSError), never followed to grant its target."""
    try:
        pfd = os.open(path, os.O_PATH | os.O_CLOEXEC | (os.O_NOFOLLOW if nofollow else 0))
    except OSError:
        return   # gone between planning and now: nothing to allow
    try:
        if nofollow and stat.S_ISLNK(os.fstat(pfd).st_mode):
            import errno
            raise OSError(errno.ELOOP, f"a writable folder became a link after the plan was made: {path}")
        if not os.path.isdir(path):
            access &= FILE_ONLY
        attr = struct.pack("=Qi", access, pfd)   # landlock_path_beneath_attr is packed
        buf = ctypes.create_string_buffer(attr, len(attr))
        if libc().syscall(SYS_ADD_RULE, ctypes.c_int(fd), ctypes.c_int(RULE_PATH_BENEATH), buf, ctypes.c_uint32(0)):
            e = ctypes.get_errno()
            raise OSError(e, f"landlock_add_rule {path}: {os.strerror(e)}")
    finally:
        os.close(pfd)


def _seccomp() -> None:
    """socket(AF_UNIX) → EACCES; socketpair() of any type but stream or seqpacket → EACCES (a datagram pair can sendto
    any local datagram socket by its path or abstract name, the journal's or syslog's among them, without socket());
    io_uring_setup → EACCES; unshare or clone with CLONE_NEWUSER → EPERM, clone3 → ENOSYS (its flags are behind a
    pointer: the C library falls back to clone), so no user namespace is made inside, where it would have every
    capability over a mount namespace of its own (installed after landlock_mounts' own namespace is made); a foreign
    architecture or x32 → EACCES; all else allowed."""
    audit, nr_socket, nr_socketpair, nr_unshare, nr_clone = ARCH[platform.machine()]
    ld, jeq, jge, ret, and_ = 0x20, 0x15, 0x35, 0x06, 0x54   # BPF_LD|W|ABS, JMP|JEQ|K, JMP|JGE|K, RET|K, ALU|AND|K
    jset = 0x45   # JMP|JSET|K
    allow, deny = 0x7FFF0000, 0x00050000 | EACCES
    # (code, jump-if-true label, jump-if-false label, k): labels resolved to offsets below
    prog_l = [
        (ld, None, None, 4),                       # arch
        (jeq, "nr", "deny", audit),
        ("nr", ld, None, None, 0),                 # nr
        (jge, "deny", None, X32_BIT),              # x32 on x86_64 (never reached on aarch64)
        (jeq, "deny", None, SYS_IO_URING_SETUP),
        (jeq, "userns", None, nr_unshare),
        (jeq, "userns", None, nr_clone),
        (jeq, "nosys", None, SYS_CLONE3),
        (jeq, "socket", None, nr_socket),
        (jeq, "pair", "allow", nr_socketpair),
        ("socket", ld, None, None, 16),            # args[0], low 32 bits: the domain
        (jeq, "deny", "allow", AF_UNIX),
        ("pair", ld, None, None, 24),              # args[1], low 32 bits: the type
        (and_, None, None, 0xFFFFFFFF & ~SOCK_FLAGS),
        (jeq, "allow", None, SOCK_STREAM),
        (jeq, "allow", "deny", SOCK_SEQPACKET),
        ("userns", ld, None, None, 16),            # args[0], low 32 bits: the flags (unshare's and clone's)
        (jset, "eperm", "allow", CLONE_NEWUSER),
        ("allow", ret, None, None, allow),
        ("deny", ret, None, None, deny),
        ("eperm", ret, None, None, 0x00050000 | EPERM),
        ("nosys", ret, None, None, 0x00050000 | ENOSYS),
    ]
    labels, rows = {}, []
    for i, row in enumerate(prog_l):
        if isinstance(row[0], str):
            labels[row[0]] = i
            row = row[1:]
        rows.append(row)
    prog = []
    for i, (code, jt, jf, k) in enumerate(rows):
        off = lambda lab: 0 if lab is None else labels[lab] - (i + 1)
        prog.append((code, off(jt), off(jf), k))
    raw = b"".join(struct.pack("=HBBI", *i) for i in prog)
    buf = ctypes.create_string_buffer(raw, len(raw))

    class Fprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]
    fp = Fprog(len(prog), ctypes.cast(buf, ctypes.c_void_p))
    if libc().prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(fp), 0, 0):
        e = ctypes.get_errno()
        raise OSError(e, f"seccomp: {os.strerror(e)}")


def restrict(p: dict, seccomp=None) -> None:
    """Apply a plan to this process (and everything it starts). Raises OSError when anything can't be applied: the
    caller refuses instead of running the command. p["connect"], when present, has Landlock handle TCP connect too,
    allowing only those ports (an installed service's port-only backstop, landlock_egress). seccomp: what installs the
    process's one filter (default: the project services' _seccomp), after no_new_privs and before Landlock.
    p["locks"], when set, is entered first (landlock_mounts.enter: the process's own namespace with what its sessions
    load bound read-only); where that can't be made it raises, and nothing runs."""
    v = abi()
    if v < MIN_ABI:
        raise OSError(0, can_sandbox() or "no Landlock")
    if p.get("locks"):
        landlock_mounts.enter(p["locks"])
    # nothing it runs holds an ambient capability, whatever started it (with locks, enter has cleared them already)
    if libc().prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0):
        e = ctypes.get_errno()
        raise OSError(e, f"clearing ambient capabilities: {os.strerror(e)}")
    fs = fs_handled(v)
    scoped = (SCOPE_ABSTRACT_UNIX | SCOPE_SIGNAL) if v >= SIGNAL_ABI else 0
    net = NET_BIND_TCP | (NET_CONNECT_TCP if "connect" in p else 0)
    attr = struct.pack("=QQQ", fs, net, scoped) if v >= SIGNAL_ABI else struct.pack("=QQ", fs, net)
    buf = ctypes.create_string_buffer(attr, len(attr))
    fd = libc().syscall(SYS_CREATE_RULESET, buf, ctypes.c_size_t(len(attr)), ctypes.c_uint32(0))
    if fd < 0:
        e = ctypes.get_errno()
        raise OSError(e, f"landlock_create_ruleset: {os.strerror(e)}")
    try:
        for r in p["read"]:
            _add_path(fd, r, READ & fs)
        for w in p["write"]:
            _add_path(fd, w, fs, nofollow=str(w) not in TMP)   # the temp areas are named, not resolved
        for d in p["devices"]:
            _add_path(fd, d, (FS["read_file"] | FS["write_file"] | FS["ioctl_dev"]) & fs)
        for right, ports in ((NET_BIND_TCP, p["bind"]), (NET_CONNECT_TCP, p.get("connect") or [])):
            for port in ports:
                a = struct.pack("=QQ", right, port)
                b = ctypes.create_string_buffer(a, len(a))
                if libc().syscall(SYS_ADD_RULE, ctypes.c_int(fd), ctypes.c_int(RULE_NET_PORT), b, ctypes.c_uint32(0)):
                    e = ctypes.get_errno()
                    raise OSError(e, f"landlock_add_rule port {port}: {os.strerror(e)}")
        if libc().prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0):
            e = ctypes.get_errno()
            raise OSError(e, f"no_new_privs: {os.strerror(e)}")
        (seccomp or _seccomp)()
        if libc().syscall(SYS_RESTRICT_SELF, ctypes.c_int(fd), ctypes.c_uint32(0)):
            e = ctypes.get_errno()
            raise OSError(e, f"landlock_restrict_self: {os.strerror(e)}")
    finally:
        os.close(fd)


def _maxfd() -> int:
    n = os.sysconf("SC_OPEN_MAX")
    return n if n > 0 else 1 << 16


def exec_service(pol: dict, dirs: list, port: int | None, argv: list[str], entry=None):
    """Restrict this process and exec argv (looked up on PATH), with a service's entry (isolation.Entry) applied once
    the rules are in force. Raises OSError when the sandbox can't be applied (nothing was run); a log that can't be
    opened under it exits 73, a command that can't start 127."""
    # a rule needs the path to exist (an fd is opened): create a missing writable folder whose parent exists, not
    # whole trees that belong to another OS (~/Library/Caches/… on Linux)
    for w in pol["write"]:
        w = hubconf.path(w)
        if not w.exists() and w.parent.is_dir():
            try:
                w.mkdir()
            except OSError:
                pass
    restrict(plan(pol, dirs, port))
    env = dict(os.environ)
    if entry:
        env.update(entry.env)
        env.update({k: value for k, path, value in entry.if_exists if os.path.exists(path)})
        if entry.log:
            try:
                fd = os.open(entry.log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o666)
            except OSError as e:
                print(f"sandboxed-run: log {entry.log}: {e.strerror}", file=sys.stderr, flush=True)
                os._exit(73)
            os.dup2(fd, 1)
            os.dup2(fd, 2)
    # nothing but stdin, stdout, stderr and what the caller hands on by name (sandboxed-run --keep-fd) reaches it: a
    # descriptor opened outside could reach what its rules don't
    keep = sorted({int(fd) for fd in pol.get("keep_fds") or [] if int(fd) > 2})
    low = 3
    for fd in [*keep, _maxfd()]:
        os.closerange(low, fd)
        low = fd + 1
    try:
        os.execvpe(argv[0], argv, env)
    except OSError as e:   # sandboxed fine, the command itself can't start: say that, like a shell would
        print(f"sandboxed-run: {argv[0]}: {e.strerror}", file=sys.stderr, flush=True)
        os._exit(127)


if __name__ == "__main__":  # landlock.py <project> [port]: print the plan (for debugging)
    import policy
    import registry
    doc = hubconf.projects()[sys.argv[1]]
    d = registry.dirs(doc)
    pl = plan(policy.for_project(sys.argv[1]), [x for x in (d["runtime"], d["workspace"]) if x],
              int(sys.argv[2]) if len(sys.argv) > 2 else None)
    for k, v in pl.items():
        if not isinstance(v, list):
            print(f"{k}: {v}")
            continue
        print(f"{k}: {len(v)}")
        for x in v:
            print(f"  {x}")
