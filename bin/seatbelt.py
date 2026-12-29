#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""The macOS Seatbelt profiles the platform applies itself: neutral policy (policy.py) → SBPL text. Two kinds:
  profile(pol, cap, spec)                cap-runner's run jobs (+ capabilities/<name>.sb; spec: its neutral definition,
                                         capabilities/<name>.yaml, through isolation.cap_render), described below
  service_profile(pol, dirs, port)       a sandboxed project's own services and command jobs (bin/sandboxed-run,
                                         through isolation.py; landlock.py is the Linux counterpart):
                                         its folders and caches writable (not the bus: its letters go through its
                                         outbox, docs/design/bus-sender.md), outbound network open, only the
                                         declared port listening

Not through any agent: a second layer can't be applied inside the runtime's sandbox (tested 10-25:
`sandbox_apply: Operation not permitted`), so this profile is applied only by cap-runner, outside the sandbox, with
`sandbox-exec -f`. Design: docs/design/capabilities.md.

The base is "allow everything, then block the dangerous parts" (a deny-list; trial period, so that Metal can run):
  write    only the project folder + the temp area (deliberately not policy.write: a run job shouldn't write the bus
           or the shared package caches directly)
  read     blocks all of workspace_root and services_root (except its own folder), other projects, policy.deny_read,
           credentials, platform state (.state whole, policy.platform_state: .logs, the data and evals dirs) and the
           bus, Keychain files; the folders above its own can be stat'ed (only
           those directories themselves: not listed, nothing in them read), or resolving the path to its own folder
           fails (git 2.56 resolves every component of `git -C <dir>` and dies on the workspace root); no raw disk
           device is read or written (/dev/disk*, /dev/rdisk*: an attached image's blocks past every read deny)
  network  fully off (127.0.0.1 and unix sockets included); a capability declaring network: outbound IP and the name
           resolver's socket only; Seatbelt can't filter by domain
  other    blocks the Keychain system services (the hole the runtime's sandbox can't close), opening apps, Apple Events,
           launchctl/crontab/at, inspecting or signalling other processes, and every mount (mount_denies)
Capability fragments follow the base (later rules win); the gpu fragment is empty: here a capability's role is
authorization.
Both kinds carry the git fence (git_fence_rules) for a project whose git goes through the platform, and nothing of it
for any other (docs/design/git-broker.md); for such a project the service profile also reaches, of the git broker's
sockets, only its own service socket, and any other sandboxed project's none of them (broker_socket_rules). The git broker's own profiles (its "Step 2 build list",
slice a), each applied by the broker from outside:
  git_writer_profile(pol, git_dirs, readable, git_paths)   P1: only the request's git dir written, minus the names git
                                                           runs or reads elsewhere; _isolation's denies and the
                                                           project's reads; no temp area, no network, the exec guard
  git_init_profile(pol, git_dir, readable, git_paths)      the broker's `git init`: only <dir>/.git written
  materialiser_profile(pol, dirs, git_paths)               P2: the service profile (the fence with it) + the exec guard

  profile(pol, cap) → str        paths are written straight into the profile (computed fresh on every run), no -D
                                 parameters
"""
from __future__ import annotations

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import names  # noqa: E402

TMP = ["/private/tmp", "/private/var/folders"]
DEVICES = ["/dev/null", "/dev/zero", "/dev/random", "/dev/urandom", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/dtracehelper"]
KEYCHAIN_SERVICES = ["com.apple.SecurityServer", "com.apple.securityd.xpc", "com.apple.security.agent",
                     "com.apple.security.keychain-circle-notification", "com.apple.secd", "com.apple.trustd.agent"]
# what mounts, attaches a disk image, or changes disks on a caller's behalf (mount_denies; measured 11-15, macOS 27)
MOUNT_SERVICE_PREFIXES = ["com.apple.DiskArbitration.", "com.apple.diskimage", "com.apple.system.hdiejectd",
                          "com.apple.storagekitd", "com.apple.filesystems.", "com.apple.fskit.", "com.apple.netauth.",
                          "com.apple.automountd"]
# named on their own as well: diskutil's attach door is DiskImages2's bundled XPC service, which runs in a sandbox of
# its own and not the caller's; the prefix above catches it only because the names happen to share it
MOUNT_SERVICE_NAMES = ["com.apple.diskimagescontroller"]
# the raw devices of disks and attached images (an image the owner attached has devices the owner can read: its
# blocks, decrypted, past every read deny on where it is mounted)
DISK_DEVICES = r"^/dev/r?disk[0-9]"
MOUNT_IOKIT_SERVICES = ["IOHDIXController", "AppleDiskImagesController"]
MOUNT_IOKIT_CLIENTS = ["IOHDIXControllerUserClient"]
NO_EXEC = ["/usr/bin/open", "/usr/bin/osascript", "/bin/launchctl", "/usr/bin/crontab", "/usr/bin/at", "/usr/bin/batch",
           "/usr/bin/security"]


SANDBOX_EXEC = "/usr/bin/sandbox-exec"


def can_sandbox() -> str | None:
    """None when this system can apply these profiles; otherwise why not (the caller refuses instead of running
    unsandboxed)."""
    import os
    if sys.platform != "darwin" or not os.access(SANDBOX_EXEC, os.X_OK):
        return f"this system has no Seatbelt ({sys.platform})"
    return None


def guarantees() -> set[str]:
    """isolation.py's backend interface: what service_profile enforces (capabilities.md, "What each OS enforces")."""
    return {"own-writes-only", "isolated-reads", "declared-port-only", "localhost-inbound-only", "keychain-blocked",
            "signals-blocked", "runtime-files-locked", "runtime-folders-locked", "git-dirs-fenced", "no-mounts",
            "service-egress-proxied"}


def confined_now(marked: bool = False) -> bool:
    """isolation.py's backend interface: whether this process runs under some Seatbelt profile (sandbox_check on
    itself; a runtime's session sandbox counts, the mark isn't needed). Only half the answer: any profile passes, a
    permissive one too, so isolation.confined_now also probes that the platform's state can't be read. Anything that
    can't be checked counts as not confined (the caller then wraps, or refuses)."""
    import ctypes
    import os
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        check = lib.sandbox_check
        check.restype, check.argtypes = ctypes.c_int, [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        return check(os.getpid(), None, 0) == 1
    except (OSError, AttributeError):
        return False


# A service's own environment and log, inside: the log opened (a path the service may not write fails here), then the
# variables that name something under its folder made absolute, then the command. Everything is an argument, nothing of
# an entry is in the script's text, and no variable of the script's own (one of that name may be the entry's)
IN_SANDBOX = ('[ -z "$1" ] || exec >>"$1" 2>&1 || exit 73; shift; '
              'while [ "$1" != -- ]; do [ ! -e "$2" ] || export "$1=$3"; shift 3; done; shift; exec "$@"')


def entry_argv(entry, argv: list[str]) -> list[str]:
    """argv with a service's entry applied by what starts it inside the sandbox. A shell, not env alone: env reads a
    command holding = as another variable."""
    return ["/usr/bin/env", *(f"{k}={v}" for k, v in entry.env.items()), "/bin/sh", "-c", IN_SANDBOX, "sh",
            entry.log or "", *(x for item in entry.if_exists for x in item), "--", *argv]


def exec_service(pol: dict, dirs: list, port: int | None, argv: list[str], entry=None):
    """isolation.py's adapter entry: replace this process with argv under service_profile."""
    import os
    os.execv(SANDBOX_EXEC, [SANDBOX_EXEC, "-p", service_profile(pol, dirs, port),
                             *(entry_argv(entry, argv) if entry else argv)])


def q(p) -> str:
    """An SBPL string literal."""
    return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'


def glob_regex(p) -> str:
    """A glob from policy.deny_read (only * is used) → an SBPL regex, everything below included."""
    import re
    parts = [re.escape(x) for x in str(p).split("*")]
    return '#"^' + "[^/]+".join(parts).replace('"', '\\"') + '(/|$)"'


def fragment(cap: str) -> str:
    """The capability's Seatbelt-only rules; empty for one defined only neutrally (capabilities/<name>.yaml)."""
    p = hubconf.ROOT / "capabilities" / f"{cap}.sb"
    return p.read_text() if p.is_file() else ""


def spellings(p) -> list[str]:
    """A configured path and, when it differs, the path it resolves to. Seatbelt matches the real path of what is
    opened, so a rule naming only a link refuses the link while its target reads fine (a secrets folder reached through
    the instance folder <hub>/.hub-home points to); landlock.denied() resolves the same way."""
    import os
    s, r = str(p), os.path.realpath(p)
    return [s] if r == s else [s, r]


def glob_spellings(p) -> list[str]:
    """spellings() for a glob from policy.deny_read: the part before the first * resolved, the rest kept."""
    parts = pathlib.PurePath(p).parts
    i = next(n for n, x in enumerate(parts) if "*" in x)
    head, tail = pathlib.PurePath(*parts[:i]), parts[i:]
    return [str(pathlib.PurePath(h, *tail)) for h in spellings(head)]


def read_denies(pol: dict) -> list[str]:
    home = pathlib.Path.home()
    out = []
    # its own fixed list as well as the policy's platform_state: a profile built from any policy still denies .state
    for p in [hubconf.p("workspace_root"), hubconf.p("services_root"), *pol["other_projects"], *pol["credentials"],
              hubconf.STATE, hubconf.BUS_DIR, home / "Library" / "Keychains", *(pol.get("platform_state") or [])]:
        if p:
            out += [f"(subpath {q(s)})" for s in spellings(p)]
    for p in pol["deny_read"]:
        if "*" in str(p):
            out += [f"(regex {glob_regex(s)})" for s in glob_spellings(p)]
        else:
            out += [f"(subpath {q(s)})" for s in spellings(p)]
    out += [f"(literal {q(s)})" for p in pol["credential_files"] for s in spellings(p)]
    return out


def protect_denies(pol: dict) -> list[str]:
    """What its sessions load settings, hooks and tools from (policy protect): never written, after the allows (later
    rules win). A tree entry covers everything below it; the others only the folder entry itself (it can't be moved
    away, replaced or created). Anywhere, not only under the workspace: Seatbelt checks a rename at its two ends only,
    so a tree holding one of these names, built where the process may write (the temp area, its runtime folder) and
    moved into the workspace, would plant it at any depth there (docs/design/runtime-codex.md, Step 4 r2, review A-B2).
    The platform's own folders of these names are written by the platform, never from inside a project's sandbox."""
    import re
    if not pol.get("workspace") or not pol.get("protect"):
        return []
    pats = [f'#"/{re.escape(c["name"])}' + ('(/|$)"' if c["tree"] else '$"') for c in pol["protect"]]
    return ["; the files its sessions load settings and hooks from: never written, wherever they are made",
            "(deny file-write* " + " ".join(f"(regex {p})" for p in pats) + ")"]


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


def pin_roots(roots) -> list[str]:
    """Each writable root's own entry: not removed, renamed or made again by the sandbox (subpath allows the entry
    itself, so without this a process moves its root away and leaves a link that the next profile would resolve and
    allow). What is inside stays writable."""
    out = ["; each writable folder's own entry stays where it is: never removed, moved or replaced by a link"]
    for r in sorted({str(pathlib.Path(r).resolve()) for r in roots}):
        out += [f"(deny file-write-unlink (literal {q(r)}))",
                f"(deny file-write-create (require-all (literal {q(r)}) (vnode-type SYMLINK)))"]
    return out


def root_denies(pol: dict) -> list[str]:
    """The runtime's own folder in the workspace (policy protect_roots): nothing created, changed, removed or renamed
    under it but in the entries it names writable (its worktrees), nor the folder itself moved (V-M9, measured 11-09:
    docs/design/runtime-versions.md section 7). Beside protect_denies, which still covers the control names at any
    depth, those inside the writable entries included. A writable entry holds checkouts (worktrees), each with a tool
    folder of its own: that one is held the same way, one level down (not a worktree's own worktrees)."""
    import re
    ws = pol.get("workspace")
    if not ws or not pol.get("protect_roots"):
        return []
    base = pathlib.Path(ws).resolve()
    out = ["; the runtime's own folder in the project, and in each of its worktrees: nothing in it written but what it "
           "names writable"]
    for r in pol["protect_roots"]:
        top = base / r["name"]
        writable = r.get("writable") or []
        keep = " ".join(f"(require-not (subpath {q(top / w)}))" for w in writable)
        out.append(f"(deny file-write* (require-all (subpath {q(top)}){' ' + keep if keep else ''}))")
        name = re.escape(r["name"])
        for w in writable:
            inner = f"{re.escape(str(top / w))}/[^/]+/{name}"
            keep = " ".join(f'(require-not (regex #"^{inner}/{re.escape(x)}(/|$)"))' for x in writable)
            out.append(f'(deny file-write* (require-all (regex #"^{inner}(/|$)"){" " + keep if keep else ""}))')
    return out


def _glob_re(glob: str) -> str:
    """A glob of policy's (only *, within one name) → a regex for the same names."""
    import re
    return "[^/]+".join(re.escape(x) for x in glob.split("*"))


def policy_runner_proxy(pol: dict, cap: str) -> dict:
    import policy
    return policy.runner_proxy(pol, cap)


def _below(base, p) -> list[str]:
    """A path of the fence: base resolved (both spellings, as spellings()), the part below it kept as written. The
    project can make entries there (a link at its platform folder, at cache/), and a profile computed from what it made
    would move the exception onto the link's target on the next run."""
    rel = pathlib.PurePosixPath(p).relative_to(base)
    return [str(pathlib.PurePosixPath(h, rel)) for h in spellings(pathlib.PurePosixPath(base))]


def git_fence_rules(pol: dict) -> list[str]:
    """The git fence (policy git_fence; docs/design/git-broker.md, "The fence", r2 B2, and step 4), for a project whose
    git goes through the platform; nothing at all for any other. Denies only, after the allows, so nothing written later
    opens it again (the marker is kept out of a deny, never allowed back: an allow there would reopen the control-file
    denies under it too):
    - no entry named .git, nor anything below one, anywhere: not in its folders, not in the temp area (a tree built
      there and moved in is checked only at the rename's two ends), but each marker;
    - no entry named HEAD that isn't a folder, anywhere (no git-dir shape under another name; a folder HEAD/ is
      ordinary), and no folder HEAD/ removed or renamed: a swap (renamex_np RENAME_SWAP) is checked with each end's
      existing type, so a folder HEAD/ swapped with a file would land a HEAD file anywhere (step 1's second cold
      review; the cost: a fenced writer can't remove or rename a folder named HEAD);
    - each marker (uv's, in its cache in the workspace's platform folder, <ws>/.brunna/cache/uv/sdists-v*/.git): that
      name exactly, only as a regular file (a folder moved onto it would be a git dir), and every folder from the
      marker's base (the workspace) down to the marker's own folder, the platform folder included, neither removed nor
      renamed (moving one out would carry the marker with it), nor made as a link. Made as a folder it may be: the
      project's own runs make its platform folder.
    The marker's path is written as the policy names it below its base (_below): a link the project made there leads a
    write elsewhere, where the deny matches it, and never moves the exception. Seatbelt matches the path the volume
    resolves, so a folded spelling (.GIT, head) is the same entry (measured, git-config-fence.md), and a write through a
    link is matched where it lands."""
    import re
    f = pol.get("git_fence")
    if not f:
        return []
    names = "|".join(re.escape(n) for n in f["names"])
    files = "|".join(re.escape(n) for n in f["files"])
    # P2's working folders (materialiser_profile only): kept out of the .git deny, no .git below them, the folder itself
    # made and removed by the broker, never from inside
    work = [s for d in f.get("work_dirs") or [] for s in _below(pathlib.PurePosixPath(d).parent.parent.parent, d)]
    keep = [f"(require-not (subpath {q(d)}))" for d in work]
    pins = []
    for d in work:
        pins += [f'(deny file-write* (regex #"^{re.escape(d)}/(.*/)?({names})(/|$)"))',
                 f"(deny file-write-unlink (literal {q(d)}))", f"(deny file-write-create (literal {q(d)}))"]
    for m in f.get("markers") or []:
        for base in spellings(pathlib.PurePosixPath(m["base"])):
            root = pathlib.PurePosixPath(base, pathlib.PurePosixPath(m["root"]).relative_to(m["base"]))
            marker = f'(regex #"^{re.escape(str(root))}/{_glob_re(m["glob"])}$")'
            keep.append(f"(require-not {marker})")
            pins.append(f"(deny file-write* (require-all {marker} (require-not (vnode-type REGULAR-FILE))))")
            # the folders from its base down to the marker's own folder: pinned as entries
            parts = root.relative_to(base).parts + pathlib.PurePosixPath(m["glob"]).parts[:-1]
            for i in range(1, len(parts) + 1):
                path = "/".join([re.escape(str(base)), *(_glob_re(x) for x in parts[:i])])
                pins += [f'(deny file-write-unlink (require-all (regex #"^{path}$") (vnode-type DIRECTORY)))',
                         f'(deny file-write-create (require-all (regex #"^{path}$") (vnode-type SYMLINK)))']
    return ["; git dirs (git through the platform): no .git anywhere but uv's marker, no HEAD that isn't a folder",
            f'(deny file-write* (require-all (regex #"/({names})(/|$)"){"".join(" " + k for k in keep)}))',
            f'(deny file-write* (require-all (regex #"/({files})$") (require-not (vnode-type DIRECTORY))))',
            f'(deny file-write-unlink (require-all (regex #"/({files})$") (vnode-type DIRECTORY)))', *pins]


def mount_denies() -> list[str]:
    """No mount from inside, anywhere (guarantee no-mounts; docs/design/capabilities.md, "11-15: no mounts"): a disk
    image the process wrote, attached and mounted over a folder, puts files it never wrote through the file system
    (a .git with a hostile config) where its write rules don't reach. Four layers, each measured on its own route:
    - the mount operations themselves: mount(2), a remount and unmount by the process (mount_devfs, mount_hfs,
      mount_nfs, mount_smbfs, …), and a mount a daemon makes at a mount point the caller names (DiskArbitration
      checks the caller's sandbox: `hdiutil attach -mountpoint`, `diskutil mount -mountPoint`);
    - the services that attach images, mount at a place they choose (/Volumes), unmount or change disks for a caller:
      DiskArbitration, diskimagescontroller (DiskImages2's bundled XPC service: diskutil image attach goes through
      it, and it reaches diskimagesiod from its own sandbox, so denying diskimagesiod alone leaves the attach
      working), diskimagesiod/spawner, hdiejectd, storagekitd, FSKit/UserFS, NetAuth, the automounter; by name, as
      Seatbelt can only deny a mach or XPC service it is told about (a bundled XPC service is matched by global-name
      too, measured);
    - the disk-image driver's own door (hdiutil opens IOHDIXController's user client directly to make the device);
    - LaunchServices, `(deny lsopen)` in _isolation (not repeated here): opening a .dmg starts DiskImageMounter outside
      the sandbox, which attaches and mounts it at /Volumes; with this block alone and lsopen allowed, it does.
    Not an exec deny: that names one path, and the door is the services (a copied hdiutil, killed at exec on macOS 27
    by code signing, is not a promise)."""
    return [
        "; no mounts: none made, remounted or unmounted by the process, none asked of the services that mount, attach "
        "disk images or change disks, nor of the disk-image driver (LaunchServices: the lsopen deny below)",
        "(deny file-mount)",
        "(deny file-mount-update)",
        "(deny file-unmount)",
        "(deny mach-lookup " + " ".join([*(f"(global-name-prefix {q(s)})" for s in MOUNT_SERVICE_PREFIXES),
                                         *(f"(global-name {q(s)})" for s in MOUNT_SERVICE_NAMES)]) + ")",
        "(deny iokit-open-service " + " ".join(f"(iokit-registry-entry-class {q(c)})" for c in MOUNT_IOKIT_SERVICES)
        + ")",
        "(deny iokit-open-user-client " + " ".join(f"(iokit-user-client-class {q(c)})" for c in MOUNT_IOKIT_CLIENTS)
        + ")",
    ]


def ancestors(paths) -> list[str]:
    """The folders above each path, as literals: what a process must be able to stat to resolve the path to a folder
    it may use (realpath, `git -C`), when one of them is in a denied tree (the workspace root, the platform state).
    Both the folders above the path as given and above what it resolves to: resolving walks the first, then the
    second (a denied tree may be named by either spelling, read_denies)."""
    import os
    above = {a for p in paths for s in {os.path.abspath(p), os.path.realpath(p)} for a in pathlib.PurePath(s).parents}
    return [f"(literal {q(a)})" for a in sorted(above, key=str)]


def _isolation(pol: dict, writable: list[pathlib.Path], writable_extra: list[pathlib.Path] = (),
               readable: list[pathlib.Path] = (), temp: bool = True) -> list[str]:
    """What both kinds share: writes only to `writable` (+ `writable_extra`) and the temp area, reads blocked for other
    projects, platform state and credentials (own folders allowed again, `readable` too, the folders above them stat'ed
    only), Keychain services, other processes, launching outside. The paths come as configured: the allows name what they
    resolve to (Seatbelt matches the real path, so an allow naming a link never matches), the stat-only folders are
    above both spellings (ancestors). temp=False: the temp area leaves the write allow (the git broker's writer, P1),
    the devices stay; the output for temp=True is unchanged."""
    configured = [*writable, *writable_extra, *readable]
    roots = [pathlib.Path(w) for w in [*writable, *writable_extra]]
    refuse_link_roots(roots)
    own = [f"(subpath {q(w.resolve())})" for w in roots]
    readable = [pathlib.Path(r).resolve() for r in readable]
    return [
        "; writes: only its own folders and the temp area (the allow after this wins)" if temp else
        "; writes: only its own folders (the allow after this wins)",
        '(deny file-write* (subpath "/"))',
        "(allow file-write* " + " ".join([*own, *[f"(subpath {q(t)})" for t in (TMP if temp else [])],
                                          *[f"(literal {q(d)})" for d in DEVICES]]) + ")",
        *protect_denies(pol),
        *pin_roots(roots),
        *root_denies(pol),
        *git_fence_rules(pol),
        "; reads: other projects, services, platform state, credentials, Keychain files; its own folders allowed again",
        "(deny file-read* " + " ".join(read_denies(pol)) + ")",
        "(allow file-read* " + " ".join(own + [f"(subpath {q(r)})" for r in readable]) + ")",
        "; the folders above them: stat only (resolving a path to its own folder walks through them)",
        "(allow file-read-metadata " + " ".join(ancestors(configured)) + ")",
        "; the raw devices of disks and attached images: their blocks would bypass every read deny above",
        f'(deny file-read* file-write* (regex #"{DISK_DEVICES}"))',
        "; the Keychain system services",
        "(deny mach-lookup " + " ".join(f"(global-name {q(s)})" for s in KEYCHAIN_SERVICES) + ")",
        *mount_denies(),
        "; no asking other system services to launch programs outside the sandbox, no touching other processes",
        "(deny lsopen)",
        "(deny appleevent-send)",
        "(deny process-exec " + " ".join(f"(literal {q(s)})" for x in NO_EXEC for s in spellings(x)) + ")",
        # tested 10-25: (deny signal (target others)) doesn't block it; block everything first, then allow the same sandbox
        "(deny process-info*)",
        "(allow process-info* (target same-sandbox))",
        "(deny signal)",
        "(allow signal (target same-sandbox))",
    ]


def profile(pol: dict, cap: str, spec: dict | None = None) -> str:
    """One cap-runner job's profile. spec: the capability's neutral definition resolved for the project
    (isolation.capability): its writable and readable folders, and network: true opening outbound IP only (Seatbelt
    can't filter by domain). A capability with none of them (gpu) renders exactly as before they existed. The workspace
    goes to _isolation as configured (it resolves the allows itself), so its link check sees a link put in its place."""
    ws = pathlib.Path(pol["workspace"])
    spec = spec or {}
    # network: true is outbound IP only, as the git broker's fetch and as Linux gives it: no unix socket but the name
    # resolver's, nothing bound or accepted (Seatbelt can't filter by domain)
    network = ["; network: outbound IP open (the capability declares it); no Unix socket but the name resolver's; "
               "nothing bound or accepted",
               "(deny network-outbound (remote unix-socket))",
               "(allow network-outbound (remote unix-socket "
               + " ".join(f"(path-literal {q(s)})" for s in spellings(RESOLVER_SOCKET)) + "))",
               "(deny network-inbound (local ip))",
               "(deny network-bind)"] if spec.get("network") \
        else ["; network: none at all (including localhost and unix sockets)",
              "(deny network-outbound (remote ip))",
              "(deny network-outbound (remote unix-socket))",
              "(deny network-inbound (local ip))",
              "(deny network-bind)"]
    lines = [
        "(version 1)",
        f"; agent-hub platform-run: capability {cap} (generated by bin/seatbelt.py on every run; don't edit)",
        "(allow default)",
        *network,
        *_isolation(pol, [ws], writable_extra=spec.get("write") or [], readable=spec.get("read") or []),
        # outbound only through the platform's allowlisting proxy (policy.runner_capability), the last network rules
        *(_installed_network({"proxy_port": policy_runner_proxy(pol, cap).get("port")})
          if isinstance(((pol.get("runner_caps") or {}).get(cap) or {}).get("network"), dict) else []),
        f"; ---------- capability {cap} (capabilities/{cap}.sb) ----------",
        fragment(cap).rstrip(),
        "",
    ]
    return "\n".join(lines)


def cap_render(pol: dict, cap: str, spec: dict) -> tuple[str, str]:
    """isolation.py's capability-job interface: the profile cap-runner writes and sandbox-exec applies."""
    return ".sb", profile(pol, cap, spec)


def cap_argv(rendered: pathlib.Path, argv: list[str]) -> list[str]:
    return [SANDBOX_EXEC, "-f", str(rendered), *argv]


def job_tmpdir() -> str:
    import os
    return os.environ.get("TMPDIR", "/private/tmp")


# what a print of a page needs refused beyond the shared isolation (docs/design/capabilities.md, "pdf", r1 B2): the
# pasteboard, and the name services (no lookup leaves through them; the network is denied as a whole)
PDF_MACH_DENIES = ['(global-name-prefix "com.apple.pasteboard")', '(global-name "com.apple.dnssd.service")',
                   '(global-name "com.apple.mDNSResponder")']


def pdf_profile(pol: dict, renderer: pathlib.Path, scratch: pathlib.Path) -> str:
    """The profile of one print of a project's page to PDF (docs/design/capabilities.md, "pdf" and its r1): no network;
    writes only the project folder and the job's scratch (temp=False: not the shared temp areas); reads of the owner's
    home, other volumes and the temp areas refused, then allowed again for the project folder, the scratch and the
    renderer's version folder; no program but the renderer's own. The git fence stays (it is in _isolation)."""
    ws = pathlib.Path(pol["workspace"]).resolve()
    renderer, scratch = pathlib.Path(renderer).resolve(), pathlib.Path(scratch).resolve()
    home = pathlib.Path.home()
    refused = [*spellings(home), "/Users", "/Volumes", *[s for t in TMP for s in spellings(t)]]
    lines = [
        "(version 1)",
        "; brunna platform-run: a page printed to PDF (generated by bin/seatbelt.py on every run; don't edit)",
        "(allow default)",
        "; network: none at all",
        "(deny network*)",
        *_isolation(pol, [ws], writable_extra=[scratch], temp=False),
        "; reads: the owner's home, other volumes and the temp areas refused; the project, the scratch and the renderer",
        "; allowed again after (the last matching rule wins)",
        "(deny file-read* " + " ".join(f"(subpath {q(x)})" for x in dict.fromkeys(refused)) + ")",
        "(allow file-read* " + " ".join(f"(subpath {q(x)})" for x in (ws, scratch, renderer)) + ")",
        "(allow file-read-metadata " + " ".join(ancestors([ws, scratch, renderer])) + ")",
        "; no preference writes, no pasteboard, no name services",
        "(deny user-preference-write)",
        "(deny mach-lookup " + " ".join(PDF_MACH_DENIES) + ")",
        *exec_guard([str(renderer) + "/"], whose="the renderer's own"),
        "",
    ]
    return "\n".join(lines)


def listening_ports() -> list[int]:
    """The local ports this user's processes listen on or have bound (TCP listeners, bound UDP), asked with lsof
    outside the sandbox. OSError when it can't tell: the test profile isn't rendered without it."""
    import re
    import subprocess
    ports = set()
    for args in (["-iTCP", "-sTCP:LISTEN"], ["-iUDP"]):
        try:
            r = subprocess.run(["/usr/sbin/lsof", "-nP", "-Fn", *args], capture_output=True, text=True, timeout=30,
                               stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise OSError(0, f"the listening ports can't be listed: {e}") from None
        if r.returncode not in (0, 1) or (r.returncode == 1 and r.stderr.strip()):   # 1 with no output: none
            raise OSError(0, f"the listening ports can't be listed: {r.stderr.strip()[-300:]}")
        for line in r.stdout.splitlines():
            if line.startswith("n") and (m := re.search(r":(\d+)$", line.split("->")[0])):
                ports.add(int(m.group(1)))
    return sorted(ports)


def test_profile(spec: dict, listening: list[int] | None = None) -> str:
    """A branch call's tests (policy.test_profile, docs/design/delegated-branches.md D4): writes only the test export and
    its temp folder (temp=False: not the shared temp areas), its harness files never written; the shared isolation's
    reads (every project's folders denied, this one's too), and the owner's home folder, /Users and /Volumes as a
    whole, the export, its temp folder and the toolchain allowed again; no preference written (cfprefsd writes them
    outside the sandbox); network: loopback only, no name lookup, no unix socket outside its own folders, and none of
    the ports this user listens on when it is rendered (listening: lsof's, asked here when not given): the owner's
    services (the platform's, a model server, a VM's ssh) are no test's to reach. One started after it is.
    spec["network"] "none" (policy.command_profile): unix sockets in its own folders only, no loopback. spec["no_git"]: folders in which git's own
    files (.git*, any letter case, any depth) are never written."""
    write = [pathlib.Path(w) for w in spec["write"]]
    offline = spec.get("network") == "none"
    listening = [] if offline else listening_ports() if listening is None else listening
    reads = [pathlib.Path(r) for r in spec.get("read") or []]
    home = pathlib.Path.home()
    refused = [*spellings(home), "/Users", "/Volumes"]
    # a read both as named and as resolved: Seatbelt checks each path a link passes through (uv's minor-version folder
    # is a link to the patch version's)
    again = [*(pathlib.Path(w).resolve() for w in write),
             *(p for r in reads for p in dict.fromkeys([pathlib.Path(os.path.abspath(r)), pathlib.Path(os.path.realpath(r))]))]
    pol = {"other_projects": spec["other_projects"], "credentials": spec["credentials"],
           "credential_files": spec["credential_files"], "deny_read": spec["deny_read"],
           "platform_state": spec["platform_state"]}
    # path-prefix, not a regex: re.escape's "\-" doesn't match in a Seatbelt regex (measured 12-15)
    # and one rule per folder: unix-socket takes one path filter (two in one rule match neither, measured 12-15)
    socks = [f"(path-prefix {q(str(pathlib.Path(w).resolve()) + '/')})" for w in write]
    # each harness file and every folder between it and the export: a folder of them renamed or replaced would swap
    # the file with no write to its name (Seatbelt checks a rename at its two ends only)
    held = set()
    for h in spec.get("harness") or []:
        h = pathlib.Path(h)
        top = next((pathlib.Path(w) for w in write if h.is_relative_to(w)), None)
        held.add(h)
        held.update(p for p in h.parents if top is not None and p.is_relative_to(top) and p != top)
    harness = [f"(literal {q(s)})" for h in sorted(held) for s in spellings(h)]
    lines = [
        "(version 1)",
        "; brunna platform-run: a branch call's tests (generated by bin/seatbelt.py on every run; don't edit)",
        "(allow default)",
        *(["; network: none; unix sockets only in its own folders", "(deny network*)"] if offline else [
            "; network: loopback only (bind and connect on 127.0.0.1 and ::1); no name lookup; unix sockets only in its",
            "; own folders",
            "(deny network*)",
            '(allow network-bind (local ip "localhost:*"))',
            '(allow network-inbound (local ip "localhost:*"))',
            '(allow network-outbound (remote ip "localhost:*"))',
            *[f'(deny network-outbound (remote ip "localhost:{int(p)}"))' for p in listening]]),
        *[f"(allow network* (local unix-socket {x}))" for x in socks],
        *[f"(allow network-outbound (remote unix-socket {x}))" for x in socks],
        "(deny mach-lookup " + " ".join(PDF_MACH_DENIES) + ")",
        "(deny user-preference-write)",
        *_isolation(pol, write, readable=reads, temp=False),
        "; the report pipe opened by its name (TEST_REPORT, as a runner opens any file it is given): only descriptors the",
        "; process already holds, each still in the mode it was opened in (measured 12-28)",
        '(allow file-write* (regex #"^/dev/fd/[0-9]+$"))',
        "; reads: the owner's home, /Users and /Volumes refused; its folders and the toolchain allowed again after",
        "(deny file-read* " + " ".join(f"(subpath {q(x)})" for x in dict.fromkeys(map(str, refused))) + ")",
        "(allow file-read* " + " ".join(f"(subpath {q(x)})" for x in dict.fromkeys(map(str, again))) + ")",
        "(allow file-read-metadata " + " ".join(ancestors(again)) + ")",
        *(["; the harness and the folders it is in: never written, renamed or replaced",
           "(deny file-write* " + " ".join(harness) + ")"] if harness else []),
        *(["; git's own files: never written, whatever writes them"] + [
            f'(deny file-write* (regex #"^{_literal_re(os.path.realpath(d))}/(.*/)?[.]{_anycase("git")}[^/]*(/|$)"))'
            for d in spec["no_git"]] if spec.get("no_git") else []),
        "",
    ]
    return "\n".join(lines)


def _literal_re(text: str) -> str:
    """A regex matching exactly text: a class of one for what isn't a letter, a digit or a separator (Seatbelt's regex
    doesn't take re.escape's "\\-")."""
    return "".join(c if c.isalnum() or c in "/_-" else "\\" + c if c in "^[]\\" else f"[{c}]" for c in text)


def agent_wall(spec: dict) -> str:
    """The wall around an agent whose tools are the platform's (policy.agent_wall): deny-default. The agent's own local
    listener and macOS's certificate checks (trustd) are let through: without them it doesn't run (measured 12-29)."""
    def paths(kind: str, ps) -> str:
        return " ".join(f"({kind} {q(p)})" for p in dict.fromkeys(s for x in ps for s in spellings(x)))
    system = ["/System", "/usr/lib", "/usr/share", "/private/etc", "/private/var/db/timezone", "/Library/Preferences"]
    return "\n".join([
        "(version 1)",
        "; brunna platform-run: the wall around a coding agent (generated by bin/seatbelt.py on every run; don't edit)",
        "(deny default)",
        "(allow process-fork)",
        f"(allow process-exec {paths('literal', spec['exec'])})",
        "(allow signal (target same-sandbox))",
        "(allow sysctl-read)",
        "(allow file-read-metadata)",
        "; reads: the system, its binary, its home and work folder, the relay and the Python that runs it",
        f"(allow file-read* {paths('subpath', system)} (literal \"/\") (literal \"/dev/null\") (literal \"/dev/urandom\") "
        f"(literal \"/dev/random\") {paths('literal', spec['read_files'])} {paths('subpath', spec['read'])})",
        f"(allow file-write* (literal \"/dev/null\") {paths('subpath', spec['write'])})",
        *pin_roots(spec["write"]),
        "; out: the platform's proxy and the relay's socket, nothing else",
        f"(allow network-outbound (remote ip \"localhost:{spec['port']}\") {paths('literal', [spec['socket']])})",
        "(allow system-socket)",
        '(allow network-bind (local ip "localhost:*"))',
        '(allow network-inbound (local ip "localhost:*"))',
        '(allow mach-lookup (global-name "com.apple.trustd.agent") (global-name "com.apple.trustd"))',
        "",
    ])


def test_env(env: dict) -> dict:
    """The test profile's environment on macOS: where git is Apple's /usr/bin shim, the folder of the git it stands for
    (xcrun --find, asked outside the sandbox) goes on PATH just before /usr/bin. The shim writes its cache in the user's own temp
    folder, which the profile refuses (an error line on every git call, and minutes of xcodebuild checks; measured
    12-15), and which isn't opened: the owner's own git reads that cache unsandboxed."""
    import shutil
    import subprocess
    path = env.get("PATH", "")
    found = shutil.which("git", path=path)
    if not found or pathlib.Path(found).resolve() != pathlib.Path("/usr/bin/git"):
        return env
    try:
        r = subprocess.run(["/usr/bin/xcrun", "--find", "git"], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return env
    real = pathlib.Path(r.stdout.strip()) if r.returncode == 0 else None
    if not real or not real.is_absolute() or not real.is_file():
        return env
    # just before /usr/bin, not first: its folder holds a python3 and pip3 too, which must not come before the venv's
    parts = path.split(":")
    at = parts.index("/usr/bin") if "/usr/bin" in parts else len(parts)
    return {**env, "PATH": ":".join([*parts[:at], str(real.parent), *parts[at:]])}


def service_profile(pol: dict, dirs: list[pathlib.Path], port: int | None = None) -> str:
    """A sandboxed project's own service or command job (bin/sandboxed-run): like a session of that project, not like
    cap-run. dirs = its runtime and workspace (read and write); policy.write may be written too. The bus directory
    is neither readable nor writable: agenthub send writes into the project's outbox (docs/design/bus-sender.md). Network: outbound is open: Seatbelt can't filter
    by domain, so the project's network list is not enforced at this layer (what this layer guarantees is the files,
    Keychain and processes); listening only on the port the service declares in expose.local_port, and only
    connections through localhost are accepted (not from the LAN or the tailnet directly: tailscale serve)."""
    lines = [
        "(version 1)",
        "; agent-hub: a sandboxed project's own service or job (generated by bin/seatbelt.py on every run; don't edit)",
        "(allow default)",
        "; network: outbound open (Seatbelt can't filter by domain); listening only on the declared port",
        "(deny network-bind)",
        "(deny network-inbound (local ip))",
    ]
    if port:
        # tested 10-31: bind is matched by port (0.0.0.0 gets through too); inbound per port is unreliable (listen()
        # refused on some ports, allowed on others), so inbound is localhost on any port: only the declared port can be
        # bound at all, and connections arriving on the LAN or tailnet address are not accepted (tailscale serve
        # connects through localhost)
        lines += [f'(allow network-bind (local ip "*:{int(port)}"))',
                  '(allow network-inbound (local ip "localhost:*"))']
    lines += broker_socket_rules(pol)
    # policy.write is written too; the registry index the platform CLI reads (agenthub send / complete inside a
    # service): read-only
    # a switched-on project's uv root (policy git_fence uv_root): its services and jobs keep uv's cache there, under the
    # fence's exact marker rule (git-broker.md step 4)
    uv = [pathlib.Path(r) for r in [(pol.get("git_fence") or {}).get("uv_root")] if r]
    lines += _isolation(pol, [pathlib.Path(d) for d in dirs], [*(hubconf.path(w) for w in pol["write"]), *uv],
                        [pathlib.Path(r) for r in pol.get("read") or []])
    return "\n".join(lines + [""])


# ---------- installed services (docs/design/service-ecosystem.md, step 2a) ----------
# A stranger's code reads only these of the system (an allow-list, unlike a project's profile), measured in the step's
# review: / itself as a file (every exec aborts without it), the links /etc, /var and /tmp themselves (not what they lead
# to but /private/etc), the select links /bin/sh reads, the time zone
SERVICE_SYSTEM_READ = ["/System", "/usr", "/bin", "/sbin", "/Library/Frameworks", "/private/etc", "/private/var/select",
                       "/private/var/db/timezone", "/dev"]
# inside /System, the data volume's firmlink root: the whole disk again under another name
SERVICE_SYSTEM_NOT = ["/System/Volumes/Data"]


def installed_profile(pol: dict) -> str:
    """The profile of an installed service (policy.service_policy): writes only its writable folders (no shared temp),
    reads only the system's folders above, its own folders, uv and the node it may run; outbound only to its own proxy
    (_installed_network, the profile's last network rules), no resolver, no unix socket; nothing bound or accepted. The
    shared isolation (_isolation: other processes, Keychain, mounts, launching outside, the git fence) applies too."""
    inst = pol["installed"]
    write = [pathlib.Path(w) for w in inst["write"]]
    read = [pathlib.Path(r) for r in inst["read"]]
    files = [pathlib.Path(x).resolve() for x in inst["tool_files"]]
    dirs = [pathlib.Path(x).resolve() for x in inst["tool_dirs"]]
    own = [*[w.resolve() for w in write], *[r.resolve() for r in read], *dirs]
    lines = [
        "(version 1)",
        "; brunna: an installed service (generated by bin/seatbelt.py on every run; don't edit)",
        "(allow default)",
        "; network: nothing bound or accepted; outbound at the end (its proxy only)",
        "(deny network-bind)",
        "(deny network-inbound)",
        *_isolation(pol, write, readable=read, temp=False),
        *_installed_fence(inst),
        "; its folders themselves can't be removed, renamed or replaced (by a link the next run would follow)",
        "(deny file-write* " + " ".join(f"(literal {q(pathlib.Path(x).resolve())})" for x in inst["roots"]) + ")",
        "; reads: nothing but the system's folders, its own and its tools (an allow-list: the last matching rule wins)",
        '(deny file-read* (subpath "/"))',
        "(allow file-read* (literal \"/\") (literal \"/etc\") (literal \"/var\") (literal \"/tmp\") " + " ".join(
            [*[f"(subpath {q(s)})" for s in SERVICE_SYSTEM_READ], *[f"(subpath {q(o)})" for o in own],
             *[f"(literal {q(x)})" for x in files]]) + ")",
        "(deny file-read* " + " ".join(f"(subpath {q(s)})" for s in SERVICE_SYSTEM_NOT) + ")",
        "(allow file-read-metadata " + " ".join(ancestors([*write, *read, *files, *dirs])) + ")",
        "; the raw devices of disks again (the /dev allow above would let them through)",
        f'(deny file-read* file-write* (regex #"{DISK_DEVICES}"))',
        *_installed_network(inst),
        "",
    ]
    return "\n".join(lines)


def _installed_network(inst: dict) -> list[str]:
    """Outbound only to its own proxy (step 7): no unix socket, no resolver (the proxy resolves), no remote address,
    and, as the very last network-outbound rule (measured: any network rule after it refuses every TCP connect),
    localhost:<its proxy port>. No port (the proxy isn't running for it yet): no network at all."""
    out = ["; outbound: its proxy only, nothing else (no resolver: the proxy resolves names)",
           "(deny network-outbound (remote unix-socket))",
           "(deny mach-lookup " + " ".join(PDF_MACH_DENIES[1:]) + ")",
           "(deny network-outbound (remote ip))"]
    port = inst.get("proxy_port")
    if isinstance(port, int) and 0 < port < 65536:
        out.append(f'(allow network-outbound (remote ip "localhost:{port}"))')
    return out


def _installed_fence(inst: dict) -> list[str]:
    """No .git entry (or anything below one) and no HEAD that isn't a folder, anywhere it writes but its cache (uv's
    sdists marker lives there): setup can't plant a git dir in code/ or state/ whose config the owner's prompt or
    editor would run on opening it. A tree built in the cache and moved out is matched at the rename's other end."""
    import re
    free = "".join(f" (require-not (subpath {q(pathlib.Path(x).resolve())}))" for x in inst["fence_free"])
    # in any case: git finds .GIT/HEAD through .git on a case-insensitive file system (review 11-30)
    names = "|".join(_anycase(re.escape(n)) for n in inst["fence_names"])
    files = "|".join(_anycase(re.escape(n)) for n in inst["fence_files"])
    return ["; no git dir anywhere it writes, but its cache",
            f'(deny file-write* (require-all (regex #"/({names})(/|$)"){free}))',
            f'(deny file-write* (require-all (regex #"/({files})$") (require-not (vnode-type DIRECTORY)){free}))']


def exec_installed(pol: dict, argv: list[str]):
    """isolation.py's adapter entry for an installed service: replace this process with argv under installed_profile,
    in this process's environment (the launcher's, built from nothing)."""
    import os
    os.execv(SANDBOX_EXEC, [SANDBOX_EXEC, "-p", installed_profile(pol), *argv])


# ---------- the git broker's profiles (docs/design/git-broker.md, "Step 2 build list", slice a) ----------
# P1, the git-dir writer: the names in a git dir that git runs or reads as instructions elsewhere, or that change what
# the owner's git sees, never written (each a regex below the git dir, matched in any letter case: the volume folds);
# the entries git needs stay pinned (not removed, renamed or made as a link). r2 B1, r3 S-b, open point 22.
GIT_WRITER_DENIED = ("config", "commondir", "gitdir", "shallow", "hooks(/|$)", "modules(/|$)", "remotes(/|$)",
                     "branches(/|$)", "info/attributes", "info/grafts", "objects/info/alternates",
                     "objects/info/http-alternates", "worktrees/[^/]+/(commondir|gitdir|config)",
                     # state git reads back as steps or as what to check out (defence in depth: no slice-a op writes
                     # them; slice b's broker writes the sequencer state itself; the slice's review, N2)
                     "rebase-merge(/|$)", "rebase-apply(/|$)", "sequencer(/|$)", "info/sparse-checkout",
                     "worktrees/[^/]+/(rebase-merge|rebase-apply|sequencer|info/sparse-checkout)(/|$)")
GIT_WRITER_PINS = ("objects", "objects/info", "refs", "logs", "worktrees", "info")


def _anycase(text: str) -> str:
    """A regex fragment matching text in any letter case (Seatbelt's regex has no flag for it)."""
    return "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in text)


def broker_socket_rules(pol: dict) -> list[str]:
    """No Unix socket in the git broker's folder (r1 S5: the whole folder, so a session socket too), but, for a project
    whose git goes through the platform (policy git_broker), its own service socket (r2 S5, measured: an unrelated
    socket stays reachable). A sandboxed project that isn't switched on reaches none of them (slice a's review S2,
    git-broker.md step 6a)."""
    gb = pol.get("git_broker")
    root = gb["root"] if gb else str(policy_broker_root())
    deny = "(deny network-outbound (remote unix-socket " + " ".join(f"(subpath {q(s)})" for s in spellings(root)) + "))"
    if not gb:
        return ["; the platform's git broker: none of its sockets (the project's git doesn't go through it)", deny]
    return ["; the platform's git broker: of the sockets in its folder only this project's own service socket", deny,
            "(allow network-outbound (remote unix-socket "
            + " ".join(f"(path-literal {q(s)})" for s in spellings(gb["service"])) + "))"]


def policy_broker_root() -> pathlib.Path:
    """The git broker's folder, where every project's sockets are (policy.git_broker_dir's parent)."""
    import policy
    return policy.git_broker_dir("-").parent


def exec_guard(git_paths, whose: str = "git's own") -> list[str]:
    """No program runs but git's own (r2 B1, measured in section 4): `git_paths` are its binaries, and its exec-path
    folder written with a trailing /; resolved by the caller (the broker, when it starts). Last in a profile: its allow
    names only git, so it reopens nothing else."""
    allows = []
    for p in git_paths:
        s = str(p)
        allows += [f"(subpath {q(x)})" for x in spellings(s.rstrip("/"))] if s.endswith("/") else \
                  [f"(literal {q(x)})" for x in spellings(s)]
    if not allows:
        raise ValueError(f"the exec guard needs {whose} programs")
    return [f"; the exec guard: no program runs but {whose}", "(deny process-exec)",
            "(allow process-exec " + " ".join(dict.fromkeys(allows)) + ")"]


def _no_network() -> list[str]:
    return ["; network: none at all (including localhost and unix sockets)",
            "(deny network-outbound (remote ip))",
            "(deny network-outbound (remote unix-socket))",
            "(deny network-inbound (local ip))",
            "(deny network-bind)"]


def _read_rules_present(pol: dict) -> None:
    """A git-dir writer is never built from a policy without the project's read rules (r3 S-b: such a profile put another
    project's file into the objects)."""
    missing = [k for k in ("workspace", "other_projects", "deny_read", "credentials", "credential_files") if k not in pol]
    if missing or not read_denies(pol):
        raise ValueError(f"no git-dir writer without the project's read rules (missing: {', '.join(missing) or 'all'})")


def git_dir_rules(git_dirs) -> list[str]:
    """P1's denied names and pins below each git dir (as resolved: Seatbelt matches the real path)."""
    import re
    out = ["; the git dir: no name git runs or reads as instructions; its own entries pinned"]
    for g in git_dirs:
        for d in dict.fromkeys(spellings(g)):
            base = re.escape(d)
            out.append("(deny file-write* " + " ".join(f'(regex #"^{base}/{_anycase(n)}")' for n in GIT_WRITER_DENIED)
                       + ")")
            pins = "|".join(_anycase(re.escape(n)) for n in GIT_WRITER_PINS)
            own = "|".join(_anycase(re.escape(n)) for n in names.all("repo_dir"))
            out += [f'(deny file-write-unlink (regex #"^{base}/({pins}|{own})$"))',
                    f'(deny file-write-create (require-all (regex #"^{base}/({pins}|{own})$") (vnode-type SYMLINK)))']
    return out


def git_writer_profile(pol: dict, git_dirs, readable, git_paths) -> str:
    """P1 (r2 B1, r3 S-b): writes only the request's git dir (its common dir; a linked worktree's admin dir is inside
    it), minus the names above, and nothing else: no worktree, no temp area, only the devices. Every deny of
    _isolation (mounts, raw disks, lsopen, the Keychain, other processes) and the project's own read rules, with
    `readable` its own folders (its workspace, runtime folder, policy read, and at most one bundle for one call); no
    network at all; the exec guard last. Never the fence: it must write a git dir."""
    _read_rules_present(pol)
    return "\n".join([
        "(version 1)",
        "; brunna: the git broker's git-dir writer (generated by bin/seatbelt.py for each call; don't edit)",
        "(allow default)",
        *_no_network(),
        *_isolation({**pol, "git_fence": None}, [pathlib.Path(g) for g in git_dirs], (),
                    [pathlib.Path(r) for r in readable], temp=False),
        *git_dir_rules(git_dirs),
        *exec_guard(git_paths),
        "",
    ])


def git_init_profile(pol: dict, git_dir, readable, git_paths) -> str:
    """The broker's `git init` (r1 S1, r3 S-a): P1's rules with the new repo's <real path>/.git the only writable
    folder, and without P1's denied names and pins, which init must write (config, objects, refs, info); the config op
    replaces the config whole afterwards."""
    _read_rules_present(pol)
    return "\n".join([
        "(version 1)",
        "; brunna: the git broker's init (generated by bin/seatbelt.py for each call; don't edit)",
        "(allow default)",
        *_no_network(),
        *_isolation({**pol, "git_fence": None}, [pathlib.Path(git_dir)], (), [pathlib.Path(r) for r in readable],
                    temp=False),
        *exec_guard(git_paths),
        "",
    ])


# the name resolver's socket (macOS: getaddrinfo asks mDNSResponder over it; measured 12-03: with every Unix socket
# denied, `git ls-remote https://<host>` fails with "Could not resolve host")
RESOLVER_SOCKET = "/private/var/run/mDNSResponder"


def git_fetch_profile(pol: dict, staging, readable, git_paths) -> str:
    """The git broker's fetch from another https URL (slice d; the owner's decision 2, 11-15): P1's rules with a fresh
    staging bare repo of the broker's the only writable folder (P1's denied names and pins below it), outbound IP open
    and every Unix socket denied but the name resolver's, nothing bound or accepted; the exec guard last (git's
    exec-path holds git-remote-https). Never a project's git dir, never the fence."""
    _read_rules_present(pol)
    return "\n".join([
        "(version 1)",
        "; brunna: the git broker's fetch profile (generated by bin/seatbelt.py for each call; don't edit)",
        "(allow default)",
        "; network: outbound IP open; no Unix socket but the name resolver's; nothing bound or accepted",
        "(deny network-outbound (remote unix-socket))",
        "(allow network-outbound (remote unix-socket "
        + " ".join(f"(path-literal {q(s)})" for s in spellings(RESOLVER_SOCKET)) + "))",
        "(deny network-inbound (local ip))",
        "(deny network-bind)",
        *_isolation({**pol, "git_fence": None}, [pathlib.Path(staging)], (), [pathlib.Path(r) for r in readable],
                    temp=False),
        *git_dir_rules([staging]),
        *exec_guard(git_paths),
        "",
    ])


def materialiser_profile(pol: dict, dirs, git_paths, work_dirs=()) -> str:
    """P2 (r2 B1; open point 3): the project's own service profile, the fence with it, plus the exec guard, so it runs
    only git and copies nothing itself. work_dirs: the broker's working folders below the repo's .git
    (<ws>/.git/<platform>/git-broker/, made by the broker), the one place in a .git P2 writes (git-broker.md step 4: no
    other sandbox of the project writes any)."""
    f = pol.get("git_fence")
    if f and work_dirs:
        pol = {**pol, "git_fence": {**f, "work_dirs": [str(d) for d in work_dirs]}}
    return service_profile(pol, dirs) + "\n".join(exec_guard(git_paths)) + "\n"


if __name__ == "__main__":  # seatbelt.py <project> <capability>: print the profile it would use (for debugging)
    import policy
    print(profile(policy.for_project(sys.argv[1]), sys.argv[2]))
