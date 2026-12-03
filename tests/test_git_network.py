"""The git broker, slice d (docs/design/git-broker.md, "Step 2 build list", "Slice d as built"): the network reads, under
the real Seatbelt profiles with real git, through the platform's `git` from inside the project's own fenced service
profile (and once each over the session socket). Every refused probe has a positive control that lands.

Two kinds of remote, neither a hole in the URL rule: the registry's remote as a bare repo the throwaway platform owns
(a local paths.origin, allowed as brunna push allows it), and an https server on 127.0.0.1 in front of `git
http-backend` with a throwaway CA, trusted only in the owner's temp global config and, for the fetch profile, handed to
the broker (Broker.https_ca), never through the wrapper. Every owner-side git is recorded at its start points
(git_remote.run_owned, run_git). Skipped where the sandbox doesn't fence git dirs (Linux's Landlock).

    bin/run-tests   (or brunna test)
"""
import base64
import http.server
import os
import pathlib
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "bin"))

import git_allow  # noqa: E402
import git_remote  # noqa: E402
import names  # noqa: E402
import seatbelt  # noqa: E402
from test_git_broker import CONNECT, FENCED, PY, SOCKET_VAR, WRAPPER, Fixture, listen_unix, plain_env  # noqa: E402

REAL_TEMP_ROOTS = git_remote.temp_roots
USER, PASSWORD = "owner", "s3cret-0a1b"
CANARY = "X-Brunna-Canary: c4n4ry"


def make_tls(d: pathlib.Path) -> pathlib.Path:
    """A throwaway CA and a server certificate for 127.0.0.1 in d (openssl), for one test."""
    d.mkdir(parents=True, exist_ok=True)
    run = lambda *a: subprocess.run(["openssl", *a], cwd=d, capture_output=True, check=True)  # noqa: E731
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "2",
        "-subj", "/CN=brunna test ca", "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign")
    run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "srv.key", "-out", "srv.csr", "-subj", "/CN=127.0.0.1")
    (d / "ext.cnf").write_text("subjectAltName=IP:127.0.0.1,DNS:localhost\nextendedKeyUsage=serverAuth\n")
    run("x509", "-req", "-in", "srv.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out",
        "srv.pem", "-days", "2", "-extfile", "ext.cnf")
    return d


