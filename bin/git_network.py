"""The git broker's network reads (docs/design/git-broker.md, "Step 2 build list", slice d, without its push half: the
owner's decisions 1 and 2, 11-15, and "Platform push supersedes slice d's session push"). A session's or a service's
`git fetch`, `git pull` (the fetch half; slice b's merge or rebase does the rest), `git clone <URL>` and
`git ls-remote` of a switched-on project, composed in bin/git_compose.py's Ops (this is its mixin):

Where the source goes (route): a remote's name is read from the repo's config (through the common dir's descriptor),
a URL is taken as given, and then
  - the registry's remote (the URL equal to paths.origin, owner-only; checked as brunna push checks it, git_remote.
    check_origin): the OWNER'S git, in the bare repo the platform owns (<state>/git-broker/<project>/remote.git,
    git_remote.Owned), named with --git-dir from its folder, with the broker service's own environment as far as the
    owner's git needs it to reach the remote (git_remote.owner_env: the owner's helper, agent and global config) and
    nothing from the request; git_remote.SAFE (hooks off, fsck on, ext and fd off, no submodules), only the remote's
    own protocol allowed; the broker's own refspecs: the remote's heads and tags into refs/<platform>/fetched/, pruned
    (never refs/replace/ or any other namespace). One such fetch at a time per project (fetch.lock, its own: brunna
    push's lock is left alone, and push reads only refs/remotes/origin/);
  - any other https URL (given, or a scratch repo's remote: the config op takes one whose host passes the same
    network list, git_broker.scratch_url): no redirect followed (the host checked is the one reached), the fetch
    profile (seatbelt.git_fetch_profile: P1's rules, outbound IP open, no Unix socket
    but the resolver's), the broker's from-scratch environment (no helper: an anonymous fetch), only https allowed,
    into a fresh staging bare repo of the broker's (<state>/git-broker/<project>/fetch/<id>.git), removed afterwards;
  - anything else is refused with its reason: file:// (a path runs under the project's own sandbox: slice b), ssh to
    any other host, http://, git://, ext::, fd::, a URL with credentials in it.
What the project gets: the objects it lacks, as a bundle (the source repo's `bundle create` of the tips it lacks, the
project's own tips it shares as prerequisites; out on stdout into the private temp folder), fetched by P1 with fsck
(the bundle readable for that call only); then P1's update-ref of the refs the broker computes (a remote's heads into
refs/remotes/<name>/, forced; tags unforced, a changed one refused as git does; an explicit refspec's destination in
refs/heads/ (never a checked-out branch), refs/tags/ or refs/remotes/, fast-forward unless +), and FETCH_HEAD written
by the broker through the git dir's descriptor. The owner side's own words never reach the caller: a failure there is
classified (git_remote.classify) and said in the platform's words.

Not served (said with the way): a shallow or partial fetch, submodules, several remotes at once, a source ref outside
refs/heads/ and refs/tags/, `remote show/prune/update`; `push` (brunna push: platform-push.md).
"""
from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import os
import pathlib
import re
import secrets
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import git_allow  # noqa: E402
import git_broker as gb  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402

_ = i18n.domain(__file__)

HEX = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
REF_TAIL = re.compile(r"[A-Za-z0-9._/-]{1,200}")
HTTPS = re.compile(r"(?i:https)://([A-Za-z0-9.-]+)(:[0-9]{1,5})?(/[^\s@]*)?")
NO_ORIGIN = ("(native)",)


def fetched_ns() -> str:
    return names.repo_ref("fetched")


def looks_like_url(arg: str) -> bool:
    return "://" in arg or arg.startswith(("ext::", "fd::")) or bool(re.match(r"^[^/]+:", arg))


def ref_ok(ref: str) -> bool:
    tail = ref.split("/", 2)[-1] if ref.startswith("refs/") else ref
    return bool(REF_TAIL.fullmatch(ref)) and ".." not in ref and "//" not in ref and not ref.endswith(("/", ".lock")) \
        and not any(p.startswith(".") for p in ref.split("/")) and bool(tail)


class LocalUpstream(Exception):
    """The branch's upstream is in this repo (branch.<name>.remote = .)."""