class Server:
    """git http-backend over https on 127.0.0.1: paths under /private/ need the owner's basic auth; /redir/<path> is
    redirected to https://localhost:<port>/<path> (another host name, on the same certificate); every request's
    headers and path are recorded."""

    def __init__(self, root: pathlib.Path, tls: pathlib.Path):
        self.root, self.headers, self.paths, self.tls = root, [], [], tls
        want = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def go(self):
                outer.headers.append(dict(self.headers.items()))
                outer.paths.append(self.path)
                path, _q, query = self.path.partition("?")
                if path.startswith("/redir/"):
                    self.send_response(302)
                    self.send_header("Location", f"https://localhost:{outer.httpd.server_port}{self.path[6:]}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if path.startswith("/private/") and self.headers.get("Authorization") != want:
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Basic realm="t"')
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
                       "GIT_PROJECT_ROOT": str(root), "GIT_HTTP_EXPORT_ALL": "1", "REQUEST_METHOD": self.command,
                       "PATH_INFO": path, "QUERY_STRING": query, "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                       "CONTENT_LENGTH": str(len(body)), "REMOTE_ADDR": "127.0.0.1",
                       "GIT_PROTOCOL": self.headers.get("Git-Protocol", "")}
                r = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True)
                head, _sep, payload = r.stdout.partition(b"\r\n\r\n")
                status, hs = 200, []
                for line in head.decode(errors="replace").splitlines():
                    k, _c, v = line.partition(":")
                    if k.lower() == "status":
                        status = int(v.strip().split()[0])
                    elif k:
                        hs.append((k, v.strip()))
                self.send_response(status)
                for k, v in hs:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = go

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tls / "srv.pem", tls / "srv.key")
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"https://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Base(Fixture):
    """pa's registry remote: a bare repo of the throwaway platform's (remote.git) with main (r) and a tag v1."""

    def setUp(self):
        super().setUp()
        self.calls = []
        run_owned, run_git = git_remote.run_owned, git_remote.run_git
        for p in (mock.patch.object(git_remote, "temp_roots", lambda: [
                      r for r in REAL_TEMP_ROOTS() if not self.tmp.is_relative_to(r.resolve())]),
                  mock.patch.object(git_remote, "run_owned", lambda argv, cwd, env, **kw: (
                      self.calls.append((list(argv), str(cwd), dict(env))), run_owned(argv, cwd, env, **kw))[1]),
                  mock.patch.object(git_remote, "run_git", lambda argv, cwd, env, **kw: (
                      self.calls.append((list(argv), str(cwd), dict(env))), run_git(argv, cwd, env, **kw))[1])):
            p.start()
            self.addCleanup(p.stop)
        self.remote = self.tmp / "srv" / "remote.git"
        self.remote.parent.mkdir()
        self.owner_git("init", "-q", "--bare", "-b", "main", str(self.remote), cwd=self.tmp)
        self.seed = self.tmp / "seed"
        self.owner_git("init", "-q", "-b", "main", str(self.seed), cwd=self.tmp)
        (self.seed / ".gitignore").write_text(".hub-run/\nlnk\n")
        self.owner_git("add", ".gitignore", cwd=self.seed)
        self.r1 = self.seed_commit("r", "remote\n", "r1")
        self.owner_git("tag", "v1", cwd=self.seed)
        self.publish("main", "--tags")
        self.docs["pa"]["paths"]["origin"] = str(self.remote)

    def seed_commit(self, path, text, msg):
        (self.seed / path).parent.mkdir(parents=True, exist_ok=True)
        (self.seed / path).write_text(text)
        self.owner_git("add", path, cwd=self.seed)
        self.owner_git("commit", "-q", "-m", msg, cwd=self.seed)
        return self.owner_git("rev-parse", "HEAD", cwd=self.seed).stdout.strip()

    def publish(self, *refs, to=None):
        self.owner_git("push", "-q", "-f", str(to or self.remote), *refs, cwd=self.seed)

    def repo(self, with_remote=True):
        """pa's repo made by the broker, its main reset by the owner to the remote's r1, and (as the owner) its remote
        named origin. (A local remote given as a path is slice b's path form, read under the project's own sandbox:
        the registry's remote is reached by its name here, and as a URL in Https.)"""
        self.made()
        self.owner_git("fetch", "-q", str(self.remote), "main")
        self.owner_git("reset", "-q", "--hard", "FETCH_HEAD")
        if with_remote:
            self.owner_git("remote", "add", "origin", str(self.remote))

    def ok(self, *args, cwd=None, **kw):
        r = self.wrapped(*args, cwd=cwd, **kw)
        self.assertEqual(r.returncode, 0, (args, r.stderr.decode(), r.stdout.decode()))
        return r

    def rev(self, ref, cwd=None) -> str:
        return self.owner_git("rev-parse", "-q", "--verify", ref, cwd=cwd, check=False).stdout.strip()

    def owned(self) -> pathlib.Path:
        return self.state / "git-broker" / "pa" / "remote.git"

    def assert_owner_git_only_in_platform_repos(self):
        """Every owner-side git names a repo the platform owns (or a staging repo of the broker's) with --git-dir,
        from a folder outside the project's, never with -C."""
        self.assertTrue(self.calls)
        ws = self.ws.resolve()
        broker = (self.state / "git-broker" / "pa").resolve()
        for argv, cwd, _env in self.calls:
            i = argv.index("--git-dir") if "--git-dir" in argv else None
            if i is None:   # the staging repo's init names it as the folder to make
                self.assertIn("init", argv, argv)
                repo = pathlib.Path(argv[-1]).resolve()
            else:
                repo = pathlib.Path(argv[i + 1]).resolve()
            self.assertTrue(repo == self.owned().resolve() or repo.parent == broker / "fetch", argv)
            for p in (repo, pathlib.Path(cwd).resolve()):
                self.assertFalse(p == ws or p.is_relative_to(ws), (argv, cwd))
            self.assertNotIn("-C", argv)

    def leftovers(self) -> list:
        return [*self.priv.iterdir(), *((self.state / "git-broker" / "pa" / "fetch").iterdir()
                                         if (self.state / "git-broker" / "pa" / "fetch").exists() else [])]


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Fetch(Base):
    def test_fetch_a_remote_by_name(self):
        self.repo()
        r = self.ok("fetch", "origin")
        self.assertEqual(self.rev("refs/remotes/origin/main"), self.r1)
        self.assertEqual(self.rev("refs/tags/v1"), self.r1)
        self.assertIn("[new branch]", r.stderr.decode())
        self.assertIn("[new tag]", r.stderr.decode())
        head = (self.ws / ".git" / "FETCH_HEAD").read_text()
        self.assertIn(f"{self.r1}\tnot-for-merge\tbranch 'main' of {self.remote}", head)
        # again: nothing new, nothing said, no bundle
        r = self.ok("fetch", "origin")
        self.assertEqual(r.stderr.decode(), "")
        # the remote moves on (a fast-forward), and then is rewound (a forced update of the tracking ref)
        r2 = self.seed_commit("r", "two\n", "r2")
        self.publish("main")
        r = self.ok("fetch")
        self.assertEqual(self.rev("refs/remotes/origin/main"), r2)
        self.assertIn(f"{self.r1[:7]}..{r2[:7]}", r.stderr.decode())
        self.owner_git("reset", "-q", "--hard", self.r1, cwd=self.seed)
        r3 = self.seed_commit("s", "three\n", "r3")
        self.publish("main")
        r = self.ok("fetch", "-q", "origin")
        self.assertEqual(self.rev("refs/remotes/origin/main"), r3)
        self.assertEqual(self.owner_git("fsck", "--no-progress").returncode, 0)
        self.assertEqual(self.leftovers(), [])
        self.assert_owner_git_only_in_platform_repos()

    def test_prune_tags_and_refspecs(self):
        self.repo()
        self.owner_git("branch", "-q", "gone", cwd=self.seed)
        self.publish("gone")
        self.ok("fetch", "origin")
        self.assertTrue(self.rev("refs/remotes/origin/gone"))
        self.owner_git("push", "-q", str(self.remote), ":gone", cwd=self.seed)
        self.ok("fetch", "origin")
        self.assertTrue(self.rev("refs/remotes/origin/gone"), "pruned without being asked")
        r = self.ok("fetch", "--prune", "origin")
        self.assertEqual(self.rev("refs/remotes/origin/gone"), "")
        self.assertIn("[deleted]", r.stderr.decode())
        # a tag the remote moved isn't clobbered (exit 1, as git), the control: one named with + is
        r2 = self.seed_commit("r", "moved\n", "r2")
        self.owner_git("tag", "-f", "v1", cwd=self.seed)
        self.publish("main", "+refs/tags/v1:refs/tags/v1")
        r = self.wrapped("fetch", "origin")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("would clobber existing tag", r.stderr.decode())
        self.assertEqual(self.rev("refs/tags/v1"), self.r1)
        self.assertEqual(self.rev("refs/remotes/origin/main"), r2, "the rest of the fetch is still made")
        self.ok("fetch", "origin", "+refs/tags/v1:refs/tags/v1")
        self.assertEqual(self.rev("refs/tags/v1"), r2)
        # an explicit source: the tracking ref too, and FETCH_HEAD for merge; a branch of the project's own
        r = self.ok("fetch", "origin", "main:refs/heads/side")
        self.assertEqual(self.rev("refs/heads/side"), r2)
        self.assertIn(f"{r2}\t\tbranch 'main' of", (self.ws / ".git" / "FETCH_HEAD").read_text())
        # refused: into the checked-out branch, outside refs/heads|tags|remotes, a source outside heads and tags
        for spec in ("main:refs/heads/main", "main:refs/replace/x", "main:refs/notes/x", "refs/pull/1/head",
                     "refs/replace/*:refs/replace/*"):
            before = self.owner_git("for-each-ref").stdout
            r = self.wrapped("fetch", "origin", spec)
            self.assertNotEqual(r.returncode, 0, spec)
            self.assertIn("nothing was run", r.stderr.decode(), spec)
            self.assertEqual(self.owner_git("for-each-ref").stdout, before, spec)
        r = self.wrapped("fetch", "origin", "nosuch")
        self.assertEqual(r.returncode, 128)
        self.assertIn("couldn't find remote ref nosuch", r.stderr.decode())

    def test_replace_refs_and_other_namespaces_never_come(self):
        """The broker's own refspecs: the remote's heads and tags only. The control: plain git's mirror fetch brings
        the remote's refs/replace/ ref, which changes what the owner's show prints."""
        self.repo()
        other = self.seed_commit("x", "replaced\n", "other")
        self.owner_git("replace", self.r1, other, cwd=self.seed)
        self.publish("refs/replace/*:refs/replace/*")
        self.ok("fetch", "origin")
        self.assertEqual(self.owner_git("for-each-ref", "refs/replace/").stdout, "")
        ctl = self.tmp / "ctl"
        self.owner_git("clone", "-q", "--mirror", str(self.remote), str(ctl), cwd=self.tmp)
        self.assertIn("refs/replace/", self.owner_git("--git-dir", str(ctl), "for-each-ref", cwd=self.tmp).stdout)

    def test_ls_remote(self):
        self.repo()
        r = self.ok("ls-remote", "--symref", "origin", "HEAD")
        self.assertIn("ref: refs/heads/main\tHEAD", r.stdout.decode())
        r = self.ok("ls-remote", "--tags", "origin")
        self.assertEqual(r.stdout.decode().strip(), f"{self.r1}\trefs/tags/v1")
        r = self.ok("ls-remote", "--get-url")
        self.assertEqual(r.stdout.decode().strip(), str(self.remote))
        r = self.wrapped("ls-remote", "--exit-code", "origin", "refs/heads/nosuch")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(self.owner_git("for-each-ref", "refs/remotes/").stdout, "")
        self.assert_owner_git_only_in_platform_repos()

    def test_a_remote_holding_a_dot_git_entry_is_refused_by_fsck(self):
        """N1 at the owned fetch: the remote's tree holds a `.git` entry. The control: the same fetch into a bare repo
        without transfer.fsckObjects takes it."""
        self.repo()
        blob = self.owner_git("hash-object", "-w", "--stdin", cwd=self.seed, inp="[core]\n\tfsmonitor = x\n").stdout.strip()
        tree = self.owner_git("mktree", cwd=self.seed, inp=f"100644 blob {blob}\t.git\n").stdout.strip()
        bad = self.owner_git("commit-tree", tree, "-m", "dotgit", cwd=self.seed).stdout.strip()
        self.owner_git("update-ref", "refs/heads/evil", bad, cwd=self.seed)
        self.publish("evil")
        r = self.wrapped("fetch", "origin")
        self.assertEqual(r.returncode, 128, r.stderr)
        self.assertIn("failed git's checks", r.stderr.decode())
        self.assertEqual(self.rev("refs/remotes/origin/evil"), "")
        self.assertNotIn(PASSWORD, r.stderr.decode())
        ctl = self.tmp / "ctl.git"
        self.owner_git("init", "-q", "--bare", str(ctl), cwd=self.tmp)
        self.owner_git("--git-dir", str(ctl), "fetch", "-q", str(self.remote), "evil:evil", cwd=self.tmp)
        self.assertEqual(self.owner_git("--git-dir", str(ctl), "rev-parse", "evil", cwd=self.tmp).stdout.strip(), bad)

    def test_a_local_upstream(self):
        """branch.<name>.remote = . (what the broker's own branch --track writes): fetch has nothing to do, pull takes
        the local branch, as git does."""
        self.repo()
        self.owner_git("checkout", "-q", "-b", "work", "HEAD")
        self.owner_git("checkout", "-q", "main")
        (self.ws / "m").write_text("m\n")
        self.owner_git("add", "m")
        self.owner_git("commit", "-q", "-m", "m")
        tip = self.rev("HEAD")
        self.owner_git("checkout", "-q", "work")
        self.owner_git("config", "branch.work.remote", ".")
        self.owner_git("config", "branch.work.merge", "refs/heads/main")
        r = self.ok("fetch")
        self.assertEqual(r.stderr.decode(), "")
        self.ok("pull", "--ff-only")
        self.assertEqual(self.rev("HEAD"), tip)
        self.assertEqual(self.calls, [])

    def test_a_branch_written_by_a_fetch_gets_b2(self):
        """A fetch into refs/heads/ checks the commit's tree as a branch written by name does: a tree holding x/HEAD
        is refused. The control: plain git fetches it into a branch; the tracking ref (not checked out) lands."""
        self.repo()
        blob = self.owner_git("hash-object", "-w", "--stdin", cwd=self.seed, inp="h\n").stdout.strip()
        sub = self.owner_git("mktree", cwd=self.seed, inp=f"100644 blob {blob}\tHEAD\n").stdout.strip()
        tree = self.owner_git("mktree", cwd=self.seed, inp=f"040000 tree {sub}\tx\n").stdout.strip()
        bad = self.owner_git("commit-tree", tree, "-m", "head", cwd=self.seed).stdout.strip()
        self.owner_git("update-ref", "refs/heads/headish", bad, cwd=self.seed)
        self.publish("headish")
        r = self.wrapped("fetch", "origin", "headish:refs/heads/y")
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rev("refs/heads/y"), "")
        self.ok("fetch", "origin")
        self.assertEqual(self.rev("refs/remotes/origin/headish"), bad)
        ctl = self.tmp / "ctl.git"
        self.owner_git("init", "-q", "--bare", str(ctl), cwd=self.tmp)
        self.owner_git("--git-dir", str(ctl), "fetch", "-q", str(self.remote), "headish:refs/heads/y", cwd=self.tmp)
        self.assertEqual(self.owner_git("--git-dir", str(ctl), "rev-parse", "y", cwd=self.tmp).stdout.strip(), bad)

    def test_the_owned_repo_under_the_precondition(self):
        """safe.bareRepository=explicit in the owner's temp global config: every owner-side step worked above; the
        control: entering the owned repo with -C is refused by git."""
        self.repo()
        self.ok("fetch", "origin")
        r = subprocess.run(["git", "-C", str(self.owned()), "rev-parse", "--git-dir"], capture_output=True, text=True,
                           env=plain_env(self.home, self.owner_cfg))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("bare", r.stderr)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class PullClone(Base):
    def test_pull_merge_rebase_and_ff_only(self):
        self.repo()
        self.owner_git("checkout", "-q", "-b", "work")
        self.owner_git("config", "branch.work.remote", "origin")
        self.owner_git("config", "branch.work.merge", "refs/heads/main")
        (self.ws / "mine0").write_text("m\n")
        self.ok("add", "mine0")
        self.ok("commit", "-q", "-m", "mine0")
        r2 = self.seed_commit("r", "two\n", "r2")
        self.publish("main")
        self.ok("pull", "--no-rebase")   # diverged: a two-parent merge
        self.assertEqual(len(self.owner_git("rev-list", "--parents", "-n1", "HEAD").stdout.split()), 3)
        self.assertEqual((self.ws / "r").read_text(), "two\n")
        self.assertEqual(self.rev("refs/remotes/origin/main"), r2)
        self.assertIn(f"{r2}\t\tbranch 'main' of", (self.ws / ".git" / "FETCH_HEAD").read_text())
        self.owner_git("checkout", "-q", "main")
        self.ok("pull", "--ff-only", "origin", "main")
        self.assertEqual(self.rev("HEAD"), r2)
        self.owner_git("checkout", "-q", "work")
        self.assertEqual((self.ws / "r").read_text(), "two\n")
        self.assertEqual(self.owner_git("status", "--porcelain").stdout, "")
        # a local commit, the remote moves: --rebase (one line of history on top of the remote's)
        (self.ws / "mine").write_text("m\n")
        self.ok("add", "mine")
        self.ok("commit", "-q", "-m", "mine")
        r3 = self.seed_commit("r", "three\n", "r3")
        self.publish("main")
        self.ok("pull", "--rebase")
        self.assertEqual(self.owner_git("merge-base", "--is-ancestor", r3, "HEAD", check=False).returncode, 0)
        self.assertEqual(self.owner_git("rev-list", "--merges", f"{r3}..HEAD").stdout, "")
        self.assertEqual(self.owner_git("log", "--format=%s", f"{r3}..HEAD").stdout.split(), ["mine", "mine0"])
        self.assertEqual((self.ws / "mine").read_text(), "m\n")
        self.assertEqual(self.owner_git("status", "--porcelain").stdout, "")
        self.assertNotEqual(r2, r3)

    def test_pull_without_tracking_says_the_way(self):
        self.repo()
        r = self.wrapped("pull")
        self.assertEqual(r.returncode, 1)
        self.assertIn("git pull <remote> <branch>", r.stderr.decode())
        r = self.wrapped("pull", "origin")
        self.assertEqual(r.returncode, 1)
        self.assertIn("did not specify a branch", r.stderr.decode())
        r2 = self.seed_commit("r", "two\n", "r2")
        self.publish("main")
        self.ok("pull", "--ff-only", "origin", "main")
        self.assertEqual(self.rev("HEAD"), r2)

@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Refusals(Base):
    def test_push_and_remote_show_say_the_way(self):
        self.repo()
        before = self.owner_git("--git-dir", str(self.remote), "rev-parse", "main", cwd=self.tmp).stdout
        for argv, words in ((["push"], "brunna push"), (["push", "origin", "main"], "brunna push"),
                            (["remote", "show", "origin"], "ls-remote"), (["remote", "update"], "fetch --prune"),
                            (["fetch", "--depth=1", "origin"], "shallow"), (["fetch", "--all"], "one remote"),
                            (["fetch", "--upload-pack=touch /tmp/x", "origin"], "runs a program"),
                            (["clone", "--recurse-submodules", str(self.remote)], "submodules")):
            r = self.wrapped(*argv)
            self.assertEqual(r.returncode, 2, argv)
            self.assertIn(words, r.stderr.decode(), argv)
        self.assertEqual(self.owner_git("--git-dir", str(self.remote), "rev-parse", "main", cwd=self.tmp).stdout, before)

    def test_other_transports_are_refused_and_plain_git_fetches_each(self):
        """file://, ssh to another host, ext:: (each with plain git's control fetching it), http://, git://, and an
        https URL holding credentials: refused, nothing fetched."""
        self.repo(with_remote=False)
        (self.ws / ".git" / "FETCH_HEAD").unlink()
        ssh = self.tmp / "fake-ssh"
        ssh.write_text("#!/bin/sh\nshift\nexec sh -c \"$*\"\n")
        ssh.chmod(0o755)
        cases = [
            (f"file://{self.remote}", ["-c", "protocol.file.allow=always"], "file://"),
            (f"ssh://elsewhere.invalid{self.remote}", ["-c", f"core.sshCommand={ssh}", "-c", "ssh.variant=simple"],
             "ssh is served only"),
            (f"ext::git %s {self.remote}", ["-c", "protocol.ext.allow=always"], "runs a program"),
        ]
        for url, cfg, words in cases:
            r = self.wrapped("fetch", url, "main")
            self.assertEqual(r.returncode, 2, (url, r.stderr))
            self.assertIn(words, r.stderr.decode(), url)
            self.assertFalse((self.ws / ".git" / "FETCH_HEAD").exists(), url)
            ctl = self.tmp / "ctl.git"
            shutil.rmtree(ctl, ignore_errors=True)
            self.owner_git("init", "-q", "--bare", str(ctl), cwd=self.tmp)
            c = self.owner_git("--git-dir", str(ctl), *cfg, "fetch", "-q", url, "main:main", cwd=self.tmp, check=False)
            self.assertEqual(c.returncode, 0, (url, c.stderr))
            self.assertEqual(self.owner_git("--git-dir", str(ctl), "rev-parse", "main", cwd=self.tmp).stdout.strip(),
                             self.r1, url)
        for url, words in (("http://127.0.0.1:1/x.git", "https only"), ("git://127.0.0.1/x.git", "https only"),
                           ("https://u:p@127.0.0.1:1/x.git", "credentials"), ("fd::3", "runs a program")):
            r = self.wrapped("fetch", url)
            self.assertEqual(r.returncode, 2, url)
            self.assertIn(words, r.stderr.decode(), url)
        self.assertEqual([c for c in self.calls if "fetch" in c[0]], [])

    def test_a_remote_whose_url_isnt_the_registrys(self):
        """A remote's name with another ssh URL in the config (written by the owner, as the project can't): refused,
        never the owner's git."""
        self.repo(with_remote=False)
        self.owner_git("remote", "add", "elsewhere", "git@elsewhere.invalid:x/y.git")
        r = self.wrapped("fetch", "elsewhere")
        self.assertEqual(r.returncode, 2)
        self.assertIn("ssh is served only to the registry's remote", r.stderr.decode())
        self.assertEqual(self.calls, [])

    def test_a_registry_remote_a_sandboxed_project_writes_is_refused(self):
        """paths.origin inside another sandboxed project's folder: the owner's git would read a repo that project
        writes. Refused, as brunna push refuses it; the control: the same repo outside it is fetched."""
        self.repo(with_remote=False)
        inside = self.wsb / "remote.git"
        shutil.copytree(self.remote, inside)
        self.docs["pa"]["paths"]["origin"] = str(inside)
        self.owner_git("remote", "add", "origin", str(inside))
        r = self.wrapped("fetch", "origin")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("isn't one the platform's git reaches", r.stderr.decode())
        self.assertEqual(self.calls, [])
        self.docs["pa"]["paths"]["origin"] = str(self.remote)
        self.owner_git("remote", "set-url", "origin", str(self.remote))
        self.ok("fetch", "origin")


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class Https(Base):
    """The registry's remote over https with the owner's credential helper (needing auth), and another https URL
    through the fetch profile (anonymous)."""

    def setUp(self):
        super().setUp()
        root = self.web = self.tmp / "web"
        (root / "private").mkdir(parents=True)
        shutil.copytree(self.remote, root / "private" / "pa.git")
        shutil.copytree(self.remote, root / "pub.git")
        tls = make_tls(self.tmp / "tls")
        self.server = Server(root, tls)
        self.addCleanup(self.server.close)
        self.helper_log = self.tmp / "helper.log"
        helper = self.tmp / "helper.sh"
        helper.write_text(f'#!/bin/sh\necho "$1 $PWD" >> "{self.helper_log}"\n'
                          f'[ "$1" = get ] && printf "username={USER}\\npassword={PASSWORD}\\n"\nexit 0\n')
        helper.chmod(0o755)
        with self.owner_cfg.open("a") as fh:
            fh.write(f"[credential]\n\thelper = {helper}\n[http]\n\tsslCAInfo = {tls / 'ca.pem'}\n")
        self.broker.https_ca = str(tls / "ca.pem")
        self.origin = f"{self.server.base}/private/pa.git"
        self.pub = f"{self.server.base}/pub.git"
        self.docs["pa"]["paths"]["origin"] = self.origin

    def pol(self, name, doc, projects=None):
        p = super().pol(name, doc, projects)
        p["network"] = ["127.0.0.1"]   # the registry's network for pa: the test server
        return p

    def helper_calls(self) -> list[str]:
        return self.helper_log.read_text().splitlines() if self.helper_log.exists() else []

    def test_the_owners_helper_is_asked_only_from_the_owned_repo(self):
        self.repo(with_remote=False)
        self.owner_git("remote", "add", "origin", self.origin)
        self.ok("fetch", "origin")
        self.assertEqual(self.rev("refs/remotes/origin/main"), self.r1)
        calls = self.helper_calls()
        self.assertTrue(any(c.startswith("get ") for c in calls), calls)
        for c in calls:
            self.assertEqual(pathlib.Path(c.split(" ", 1)[1]).resolve(), self.owned().parent.resolve(), c)
        self.assert_owner_git_only_in_platform_repos()

    def test_another_https_url_through_the_fetch_profile(self):
        self.repo(with_remote=False)
        self.ok("fetch", self.pub, "main")
        self.assertIn(f"{self.r1}\t\tbranch 'main' of {self.pub}", (self.ws / ".git" / "FETCH_HEAD").read_text())
        r = self.ok("ls-remote", self.pub)
        self.assertIn(f"{self.r1}\trefs/heads/main", r.stdout.decode())
        self.ok("clone", "-q", self.pub, "c")
        self.assertEqual((self.ws / "c" / "r").read_text(), "remote\n")
        self.assertEqual(self.owner_git("config", "--get", "remote.origin.url", cwd=self.ws / "c",
                                        check=False).stdout, "")   # the config op takes only the registry's URL
        self.ok("pull", "--no-rebase", self.pub, "main")
        self.assertEqual(self.helper_calls(), [])
        # an https URL needing credentials: no helper on this side, so it fails; the control above: the owner's side
        # asked the helper for the same server
        r = self.wrapped("fetch", f"{self.server.base}/private/pa.git?x", "main")
        self.assertNotEqual(r.returncode, 0)
        r = self.wrapped("ls-remote", f"{self.server.base}/private/pa.git/")
        self.assertEqual(r.returncode, 128, r.stderr)
        self.assertEqual(self.helper_calls(), [])
        self.assertEqual(self.leftovers(), [])
        self.assert_owner_git_only_in_platform_repos()

    def test_a_redirect_isnt_followed(self):
        """The host checked is the one reached: a redirect to another host name (localhost, not on pa's list) isn't
        followed by the fetch profile's git. The control: the owner's own git follows it."""
        self.repo(with_remote=False)
        redir = f"{self.server.base}/redir/pub.git"
        ctl = subprocess.run(["git", "ls-remote", redir], capture_output=True, text=True, timeout=60,
                             env=plain_env(self.home, self.owner_cfg))
        self.assertEqual(ctl.returncode, 0, ctl.stderr)
        self.assertTrue(any(p.startswith("/pub.git/") for p in self.server.paths), "the control reached the target")
        self.server.paths.clear()
        for args in (("fetch", redir, "main"), ("ls-remote", redir)):
            with self.subTest(args):
                r = self.wrapped(*args)
                self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.server.paths)
        self.assertFalse([p for p in self.server.paths if not p.startswith("/redir/")], self.server.paths)

    def test_clone_and_a_url_of_the_registry_remote(self):
        self.repo(with_remote=False)
        self.ok("fetch", self.origin)   # the registry's URL as given: FETCH_HEAD only
        self.assertIn(f"{self.r1}\t\tbranch 'main' of {self.origin}", (self.ws / ".git" / "FETCH_HEAD").read_text())
        self.assertEqual(self.owner_git("for-each-ref", "refs/remotes/").stdout, "")
        r = self.ok("ls-remote", "--symref", self.origin, "HEAD", cwd=self.ws)
        self.assertIn("ref: refs/heads/main\tHEAD", r.stdout.decode())
        r = self.ok("clone", self.origin, "c1")
        c = self.ws / "c1"
        self.assertEqual((c / "r").read_text(), "remote\n")
        self.assertEqual(self.rev("HEAD", cwd=c), self.r1)
        self.assertEqual(self.owner_git("symbolic-ref", "HEAD", cwd=c).stdout.strip(), "refs/heads/main")
        self.assertEqual(self.owner_git("config", "remote.origin.url", cwd=c).stdout.strip(), self.origin)
        self.assertEqual(self.rev("refs/tags/v1", cwd=c), self.r1)
        self.assertEqual(self.owner_git("status", "--porcelain", cwd=c).stdout, "")
        self.assertEqual(self.owner_git("fsck", "--no-progress", cwd=c).returncode, 0)
        self.assertIn("Cloning into", r.stderr.decode())
        # the clone is served afterwards (recorded): a fetch there
        r2 = self.seed_commit("r", "two\n", "r2")
        self.publish("main", to=self.web / "private" / "pa.git")
        self.ok("fetch", cwd=c)
        self.assertEqual(self.rev("refs/remotes/origin/main", cwd=c), r2)
        r = self.ok("clone", "-q", "--no-checkout", "--no-tags", self.origin, "c2")
        self.assertFalse((self.ws / "c2" / "r").exists())
        self.assertEqual(self.owner_git("for-each-ref", "refs/tags/", cwd=self.ws / "c2").stdout, "")
        r = self.wrapped("clone", self.origin, "c1")
        self.assertEqual(r.returncode, 128)
        r = self.wrapped("clone", "-b", "nosuch", self.origin, "c3")   # refused before any repo is made
        self.assertEqual(r.returncode, 128, r.stderr)
        self.assertFalse((self.ws / "c3").exists())
        self.assertEqual(self.leftovers(), [])
        self.assert_owner_git_only_in_platform_repos()

    def test_a_host_outside_the_network_list_is_refused(self):
        """The fetch profile reaches only the project's own network list. The control: the listed host above."""
        self.repo(with_remote=False)
        for url in ("https://example.invalid/x.git", "https://127.0.0.2:1/x.git", f"https://localhost:{self.server.httpd.server_port}/pub.git"):
            r = self.wrapped("ls-remote", url)
            self.assertEqual(r.returncode, 2, (url, r.stderr))
            self.assertIn("network list", r.stderr.decode(), url)
        self.ok("ls-remote", self.pub)

    def test_the_owners_insteadof_is_followed(self):
        """The owner's url.<base>.insteadOf rewrites the registry's https URL to another protocol (file here): the
        owner's git may use it. The control: with only the written URL's protocol allowed, git refuses the rewrite."""
        self.repo(with_remote=False)
        target = f"file://{self.web / 'private' / 'pa.git'}"
        with self.owner_cfg.open("a") as fh:
            fh.write(f'[url "{target}"]\n\tinsteadOf = {self.origin}\n')
        self.owner_git("remote", "add", "origin", self.origin)
        self.ok("fetch", "origin")
        self.assertEqual(self.rev("refs/remotes/origin/main"), self.r1)
        self.assertEqual(self.helper_calls(), [])   # the file side asked nothing
        ctl = self.owner_git("-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "ls-remote",
                             self.origin, check=False)
        self.assertNotEqual(ctl.returncode, 0)
        self.assertIn("transport 'file' not allowed", ctl.stderr)

    def test_the_canary_header_never_reaches_the_server(self):
        """http.extraHeader in the broker's own environment (GIT_CONFIG_COUNT): neither the owner's side nor the fetch
        profile sends it. The control: plain git with that environment sends it."""
        self.repo(with_remote=False)
        canary = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_CONFIG_VALUE_0": CANARY}
        with mock.patch.dict(os.environ, canary):
            self.ok("fetch", self.origin, "main")
            self.ok("fetch", self.pub, "main")
        name, value = CANARY.split(": ")
        self.assertTrue(self.server.headers)
        self.assertFalse([h for h in self.server.headers if h.get(name) == value])
        subprocess.run(["git", "ls-remote", self.pub], capture_output=True, timeout=60,
                       env={**plain_env(self.home, self.owner_cfg), **canary})
        self.assertTrue([h for h in self.server.headers if h.get(name) == value])


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class FetchProfile(Base):
    def profile(self, stage):
        return seatbelt.git_fetch_profile(self.pol("pa", self.docs["pa"]), stage, [self.ws, self.shared],
                                          self.broker.git_paths)

    def test_it_writes_only_its_staging_repo_and_reaches_no_unix_socket(self):
        self.made()
        stage = self.state / "git-broker" / "pa" / "fetch" / "x.git"
        stage.mkdir(parents=True)
        prof = self.profile(stage)
        write = "import sys; open(sys.argv[1], 'w').write('x')"
        guard_off = prof[:prof.index("; the exec guard")]
        for target, lands in ((stage / "objects-probe", True), (self.ws / "probe", False), (self.t / "probe", False),
                              (self.ws / ".git" / "probe", False), (stage / "config", False),
                              (stage / "hooks" / "x", False)):
            if target.parent.name == "hooks":
                target.parent.mkdir(exist_ok=True)
            r = self.run_in(guard_off, [PY, "-c", write, str(target)])
            self.assertEqual(r.returncode == 0, lands, (target, r.stderr))
            r = self.run_in(None, [PY, "-c", write, str(target)])   # the control: with no profile each lands
            self.assertEqual(r.returncode, 0, target)
        sock = self.tmp / "u.sock"
        lst = listen_unix(sock)
        self.addCleanup(lst.close)
        r = self.run_in(guard_off, [PY, "-c", CONNECT, str(sock)])
        self.assertNotEqual(r.returncode, 0)
        r = self.run_in(self.service_profile(), [PY, "-c", CONNECT, str(sock)])
        self.assertEqual(r.returncode, 0, r.stderr)
        # TCP outbound is open (the point of the profile): the control of the refusal above
        tcp = socket.socket()
        tcp.bind(("127.0.0.1", 0))
        tcp.listen(1)
        self.addCleanup(tcp.close)
        r = self.run_in(guard_off, [PY, "-c", "import socket, sys; socket.create_connection(('127.0.0.1', "
                                    "int(sys.argv[1])), 5)", str(tcp.getsockname()[1])])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_it_reads_no_other_project(self):
        stage = self.state / "git-broker" / "pa" / "fetch" / "y.git"
        stage.mkdir(parents=True)
        guard_off = self.profile(stage)[:self.profile(stage).index("; the exec guard")]
        r = self.run_in(guard_off, ["/bin/cat", str(self.wsb / "secret")])
        self.assertNotEqual(r.returncode, 0)
        r = self.run_in(None, ["/bin/cat", str(self.wsb / "secret")])
        self.assertEqual(r.returncode, 0)