@dataclasses.dataclass
class Source:
    kind: str            # "origin": the registry's remote, the owner's git; "https": the fetch profile
    url: str             # what git is given
    label: str           # what the caller sees
    remote: str | None   # the remote's name, when one was named (its tracking refs)


@dataclasses.dataclass
class Update:
    dst: str
    new: str
    force: bool
    src: str             # the remote's ref (refs/heads/x, refs/tags/t)


class Side:
    """Where the network git runs: the owner's git in the owned repo, or the fetch profile in a staging repo."""

    def __init__(self, ops, kind: str, repo: pathlib.Path, env: dict, argv0: list[str], extra: list[str]):
        self.ops, self.kind, self.repo, self.env, self.argv0, self.extra = ops, kind, repo, env, argv0, extra

    def git(self, args: list[str], *, input: bytes | None = None, stdout=None):
        import git_remote
        left = self.ops.deadline - time.monotonic()
        if left <= 0:
            raise self.ops.timed_out()
        argv = [*self.argv0, "--git-dir", str(self.repo), *self.extra, *args]
        try:
            r = git_remote.run_owned(argv, self.repo.parent if self.kind == "origin" else self.repo, self.env,
                                     timeout=left, input=input, stdout=stdout)
        except subprocess.TimeoutExpired:
            raise self.ops.timed_out() from None
        from git_compose import Result
        return Result(r.returncode, r.stdout or b"", r.stderr or b"")

    def failed(self, what: str, r) -> gb.Answer:
        """A failure, said in the platform's words for the owner's side (its own words may hold what the owner's
        helper or ssh said), git's own for the fetch profile's (nothing of the owner's is in it)."""
        raw = r.err.decode("utf-8", errors="replace")
        if self.kind != "origin":
            raw = raw.replace(str(self.repo), "<staging>")
            return gb.Answer(raw.strip()[-2000:] or _("git {what} failed (exit {code})", what=what, code=r.code), 128)
        import git_remote
        if re.search(r"fsck|hasDotgit|bad object|invalid object", raw, re.I):
            why = _("the remote's objects failed git's checks")
        else:
            why = git_remote.class_reason(git_remote.classify(raw)[1])
        self.ops.b.log({"project": self.ops.ctx.get("project"), "sub": self.ops.sub, "path": "network",
                        "owner_side": what, "class": git_remote.classify(raw)[1], "exit": r.code})
        return gb.Answer(_("git {what} from the registry's remote failed: {why}", what=what, why=why), 128)