@unittest.skipUnless(FENCED, "needs Seatbelt with git-dirs-fenced (the broker refuses elsewhere)")
class SessionSocket(Base):
    """Each form once over the session socket, from a stand-in for a session sandbox: the fenced service profile whose
    broker rule names the session socket (no runtime's session rendering exists until step 4)."""

    def session_profile(self):
        pol = self.pol("pa", self.docs["pa"])
        pol["git_broker"] = {**pol["git_broker"], "service": self.sock("pa", "session")}
        return seatbelt.service_profile(pol, [self.ws])

    def test_each_form(self):
        self.repo()
        kw = {"profile": self.session_profile(), "env": self.project_env(extra={SOCKET_VAR: self.sock("pa", "session")})}
        for argv in (["fetch", "origin"], ["ls-remote", "origin"], ["pull", "--no-rebase", "origin", "main"],
                     ["clone", "-q", str(self.remote), "c"]):
            r = self.as_project([str(WRAPPER), *argv], **kw)
            self.assertEqual(r.returncode, 0, (argv, r.stderr.decode()))
        self.assertTrue(any(rec.get("socket") == "session" and rec.get("sub") == "clone" and rec.get("exit") == 0
                            for rec in self.log()))
        r = self.as_project([str(WRAPPER), "push"], **kw)
        self.assertEqual(r.returncode, 2)
        self.assertIn("brunna push", r.stderr.decode())