class Network:
    """Ops' network forms (op_fetch_net, op_pull_net, op_clone_net, op_ls_remote)."""

    # ---------- where ----------

    def net_deadline(self) -> None:
        self.deadline = time.monotonic() + gb.setting("long_timeout_s", 1800)

    def cfg(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        if self.ctx.get("common") is None:
            return out
        for k, v in self.config_pairs():
            out.setdefault(_cfg_key(k), []).append(v or "")
        return out

    def upstream(self) -> tuple[str | None, str | None]:
        """(branch.<current>.remote, branch.<current>.merge), each None when unset."""
        ref, _c = self.head()
        if not ref or not ref.startswith("refs/heads/"):
            return None, None
        b = ref[len("refs/heads/"):]
        c = self.cfg()
        rem = (c.get(_cfg_key(f"branch.{b}.remote")) or [None])[-1]
        merge = (c.get(_cfg_key(f"branch.{b}.merge")) or [None])[-1]
        return rem, merge

    def source(self, arg: str | None) -> Source:
        """The caller's remote or URL, routed (the URL git is given always comes from the registry or as typed)."""
        if arg is not None and looks_like_url(arg):
            return self.route(arg, None)
        if self.ctx.get("common") is None:
            raise gb.Answer(_("fatal: not a git repository (a remote's name needs a repo; give a URL)"), 128)
        name = arg
        if name is None:
            name = self.upstream()[0] or "origin"
        if name == ".":
            raise LocalUpstream()
        if not REMOTE_NAME.fullmatch(name) or ".." in name or name.endswith(".lock"):
            raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                "{name} isn't a remote's name", name=name))))
        urls = self.cfg().get(_cfg_key(f"remote.{name}.url")) or []
        if not urls:
            raise gb.Answer(_("fatal: '{name}' does not appear to be a git repository (no remote of that name); nothing "
                              "was run", name=name), 128)
        return self.route(urls[0], name)   # git fetches from a remote's first url

    def route(self, url: str, remote: str | None) -> Source:
        import git_remote
        origin = ((self.ctx["doc"].get("paths") or {}).get("origin") or "").strip()
        if origin and origin not in NO_ORIGIN and url.strip() == origin:
            writes = {}
            for n, d in self.b.projects().items():
                if (d.get("enforce") or {}).get("sandbox") is True:
                    writes.update({str(r): r for r in gb.project_roots({**d, "name": n})})
            try:
                checked = git_remote.check_origin(origin, writes)
            except git_remote.Refused as e:
                raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                    "the registry's remote isn't one the platform's git reaches ({why})", why=str(e))))) from None
            return Source("origin", checked, origin, remote)
        low = url.lower()
        if (m := HTTPS.fullmatch(url)):
            host = m.group(1).lower().rstrip(".")
            if not self.host_allowed(host):
                raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=_(
                    "{host} isn't in {project}'s network list (the registry's network, which the owner sets)",
                    host=host, project=self.ctx["project"]))))
            return Source("https", url, url, remote)
        if low.startswith("https://"):
            why = _("{url}: an https URL with credentials or spaces in it isn't fetched", url=url)
        elif low.startswith("file://"):
            why = _("file:// isn't served: name the path itself (git fetch <path>), which is read under your own sandbox")
        elif low.startswith(("ext::", "fd::")):
            why = _("{url} runs a program", url=url)
        elif low.startswith("http://"):
            why = _("plain http isn't served: https only")
        elif low.startswith("git://"):
            why = _("git:// isn't served: https only")
        elif low.startswith("ssh://") or re.match(r"^[^/]+:", url):
            why = _("ssh is served only to the registry's remote ({origin})", origin=origin or _("none declared"))
        else:
            why = _("{url} isn't a remote the platform's git fetches from", url=url)
        raise gb.Answer(git_allow.message(git_allow.Call(git_allow.REFUSED, reason=why)))

    def host_allowed(self, host: str) -> bool:
        return host_allowed(host, self.ctx["pol"].get("network") or [])

    def owner_schemes(self, src: Source, env: dict, repo: pathlib.Path) -> list[str]:
        """The protocols the owner's git may use for the registry's remote: the URL's own, and the one the owner's own
        url.<base>.insteadOf rewrites it to (ls-remote --get-url, no network)."""
        import git_remote

        def scheme(u: str) -> str:
            return "file" if git_remote.local_origin(u) else (u.split("://", 1)[0].lower() if "://" in u else "ssh")
        out = [scheme(src.url)]
        try:
            r = git_remote.run_owned(["git", "--git-dir", str(repo), "ls-remote", "--get-url", "--", src.url],
                                     repo.parent, env, timeout=max(1.0, min(30.0, self.deadline - time.monotonic())))
            got = (r.stdout or b"").decode("utf-8", errors="replace").strip()
            if r.returncode == 0 and got and "\n" not in got:
                out.append(scheme(got))
        except subprocess.TimeoutExpired:
            pass
        return [x for x in dict.fromkeys(out) if re.fullmatch(r"[a-z][a-z0-9+.-]{0,20}", x) and x not in ("ext", "fd")]

    @contextlib.contextmanager
    def network(self, src: Source):
        """The side the network git runs on, for this call."""
        import git_remote
        import seatbelt
        proj = self.ctx["project"]
        d = self.b.root / proj
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        if src.kind == "origin":
            env = git_remote.owner_env()
            fd = os.open(d / "fetch.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= self.deadline:
                            raise self.timed_out() from None
                        time.sleep(0.1)
                owned = git_remote.Owned(d / "remote.git", env)
                try:
                    owned.init()
                except git_remote.Refused:
                    raise gb.Answer(_("the platform's own repo for {project}'s remote can't be set up; nothing was run",
                                      project=proj)) from None
                # only the protocol of the URL the registry declares, and the one the owner's insteadOf makes of it
                allow = [x for sc in self.owner_schemes(src, env, owned.repo) for x in ("-c", f"protocol.{sc}.allow=always")]
                yield Side(self, "origin", owned.repo, env, ["git"],
                           [*git_remote.SAFE, "-c", "protocol.allow=never", *allow])
            finally:
                os.close(fd)
            return
        stage = d / "fetch" / f"{secrets.token_hex(8)}.git"
        stage.parent.mkdir(parents=True, exist_ok=True)
        try:
            env = {"PATH": "/usr/bin:/bin", "HOME": str(self.b.etc / "home"), "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_CONFIG_GLOBAL": os.devnull, "LANG": "C"}
            r = git_remote.run_owned([self.b.git, "init", "-q", "--bare", "--template=", str(stage)], stage.parent, env,
                                     timeout=60)
            if r.returncode:
                raise gb.Answer(_("the platform's staging repo can't be made; nothing was run"))
            with open(stage / "config", "a", encoding="utf-8") as f:
                f.write(git_remote.config_text(list(git_remote.OWNED_CONFIG)))
            prof = seatbelt.git_fetch_profile(self.ctx["pol"], stage, self.ctx["readable"], self.b.git_paths)
            ca = ["-c", f"http.sslCAInfo={self.b.https_ca}"] if getattr(self.b, "https_ca", None) else []
            yield Side(self, "https", stage, self.b.env({}), [gb.SANDBOX_EXEC, "-p", prof, self.b.git],
                       [*self.b.hardened(), *git_remote.SAFE, "-c", "protocol.allow=never", "-c",
                        "protocol.https.allow=always", "-c", "credential.helper=", "-c", "http.followRedirects=false",
                        *ca])
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    # ---------- the remote's tips, and bringing what the project lacks ----------

    def remote_tips(self, side: Side, src: Source) -> dict[str, str]:
        """The remote's heads and tags ({refs/heads/x | refs/tags/t: object}), fetched into the side's repo under the
        broker's own namespace, pruned."""
        ns = fetched_ns()
        r = side.git(["fetch", "-q", "--prune", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--",
                      src.url, f"+refs/heads/*:{ns}/heads/*", f"+refs/tags/*:{ns}/tags/*"])
        if r.code:
            raise side.failed("fetch", r)
        r = side.git(["for-each-ref", "--format=%(objectname) %(refname)", f"{ns}/"])
        if r.code:
            raise side.failed("for-each-ref", r)
        out = {}
        for line in r.text.splitlines():
            oid, _sp, ref = line.partition(" ")
            if HEX.fullmatch(oid) and ref.startswith(ns + "/"):
                out["refs/" + ref[len(ns) + 1:]] = oid
        return out

    def remote_head(self, side: Side, src: Source) -> str | None:
        """The branch the remote's HEAD names (ls-remote --symref), None when it names none."""
        r = side.git(["ls-remote", "--symref", "--", src.url, "HEAD"])
        if r.code:
            raise side.failed("ls-remote", r)
        for line in r.text.splitlines():
            left, _t, name = line.partition("\t")
            if name == "HEAD" and left.startswith("ref: refs/heads/"):
                return left[len("ref: refs/heads/"):]
        return None

    def project_tips(self) -> dict[str, str]:
        if self.ctx.get("common") is None:
            return {}
        r = self.ok(self.p1("for-each-ref", "--format=%(objectname) %(refname)"), "for-each-ref")
        out = {}
        for line in r.text.splitlines():
            oid, _sp, ref = line.partition(" ")
            if HEX.fullmatch(oid):
                out[ref] = oid
        return out

    def present(self, oids, where) -> set[str]:
        """Of these objects, the ones a repo has (cat-file --batch-check; where: the project's P1, or a side)."""
        oids = sorted({o for o in oids if HEX.fullmatch(o)})
        if not oids:
            return set()
        data = ("\n".join(oids) + "\n").encode()
        if where is None:
            r = self.ok(self.p1("cat-file", "--batch-check", stdin=data), "cat-file")
        else:
            r = where.git(["cat-file", "--batch-check"], input=data)
            if r.code:
                raise where.failed("cat-file", r)
        return {line.split(" ", 1)[0] for line in r.text.splitlines() if line and not line.endswith(" missing")}

    def bring(self, side: Side, tips: dict[str, str], wanted: set[str], mine: dict[str, str]) -> None:
        """The objects of `wanted` (remote refs) the project lacks, in one bundle from the side, fetched by P1 (fsck
        on, the bundle readable for that call only)."""
        need = {ref: tips[ref] for ref in wanted}
        lacking = set(need.values()) - self.present(need.values(), None)
        if not lacking:
            return
        ns = fetched_ns()
        positives = sorted({f"{ns}/{ref[len('refs/'):]}" for ref, oid in need.items() if oid in lacking})
        negatives = sorted(self.present(set(mine.values()), side))
        work = self.b.work()
        bundle = work / "in.bundle"
        try:
            with open(bundle, "wb") as fh:
                r = side.git(["bundle", "create", "-q", "-", "--stdin"],
                             input=("\n".join([*positives, *(f"^{o}" for o in negatives)]) + "\n").encode(), stdout=fh)
            if r.code:
                raise side.failed("bundle", r)
            r = self.p1("fetch", "-q", "--no-write-fetch-head", "--no-tags", str(bundle), *positives,
                        readable=(str(bundle),))
            if r.code:
                err = r.err.replace(os.fsencode(str(bundle)), b"<bundle>").decode("utf-8", errors="replace").strip()
                raise gb.Answer(_("the fetched objects weren't taken in ({why}); nothing was changed", why=err[-600:]),
                                128)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def apply(self, updates: list[Update], mine: dict[str, str], msg: str, prune: list[str] = ()) -> tuple[list, list]:
        """The ref updates P1 makes, all or none: (what was done, what was rejected), each (status, Update, old)."""
        done, rejected, lines = [], [], []
        used = None
        for u in updates:
            old = mine.get(u.dst)
            if old == u.new:
                done.append(("same", u, old))
                continue
            if old and not u.force:
                if u.dst.startswith("refs/tags/"):
                    rejected.append(("clobber", u, old))
                    continue
                if not self.ancestor(old, u.new):
                    rejected.append(("non-ff", u, old))
                    continue
            if u.dst.startswith("refs/heads/"):
                self.commit_ok(u.new)   # B2, as a branch written by name (update-ref, branch)
                used = self.used_branches() if used is None else used
                if u.dst in used:
                    rejected.append(("checked-out", u, old))
                    continue
            forced = bool(old) and u.force and not self.ancestor(old, u.new)
            done.append(("forced" if forced else ("new" if not old else "ff"), u, old))
            lines.append(f"update {u.dst} {u.new} {old or '0' * len(u.new)}\n")
        for ref in prune:
            lines.append(f"delete {ref} {mine[ref]}\n")
            done.append(("deleted", Update(ref, mine[ref], True, ""), mine[ref]))
        self.update_refs(lines, msg)
        return done, rejected

    def summary(self, label: str, done, rejected) -> None:
        if self.has("-q", "--quiet"):
            for _k, u, _o in rejected:
                self.say(_(" ! [rejected] {src} -> {dst}", src=_short(u.src), dst=_short(u.dst)))
            return
        shown = [x for x in done if x[0] != "same"] + rejected
        if not shown:
            return
        lines = [f"From {label}"]
        for kind, u, old in shown:
            s, d = _short(u.src), _short(u.dst)
            if kind == "new":
                what = " * [new tag]" if u.dst.startswith("refs/tags/") else " * [new branch]"
                lines.append(f"{what:<20} {s:<12} -> {d}")
            elif kind == "ff":
                lines.append(f"   {old[:7]}..{u.new[:7]}  {s:<12} -> {d}")
            elif kind == "forced":
                lines.append(f" + {old[:7]}...{u.new[:7]} {s:<12} -> {d}  (forced update)")
            elif kind == "deleted":
                lines.append(f" - {'[deleted]':<17} {'(none)':<12} -> {d}")
            else:
                why = {"clobber": "would clobber existing tag", "non-ff": "non-fast-forward",
                       "checked-out": "checked out here"}[kind]
                lines.append(f" ! {'[rejected]':<17} {s:<12} -> {d}  ({why})")
        self.say("\n".join(lines))

    def fetch_head(self, label: str, entries: list[tuple[str, str, bool]]) -> None:
        """FETCH_HEAD, written by the broker (r1 S2): (remote ref, object, for merge), merge candidates first."""
        if self.has("--no-write-fetch-head") or self.ctx.get("git_dir") is None:
            return
        out = []
        for ref, oid, merge in sorted(entries, key=lambda e: not e[2]):
            kind = "tag" if ref.startswith("refs/tags/") else "branch"
            out.append(f"{oid}\t{'' if merge else 'not-for-merge'}\t{kind} '{_short(ref)}' of {label}\n")
        self.write_state({"FETCH_HEAD": "".join(out).encode()})

    # ---------- the refspecs of a fetch ----------

    def specs(self, args: list[str], tips: dict[str, str], src: Source) -> list[Update]:
        """The caller's refspecs against the remote's tips: [Update]; a source without a destination updates the
        remote's tracking ref (git's opportunistic update) when a remote's name was given, else only FETCH_HEAD
        (dst "")."""
        cur, _c = self.head()
        out = []
        for spec in args:
            force = spec.startswith("+")
            s, colon, dst = spec.lstrip("+").partition(":")
            if "*" in s or "*" in dst:
                if s.count("*") != 1 or dst.count("*") != 1 or not s.endswith("/*") or not dst.endswith("/*") \
                        or not s.startswith(("refs/heads/", "refs/tags/")):
                    raise gb.Answer(_("fetch {spec}: a pattern is served only as refs/heads/…/* or refs/tags/…/* to "
                                      "a destination ending in /*; nothing was run", spec=spec))
                pre, dpre = s[:-1], dst[:-1]
                for ref in sorted(tips):
                    if ref.startswith(pre):
                        out.append(self.dest(Update(dpre + ref[len(pre):], tips[ref], force, ref), cur))
                continue
            if not s:
                raise gb.Answer(_("fetch {spec}: deleting through a fetch isn't served; nothing was run", spec=spec))
            cands = [s] if s.startswith("refs/") else [f"refs/tags/{s}", f"refs/heads/{s}"]   # git's order
            ref = next((c for c in cands if c in tips), None)
            if ref is None:
                if s.startswith("refs/") and not s.startswith(("refs/heads/", "refs/tags/")):
                    raise gb.Answer(_("fetch {ref}: only the remote's branches and tags are fetched; nothing was run",
                                      ref=s))
                raise gb.Answer(_("fatal: couldn't find remote ref {ref}; nothing was run", ref=s), 128)
            if colon and dst:
                if not dst.startswith("refs/"):
                    dst = ("refs/tags/" if ref.startswith("refs/tags/") else "refs/heads/") + dst
                out.append(self.dest(Update(dst, tips[ref], force, ref), cur))
            elif src.remote and ref.startswith("refs/heads/"):
                out.append(Update(f"refs/remotes/{src.remote}/{ref[len('refs/heads/'):]}", tips[ref], True, ref))
            else:
                out.append(Update("", tips[ref], False, ref))
        return out

    def dest(self, u: Update, cur: str | None) -> Update:
        if not ref_ok(u.dst) or not u.dst.startswith(("refs/heads/", "refs/tags/", "refs/remotes/")) or u.dst == cur:
            raise gb.Answer(_("fetch into {ref} isn't served: only refs/heads/ (not the checked-out branch), refs/tags/ "
                              "and refs/remotes/; nothing was run", ref=u.dst))
        return u

    def tracking(self, src: Source, tips: dict[str, str]) -> list[Update]:
        return [Update(f"refs/remotes/{src.remote}/{ref[len('refs/heads/'):]}", oid, True, ref)
                for ref, oid in sorted(tips.items()) if ref.startswith("refs/heads/") and ref != "refs/heads/HEAD"]

    @staticmethod
    def tags(tips: dict[str, str]) -> list[Update]:
        return [Update(ref, oid, False, ref) for ref, oid in sorted(tips.items()) if ref.startswith("refs/tags/")]

    # ---------- the forms ----------

    def op_fetch_net(self) -> int:
        self.net_deadline()
        pos = list(self.call.pos)
        try:
            src = self.source(pos[0] if pos else None)
        except LocalUpstream:
            if pos:
                raise gb.Answer(_("fetch from . isn't served: move a branch with git branch -f or git update-ref; "
                                  "nothing was run")) from None
            return 0   # the upstream is a branch of this repo: nothing to fetch (git says nothing either)
        if self.has("-p", "--prune") and len(pos) > 1:
            raise gb.Answer(_("--prune with a refspec isn't served: prune with git fetch --prune <remote>; nothing was "
                              "run"))
        if not src.remote:
            for o in ("-p", "--prune"):
                if self.has(o):
                    raise gb.Answer(_("--prune needs a remote's name (a URL has no tracking refs); nothing was run"))
        mine = self.project_tips()
        with self.network(src) as side:
            tips = self.remote_tips(side, src)
            explicit = pos[1:]
            if explicit:
                updates = self.specs(explicit, tips, src)
                merge = {u.src for u in updates}
            elif src.remote:
                updates = self.tracking(src, tips)
                rem, up = self.upstream()
                merge = {up} if up and rem == src.remote else set()
            else:
                head = self.remote_head(side, src)
                if head is None or f"refs/heads/{head}" not in tips:
                    raise gb.Answer(_("fatal: the remote's HEAD names no branch: name one; nothing was run"), 128)
                updates = [Update("", tips[f"refs/heads/{head}"], False, f"refs/heads/{head}")]
                merge = {f"refs/heads/{head}"}
            if src.remote and not self.has("-n", "--no-tags") and (not explicit or self.has("-t", "--tags")):
                updates += self.tags(tips)
            elif self.has("-t", "--tags"):
                updates += self.tags(tips)
            updates = list({(u.src, u.dst): u for u in updates}.values())
            prune = []
            if src.remote and self.has("-p", "--prune") and not explicit:
                pre = f"refs/remotes/{src.remote}/"
                prune = sorted(r for r in mine if r.startswith(pre) and r != pre + "HEAD"
                               and f"refs/heads/{r[len(pre):]}" not in tips)
            self.bring(side, tips, {u.src for u in updates}, mine)
        done, rejected = self.apply([u for u in updates if u.dst], mine, f"fetch {src.remote or src.label}",
                                    prune=prune)
        self.fetch_head(src.label, [(u.src, u.new, u.src in merge) for u in updates])
        self.summary(src.label, done, rejected)
        return 1 if rejected else 0

    def op_pull_net(self) -> int:
        self.net_deadline()
        pos = list(self.call.pos)
        rem, merge = self.upstream()
        if not pos:
            if not rem or not merge:
                raise gb.Answer(_("There is no tracking information for the current branch: name the remote and the "
                                  "branch (git pull <remote> <branch>); nothing was run"), 1)
            if rem == ".":   # a local upstream: no network, git merges or rebases onto the branch
                _r, cur = self.head()
                return self.pull_into(self.must(merge), merge[len("refs/heads/"):], ".", cur)
            src, ref = self.source(rem), merge
        else:
            if pos[0] == "." and len(pos) > 1:   # git pull . <branch>: a branch of this repo, no network
                b = pos[1] if pos[1].startswith("refs/") else f"refs/heads/{pos[1]}"
                return self.pull_into(self.must(b), b.removeprefix("refs/heads/"), ".")
            src = self.source(pos[0])
            if len(pos) > 1:
                b = pos[1]
                if b.startswith("refs/") and not b.startswith("refs/heads/"):
                    raise gb.Answer(_("pull takes a branch of the remote's; nothing was run"))
                ref = b if b.startswith("refs/") else f"refs/heads/{b}"
            elif src.remote and src.remote == rem and merge:
                ref = merge
            else:
                raise gb.Answer(_("You asked to pull from the remote '{remote}', but did not specify a branch: name it "
                                  "(git pull {remote} <branch>); nothing was run", remote=pos[0]), 1)
        mine = self.project_tips()
        with self.network(src) as side:
            tips = self.remote_tips(side, src)
            if ref not in tips:
                raise gb.Answer(_("fatal: couldn't find remote ref {ref}; nothing was run", ref=ref), 128)
            updates = [Update(f"refs/remotes/{src.remote}/{ref[len('refs/heads/'):]}" if src.remote else "",
                              tips[ref], True, ref)]
            self.bring(side, tips, {ref}, mine)
        self.apply([u for u in updates if u.dst], mine, f"pull {src.remote or src.label}")
        self.fetch_head(src.label, [(ref, tips[ref], True)])
        return self.pull_into(tips[ref], ref[len("refs/heads/"):], src.label)

    def op_clone_net(self) -> int:
        self.net_deadline()
        pos = list(self.call.pos)
        src = self.route(pos[0], None)
        name = pos[1] if len(pos) > 1 else \
            (src.label.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1].removesuffix(".git") or "repo")
        target = pathlib.Path(os.path.abspath(self.ctx["cwd"] / name))
        if os.path.lexists(target) and (not target.is_dir() or target.is_symlink() or any(target.iterdir())):
            raise gb.Answer(_("fatal: destination path '{name}' already exists and is not an empty directory; nothing "
                              "was run", name=name), 128)
        self.scratch_place(target)
        if not self.has("-q", "--quiet"):
            self.say(_("Cloning into '{name}'...", name=name))
        from git_compose import Fail
        with self.network(src) as side:
            tips = self.remote_tips(side, src)
            head = self.remote_head(side, src) if tips else None
            branches = {r[len("refs/heads/"):]: o for r, o in tips.items() if r.startswith("refs/heads/")}
            want = self.opt("-b", "--branch")
            if want and want not in branches:
                raise gb.Answer(_("fatal: Remote branch {name} not found in upstream origin; nothing was run",
                                  name=want), 128)
            real = self.made_repo(target)
            try:
                updates = [Update(f"refs/remotes/origin/{r[len('refs/heads/'):]}", o, True, r)
                           for r, o in sorted(tips.items()) if r.startswith("refs/heads/") and r != "refs/heads/HEAD"]
                if not self.has("--no-tags"):
                    updates += self.tags(tips)
                self.bring(side, tips, {u.src for u in updates}, {})
            except gb.Answer as a:
                raise Fail(_("{why}\nthe repo was made at {path} and left without the remote's history: remove it, then "
                             "clone again", why=str(a), path=real), a.code) from None
        try:
            self.apply(updates, {}, f"clone: from {src.label}")
            if src.kind == "origin":
                self.config([["remote.origin.url", src.label],
                             ["remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"]])
        except gb.Answer as a:
            raise Fail(_("{why}\nthe repo was made at {path} without a checkout", why=str(a), path=real),
                       a.code) from None
        branch = want or (head if head in branches else next(iter(sorted(branches)), None))
        if branch is None:
            self.say(_("warning: You appear to have cloned an empty repository."))
            return 0
        self.checkout_cloned(branch, branches[branch], src.label)
        return 0

    def op_ls_remote(self) -> int:
        self.net_deadline()
        pos = list(self.call.pos)
        try:
            src = self.source(pos[0] if pos else None)
        except LocalUpstream:
            raise gb.Answer(_("the upstream is a branch of this repo: list its refs with git show-ref; nothing was "
                              "run")) from None
        if self.has("--get-url"):
            self.echo((src.label + "\n").encode())
            return 0
        flags = [o for o, _v in self.call.opts if o != "--get-url"]
        with self.network(src) as side:
            r = side.git(["ls-remote", *flags, "--", src.url, *pos[1:]])
        if r.code and not (r.code == 2 and self.has("--exit-code")):
            raise side.failed("ls-remote", r)
        self.echo(r.out)
        return r.code


def host_allowed(host: str, network) -> bool:
    """The fetch profile reaches only what the project's sessions may: its policy's network list (the platform's
    domains and the registry's network), a name or its subdomain; "*.x" as x's subdomains. The broker's config op
    asks the same of a scratch repo's remote (git_broker.scratch_url)."""
    for entry in network:
        e = str(entry).lower().strip().rstrip(".")
        if e.startswith("*."):
            if host.endswith(e[1:]):
                return True
        elif e and (host == e or host.endswith("." + e)):
            return True
    return False


def _short(ref: str) -> str:
    for p in ("refs/heads/", "refs/tags/", "refs/remotes/"):
        if ref.startswith(p):
            return ref[len(p):]
    return ref


def _cfg_key(key: str) -> str:
    """A config key as git lists it: section and name lowercased, a subsection as written."""
    section, _s, rest = key.partition(".")
    sub, _d, name = rest.rpartition(".")
    return ".".join(filter(None, (section.lower(), sub, name.lower())))