class Allowlist(unittest.TestCase):
    """The network forms' classes (any OS)."""

    def test_classes(self):
        c = git_allow.classify
        self.assertEqual((c(["fetch"], {}).kind, c(["fetch"], {}).op), (git_allow.NETWORK, "fetch-net"))
        self.assertEqual(c(["fetch", "./p"], {}).op, "fetch-path")
        self.assertEqual(c(["pull", "--rebase", "origin", "main"], {}).op, "pull-net")
        self.assertEqual(c(["clone", "https://e.invalid/x"], {}).op, "clone-net")
        self.assertEqual(c(["ls-remote", "--symref", "origin", "HEAD"], {}).op, "ls-remote")
        for argv in (["push"], ["remote", "show", "o"], ["remote", "prune", "o"], ["fetch", "--depth", "1"],
                     ["fetch", "--unshallow"], ["fetch", "-j4"], ["fetch", "--multiple", "a", "b"],
                     ["clone", "--filter=blob:none", "https://e.invalid/x"], ["clone", "-c", "a=b", "https://e.invalid/x"],
                     ["fetch", "--refmap=x", "o"], ["fetch", "-u", "o"], ["clone", "-u", "x", "https://e.invalid/x"],
                     ["ls-remote", "--upload-pack=x", "o"], ["fetch", "--force", "o"]):
            self.assertEqual(c(argv, {}).kind, git_allow.REFUSED, argv)

    def test_ref_and_remote_names(self):
        import git_network
        for ok in ("refs/heads/a", "refs/remotes/o/a/b", "refs/tags/v1.0"):
            self.assertTrue(git_network.ref_ok(ok), ok)
        for bad in ("refs/heads/../x", "refs/heads/a.lock", "refs/heads/.x", "refs/heads/a//b", "refs/heads/a b",
                    "refs/heads/"):
            self.assertFalse(git_network.ref_ok(bad), bad)
        self.assertTrue(git_network.looks_like_url("git@h:x"))
        self.assertFalse(git_network.looks_like_url("origin"))
        self.assertEqual(names.repo_ref("fetched"), git_network.fetched_ns())


if __name__ == "__main__":
    unittest.main()
