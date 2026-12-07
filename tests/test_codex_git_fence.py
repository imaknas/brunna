"""A switched-on project's Codex sessions (docs/design/git-broker.md, "Step 4, Codex"): the git fence in the permission
profile runtime_codex renders (the readable form for a root whose repo the platform's broker made, the whole deny
elsewhere, the volume's case), the environment (the platform's git and uv first on PATH, the broker's socket, the shells'
startup in the platform's folder), the broker's socket in the network table, what Codex's own sandbox sets for git,
the rules text, the explicit reason its sessions aren't confined yet, and render-project-settings when nothing can be
rendered. A project that isn't switched on gets what it got before. Every folder here is a temporary one; no Codex runs.

    bin/py -m unittest tests.test_codex_git_fence
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import git_allow  # noqa: E402
import git_broker  # noqa: E402
import hubconf  # noqa: E402
import names  # noqa: E402
import policy  # noqa: E402
import runtime_codex as rc  # noqa: E402
import runtime_ports  # noqa: E402
import test_codex_session_files as tc  # noqa: E402
import test_runtime_installed as ti  # noqa: E402

FENCE = {"names": [".git"], "files": ["HEAD"], "uv_root": None, "markers": []}
G, H = ".[gG][iI][tT]", "[hH][eE][aA][dD]"


class Fenced(tc.World):
    """tc.World's project, switched on: a git fence, the broker's folder, its platform folder; macOS, a
    case-insensitive volume and a runner that serves uv, unless a test says otherwise."""

    def setUp(self):
        super().setUp()
        self.gb = self.tmp / "git-broker" / "proj"
        self.gb.mkdir(parents=True)
        (self.ws / ".brunna").mkdir()
        self.rt = self.tmp / "rt"
        for p in (mock.patch.object(sys, "platform", "darwin"),
                  mock.patch.object(rc, "case_sensitive", lambda root, own: False),
                  mock.patch.object(policy, "uv_wrapper", lambda pol=None: str(hubconf.ROOT / "bin" / "uv-wrapper")),
                  mock.patch.object(git_broker, "unsupported", lambda: None)):
            p.start()
            self.addCleanup(p.stop)

    def fpol(self, **more):
        return self.pol(git_fence={**FENCE, "platform_dir": str(self.ws / ".brunna")},
                        git_broker={"dir": str(self.gb), "session": str(self.gb / "session"),
                                    "service": str(self.gb / "service"), "nonce_dir": str(self.ws / ".hub-run" / "git"),
                                    "wrapper_dir": str(hubconf.ROOT / "bin" / "git-wrapper")}, **more)

    def record(self, *gits):
        """The broker's record listing these .git folders (as make_repo records them)."""
        recs = []
        for g in gits:
            st = os.lstat(g)
            recs.append({"git": str(g), "dev": st.st_dev, "ino": st.st_ino, "workspace": g == self.ws / ".git", "at": "t"})
        (self.gb / "repos.json").write_text(json.dumps({"repos": recs}))

    def fs(self, pol=None, folder=None):
        return tomllib.loads(rc.session_config(pol or self.fpol(), folder or self.ws))["permissions"][rc.SESSION_PROFILE]["filesystem"]

    def readable(self, root):
        r = str(root)
        return {f"{r}/.git": "read", f"{r}/*/**/{G}": "deny", f"{r}/*/**/{G}/**": "deny", f"{r}/{H}": "deny",
                **{f"{r}/{first}/**/{H}": "deny" for first in
                   ("[!.]*", ".[!gG]*", ".[gG][!iI]*", ".[gG][iI][!tT]*", f"{G}?*", ".[gG]", ".[gG][iI]")}}

    def whole(self, root):
        r = str(root)
        return {f"{r}/**/{G}": "deny", f"{r}/**/{G}/**": "deny", f"{r}/**/{H}": "deny"}


class Rendering(Fenced):
    def test_the_workspace_the_broker_made_gets_m13s_readable_form(self):
        self.record(self.ws / ".git")
        fs = self.fs()
        for k, v in self.readable(self.ws).items():
            self.assertEqual(fs.get(k), v, k)
        self.assertNotIn(str(self.ws / ".git" / "config"), fs, "the whole git dir is read: no write to carve from")
        self.assertFalse([k for k, v in fs.items() if v == "write" and k.startswith(str(self.ws / ".git"))])
        self.assertFalse([k for k in fs if "/" in k and "[!/" in k], "M21: no negated class holding /")
        for k, v in self.whole(self.rt).items():
            self.assertEqual(fs.get(k), v, "the runtime folder: no repo the broker made")
        self.assertFalse([k for k in fs if k.startswith(f"{self.ws}/**/") and (G in k or H in k)],
                         "no deny glob may reach the top .git (M13)")

    def test_no_record_is_the_whole_deny_the_workspace_too(self):
        fs = self.fs()
        for k, v in self.whole(self.ws).items():
            self.assertEqual(fs.get(k), v, k)
        self.assertEqual(fs[str(self.ws / ".git")], "read", "read, and the deny glob over it wins: git fails closed")

    def test_a_record_of_another_git_dir_or_one_moved_since_doesnt_cover(self):
        other = self.tmp / "other-repo"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        self.record(other / ".git")
        self.assertIn(f"{self.ws}/**/{G}", self.fs())
        self.record(self.ws / ".git")
        shutil.move(self.ws / ".git", self.tmp / "moved")
        subprocess.run(["git", "init", "-q", str(self.ws)], check=True)
        self.assertIn(f"{self.ws}/**/{G}", self.fs(), "the record's inode, not the path")

    def test_a_git_that_is_a_link_gets_the_whole_deny(self):
        real = self.tmp / "real-git"
        shutil.move(self.ws / ".git", real)
        (self.ws / ".git").symlink_to(real)
        self.record(real)
        with self.assertRaises(ValueError):
            rc.session_entries(self.fpol(), self.ws)   # neither a repo nor a worktree: nothing rendered there
        self.assertFalse(rc._covered(self.fpol(), str(self.ws), str(self.ws)))

    def test_a_linked_worktree_the_broker_knows_and_one_it_doesnt(self):
        subprocess.run(["git", "-C", str(self.ws), "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q",
                        "--allow-empty", "-m", "x"], check=True)
        wt = self.tmp / "wt"
        subprocess.run(["git", "-C", str(self.ws), "worktree", "add", "-q", str(wt)], check=True)
        gd = os.path.realpath(self.ws / ".git" / "worktrees" / "wt")
        fs = self.fs(folder=wt)
        self.assertEqual((fs[str(wt / ".git")], fs[gd], fs[os.path.realpath(self.ws / ".git")]), ("read",) * 3,
                         "the gitfile, its git dir and the common dir read, never written")
        self.assertIn(f"{wt}/**/{G}", fs, "not recorded: the whole deny")
        self.record(self.ws / ".git")
        fs = self.fs(folder=wt)
        for k, v in self.readable(wt).items():
            self.assertEqual(fs.get(k), v, k)

    def test_a_second_root_gets_the_whole_deny_even_when_the_broker_covered_it(self):
        self.rt.mkdir()
        subprocess.run(["git", "init", "-q", str(self.rt)], check=True)
        aw = self.tmp / "aw"
        subprocess.run(["git", "init", "-q", str(aw)], check=True)
        self.record(self.ws / ".git", self.rt / ".git")
        fs = self.fs(self.fpol(write=[str(self.rt), str(aw)]))
        for k, v in {**self.readable(self.ws), **self.whole(self.rt), **self.whole(aw)}.items():
            self.assertEqual(fs.get(k), v, k)
        self.assertNotIn(str(self.rt / ".git"), fs, "the readable form only at the session folder (measured there only)")

    def test_a_place_in_the_workspace_is_fenced_for_a_worktree_outside_it(self):
        subprocess.run(["git", "-C", str(self.ws), "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q",
                        "--allow-empty", "-m", "x"], check=True)
        wt = self.tmp / "wt"
        subprocess.run(["git", "-C", str(self.ws), "worktree", "add", "-q", str(wt)], check=True)
        inside = self.ws / "data"
        fs = self.fs(self.fpol(write=[str(inside)]), folder=wt)
        self.assertEqual(fs[str(inside)], "write")
        for k, v in self.whole(inside).items():
            self.assertEqual(fs.get(k), v, k)

    def test_a_write_place_above_the_workspace_fails_git_closed_and_says_so(self):
        self.record(self.ws / ".git")
        pol = self.fpol(write=[str(self.tmp)])
        fs = self.fs(pol)
        for k, v in self.whole(self.tmp).items():
            self.assertEqual(fs.get(k), v, "its deny reaches the top .git: git's reads fail too")
        self.assertTrue(any(str(self.tmp) in n and "holds the project's folder" in n for n in rc.session_notes(pol)))

    def test_a_volume_whose_case_cant_be_told_gets_the_whole_deny(self):
        self.record(self.ws / ".git")
        def unknown(root, own):
            raise runtime_ports.Unsupported("case unknown")
        with mock.patch.object(rc, "case_sensitive", unknown):
            fs = self.fs()
            notes = rc.session_notes(self.fpol())
        for k, v in self.whole(self.ws).items():
            self.assertEqual(fs.get(k), v, k)
        self.assertTrue(any("case unknown" in n for n in notes))

    def test_a_write_place_inside_a_git_dir_it_reads_stays_read_only(self):
        self.record(self.ws / ".git")
        lfs = self.ws / ".git" / "lfs"
        pol = self.fpol(write=[str(lfs)])
        fs = self.fs(pol)
        self.assertEqual(fs[str(lfs)], "read", "more specific than the .git read, it would have won")
        self.assertTrue(any(str(lfs) in n for n in rc.session_notes(pol)))
        subprocess.run(["git", "-C", str(self.ws), "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q",
                        "--allow-empty", "-m", "x"], check=True)
        wt = self.tmp / "wt"
        subprocess.run(["git", "-C", str(self.ws), "worktree", "add", "-q", str(wt)], check=True)
        gd = os.path.realpath(self.ws / ".git" / "worktrees" / "wt")
        fs = self.fs(self.fpol(write=[f"{gd}/x"]), folder=wt)
        self.assertEqual(fs[f"{gd}/x"], "read", "a worktree's own git dir too")

    def test_one_inside_the_workspace_gets_no_entries(self):
        inside = self.ws / "data"
        fs = self.fs(self.fpol(write=[str(inside)]))
        self.assertFalse([k for k in fs if k.startswith(f"{inside}/") and (G in k or H in k)])
        self.assertEqual(fs[str(inside)], "write")

    def test_on_a_case_sensitive_volume_the_trie_skips_only_the_lowercase_name(self):
        self.record(self.ws / ".git")
        with mock.patch.object(rc, "case_sensitive", lambda root, own: True):
            fs = self.fs()
        r = str(self.ws)
        for first in ("[!.]*", ".[!g]*", ".g[!i]*", ".gi[!t]*", ".git?*", ".g", ".gi"):
            self.assertEqual(fs.get(f"{r}/{first}/**/{H}"), "deny", first)
        self.assertEqual(fs[f"{r}/*/**/{G}"], "deny", "the deny side keeps both cases")
        self.assertNotIn(f"{r}/.[!gG]*/**/{H}", fs)

    def test_not_macos_renders_nothing(self):
        with mock.patch.object(sys, "platform", "linux"), self.assertRaises(runtime_ports.Unsupported):
            rc.session_config(self.fpol(), self.ws)

    def test_a_project_not_switched_on_is_as_before(self):
        c = tomllib.loads(rc.session_config(self.pol(), self.ws))
        fs = c["permissions"][rc.SESSION_PROFILE]["filesystem"]
        self.assertEqual(fs[str(self.ws / ".git")], "write")
        self.assertFalse([k for k in fs if G in k or H in k])
        self.assertNotIn("unix_sockets", c["permissions"][rc.SESSION_PROFILE]["network"])
        env = c["shell_environment_policy"]["set"]
        self.assertFalse({"PATH", "ZDOTDIR", "BASH_ENV", "ENV"} & set(env))
        self.assertFalse([k for k in env if k.endswith("GIT_SOCKET")])
        self.assertEqual(rc.fence_entries(self.pol(), self.ws), {})


class FencedMark(Fenced):
    def test_the_rendered_text_holds_the_fence_and_one_that_overrides_an_entry_doesnt(self):
        """render-project-settings' `fenced` mark (slice 5a) on what session_config really writes."""
        self.record(self.ws / ".git")
        pol = self.fpol()
        text = rc.session_config(pol, self.ws)
        self.assertTrue(rc.fenced_text(text, pol, self.ws))
        self.assertFalse(rc.fenced_text(rc.session_config(self.pol(), self.ws), self.pol(), self.ws), "no fence: no mark")
        self.assertFalse(rc.fenced_text(rc.session_config(self.pol(), self.ws), pol, self.ws),
                         "a text rendered without the fence, judged against the fence")
        key, val = next(iter(rc.fence_entries(pol, self.ws).items()))
        changed = text.replace(f"{json.dumps(key)} = {json.dumps(val)}", f"{json.dumps(key)} = \"write\"")
        self.assertNotEqual(changed, text)
        self.assertFalse(rc.fenced_text(changed, pol, self.ws), "an entry of the fence overridden")
        self.assertFalse(rc.fenced_text("not toml [", pol, self.ws))


class Environment(Fenced):
    def test_path_socket_and_the_shells_startup(self):
        pol = self.fpol()
        pol["git_broker"]["session"] = f"/tmp/gb-{os.getpid()}/session"   # short: a test's temp folder may be too deep
        c = tomllib.loads(rc.session_config(pol, self.ws))
        env = c["shell_environment_policy"]["set"]
        self.assertEqual(env["PATH"].split(":")[:2], [str(hubconf.ROOT / "bin" / "git-wrapper"),
                                                      str(hubconf.ROOT / "bin" / "uv-wrapper")])
        self.assertNotIn("$PATH", env["PATH"], "written whole: Codex doesn't expand it (M15)")
        self.assertEqual(names.env("GIT_SOCKET", environ=env), f"/tmp/gb-{os.getpid()}/session")
        shell = policy.session_shell()
        self.assertEqual((env["ZDOTDIR"], env["BASH_ENV"], env["ENV"]), (str(shell), str(shell / "env.sh"),
                                                                        str(shell / "env.sh")))
        for f in (".zshenv", ".zprofile", ".zshrc", ".zlogin", "front.zsh", "env.sh"):
            self.assertTrue((shell / f).is_file(), f)
        self.assertEqual(c["permissions"][rc.SESSION_PROFILE]["network"]["unix_sockets"],
                         {os.path.realpath(f"/tmp/gb-{os.getpid()}/session"): "allow"}, "only the session socket, resolved")

    def test_where_the_runner_cant_run_uv_nothing_is_rendered(self):
        def refuse(pol=None):
            raise runtime_ports.Unsupported("no runner here")
        with mock.patch.object(policy, "uv_wrapper", refuse), self.assertRaises(runtime_ports.Unsupported):
            rc.session_config(self.fpol(), self.ws)

    def test_a_socket_path_too_long_gets_no_entry_the_reason_and_the_variable(self):
        deep = self.tmp / ("x" * 120) / "session"
        pol = self.fpol()
        pol["git_broker"]["session"] = str(deep)
        c = tomllib.loads(rc.session_config(pol, self.ws))
        self.assertNotIn("unix_sockets", c["permissions"][rc.SESSION_PROFILE]["network"])
        self.assertEqual(names.env("GIT_SOCKET", environ=c["shell_environment_policy"]["set"]), str(deep))
        self.assertTrue(any("longer than a socket address" in n for n in rc.session_notes(pol)))

    def test_no_broker_here_no_socket_no_git_wrapper(self):
        with mock.patch.object(git_broker, "unsupported", lambda: "Landlock"):
            c = tomllib.loads(rc.session_config(self.fpol(), self.ws))
        env = c["shell_environment_policy"]["set"]
        self.assertFalse([k for k in env if k.endswith("GIT_SOCKET")])
        self.assertEqual(env["PATH"].split(":")[0], str(hubconf.ROOT / "bin" / "uv-wrapper"))
        self.assertNotIn("unix_sockets", c["permissions"][rc.SESSION_PROFILE]["network"])


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.own = self.tmp / ".brunna"
        self.own.mkdir()

    def test_pathconf_answers_first(self):
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(os, "pathconf", lambda p, n: 1):
            self.assertTrue(rc.case_sensitive(str(self.tmp / "not-yet"), str(self.own)))
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(os, "pathconf", lambda p, n: 0):
            self.assertFalse(rc.case_sensitive(str(self.tmp), None))

    def test_the_probe_where_pathconf_cant(self):
        def fails(p, n):
            raise OSError(22, "unsupported")
        with mock.patch.object(os, "pathconf", fails):
            got = rc.case_sensitive(str(self.tmp / "rt"), str(self.own))
        probe = rc._probe_case(str(self.own))
        self.assertEqual(got, probe)
        self.assertEqual(sorted(p.name for p in self.own.iterdir()), [], "the scratch name is removed")
        with mock.patch.object(os, "pathconf", fails), mock.patch.object(rc, "_probe_case", lambda f: True):
            self.assertTrue(rc.case_sensitive(str(self.tmp), str(self.own)), "a case-sensitive stand-in")

    def test_neither_answers(self):
        def fails(p, n):
            raise OSError(22, "unsupported")
        with mock.patch.object(os, "pathconf", fails), self.assertRaises(runtime_ports.Unsupported):
            rc.case_sensitive(str(self.tmp), None)
        with mock.patch.object(os, "pathconf", fails), mock.patch.object(rc, "_probe_case", lambda f: None), \
                self.assertRaises(runtime_ports.Unsupported):
            rc.case_sensitive(str(self.tmp), str(self.own))
        link = self.tmp / "own-link"
        link.symlink_to(self.own)
        with mock.patch.object(os, "pathconf", fails), self.assertRaises(runtime_ports.Unsupported):
            rc.case_sensitive(str(self.tmp), str(link))   # a platform folder that is a link isn't probed


class SandboxGit(unittest.TestCase):
    # measured 12-04 on 0.172 through `codex sandbox -P` with the proxy on (the port changes per run)
    SET = "CODEX_PROXY_GIT_SSH_COMMAND=1 ssh -o ProxyCommand='nc -X 5 -x 127.0.0.1:55279 %h %p'"

    def test_what_codexs_sandbox_sets_is_dropped_and_nothing_else(self):
        decl = [rc.sandbox_git_env()]
        self.assertEqual(git_allow.sandbox_set({"GIT_SSH_COMMAND": self.SET}, "/w", decl), (["GIT_SSH_COMMAND"], None))
        for other in (self.SET.replace("127.0.0.1", "10.0.0.1"), self.SET + " -v", "ssh -i key",
                      self.SET.replace("55279", "552790")):
            dropped, why = git_allow.sandbox_set({"GIT_SSH_COMMAND": other}, "/w", decl)
            self.assertTrue(why, other)
        self.assertTrue(git_allow.sandbox_set({"GIT_CONFIG_PARAMETERS": "'http.proxyAuthMethod=basic'"}, "/w", decl)[1],
                        "Codex sets no config pairs")

    def test_declared_beside_claudes(self):
        with mock.patch.object(runtime_ports, "protected_runtimes", lambda: ["claude", "codex"]):
            got = runtime_ports.sandbox_git_env()
        self.assertIn(rc.sandbox_git_env(), got)


class Rules(unittest.TestCase):
    def test_only_a_switched_on_project_is_told_of_brunna_git(self):
        plain = rc.rules_note()
        self.assertEqual(rc.rules_note({}), plain)
        self.assertEqual(rc.rules_note({"enforce": {"sandbox": True}}), plain)
        on = rc.rules_note({"enforce": {"sandbox": True, "git": "platform"}})
        self.assertTrue(on.startswith(plain))
        self.assertIn("`brunna git …`", on)
        self.assertIn("`brunna cap-run --cap uv -- uv …`", on)


class Confinement(tc.World):
    def test_a_switched_on_projects_session_is_refused_naming_the_proxy(self):
        on = {"proj": {"enforce": {"sandbox": True, "git": "platform"}}}
        with mock.patch.object(hubconf, "projects", lambda: on), mock.patch.object(rc, "unconfined", lambda project=None, state=None: None), \
                mock.patch.object(rc, "static_confinement", lambda *a, **k: None), \
                mock.patch.object(rc, "version_confinement", lambda v, project=None, exe=None, state=None: None):
            ok, why = rc.confinement("proj", self.ws, self.ws, None, "0.172.0")
        self.assertFalse(ok)
        self.assertIn("network proxy", why)
        def broken():
            raise OSError("unreadable")
        with mock.patch.object(hubconf, "projects", broken):
            self.assertIn("can't be read", rc.proxy_unrecorded("proj"), "a registry that can't be read refuses, said")
        off = {"proj": {"enforce": {"sandbox": True}}}
        with mock.patch.object(hubconf, "projects", lambda: off):
            self.assertIsNone(rc.proxy_unrecorded("proj"), "the other checks decide for any other project")
            self.assertEqual(rc.confinement("proj", self.ws, self.ws, None, "0.172.0"), (False, rc.unconfined()),
                             "B1's reason, unchanged")


class Shells(unittest.TestCase):
    """The startup files ZDOTDIR, BASH_ENV and ENV point at: the user's own file read, the wrappers first again."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        bin_ = policy.session_shell().parent
        self.wrappers = [bin_ / "git-wrapper", bin_ / "uv-wrapper"]
        self.decoy = self.tmp / "elsewhere" / "git-wrapper"   # another folder of that name: never moved
        self.decoy.mkdir(parents=True)
        self.user = self.tmp / "user-bin"
        self.user.mkdir()

    def run_(self, *argv):
        shell = policy.session_shell()
        env = {"HOME": str(self.home), "PATH": ":".join([str(self.decoy), *map(str, self.wrappers), "/x/*", "/usr/bin",
                                                         "/bin"]),
               "ZDOTDIR": str(shell), "BASH_ENV": str(shell / "env.sh"), "ENV": str(shell / "env.sh")}
        r = subprocess.run([*argv, 'printf %s "$PATH"'], env=env, capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
        return r.stdout.split(":")

    @unittest.skipUnless(shutil.which("zsh"), "no zsh here")
    def test_zsh_reads_the_users_file_and_puts_the_wrappers_first(self):
        (self.home / ".zshenv").write_text(f'export PATH="{self.user}:$PATH"\n')
        got = self.run_(shutil.which("zsh"), "-c")
        self.assertEqual(got[:4], [*map(str, self.wrappers), str(self.user), str(self.decoy)])

    @unittest.skipUnless(shutil.which("zsh"), "no zsh here")
    def test_what_the_users_files_write_in_zdotdir_stays_in_their_home(self):
        (self.home / ".zshrc").write_text('print -r -- x > "$ZDOTDIR/.zcompdump-probe"\n')
        got = self.run_(shutil.which("zsh"), "-ic")
        self.assertEqual(got[:2], list(map(str, self.wrappers)))
        self.assertTrue((self.home / ".zcompdump-probe").exists())
        self.assertFalse((policy.session_shell() / ".zcompdump-probe").exists())

    def test_bash_and_sh_put_the_wrappers_first(self):
        bash = shutil.which("bash")
        if bash:
            got = self.run_(bash, "-c")
            self.assertEqual(got[:3], [*map(str, self.wrappers), str(self.decoy)])
            self.assertIn("/x/*", got, "PATH split without globbing")

    def test_a_wrapper_not_on_path_isnt_added(self):
        self.wrappers = self.wrappers[1:]
        bash = shutil.which("bash")
        if bash:
            got = self.run_(bash, "-c")
            self.assertEqual(got[0], str(self.wrappers[0]))
            self.assertNotIn(str(policy.session_shell().parent / "git-wrapper"), got)


class Renderer(Fenced):
    """render-project-settings when the runtime can't render a switched-on project's files: said, nothing written."""

    def setUp(self):
        super().setUp()
        self.rps = ti.load_file("rps_codex_fence", BIN / "render-project-settings.py")
        import project_git
        import registry
        import skills_sync
        for p in (mock.patch.object(self.rps, "RENDERED", self.state / "rendered-settings"),
                  mock.patch.object(self.rps, "session_runtimes", lambda doc=None: ["codex"]),
                  mock.patch.object(self.rps.policy, "policy", lambda n, d, i: self.fpol()),
                  mock.patch.object(registry, "dirs", lambda doc: {"workspace": self.ws}),
                  mock.patch.object(project_git, "data", lambda *a, **k: []),
                  mock.patch.object(project_git, "job", lambda *a, **k: None),
                  mock.patch.object(skills_sync, "owned", lambda *a: None)):
            p.start()
            self.addCleanup(p.stop)
        (self.state / "rendered-settings").mkdir()

    def test_unsupported_is_drift_an_older_file_stays_and_switching_on_refuses(self):
        import registry
        older = self.ws / ".codex" / "config.toml"
        older.parent.mkdir()
        older.write_text("# rendered before the switch\n")
        on = {"enforce": {"sandbox": True, "git": "platform"}}
        with mock.patch.object(runtime_ports, "installed", lambda: ["codex"]), \
                mock.patch.object(registry, "refresh", lambda *a, **k: {"projects": {}}):
            with mock.patch.object(sys, "platform", "linux"):
                drift = self.rps.write_session_files("proj", {}, {}, False)
                gaps = git_broker.session_render_gaps("proj", on)
            self.assertEqual(git_broker.session_render_gaps("proj", on), [], "rendered here: nothing in the way")
        self.assertEqual(len(drift), 1)
        self.assertIn("no session files for proj", drift[0])
        self.assertEqual(older.read_text(), "# rendered before the switch\n", "left as it was")
        self.assertEqual(runtime_ports.rendered_session_files("proj", "codex"), {})
        self.assertEqual(len(gaps), 1)
        self.assertIn("older, unfenced", gaps[0])



class SessionRuntimes(unittest.TestCase):
    """A switched-on project gets the session files of every runtime found on the machine (r6 B1), whatever
    runtime.installed says; any other project only the installed ones'."""

    def test_switched_on_takes_what_is_found(self):
        rps = ti.load_file("rps_session_runtimes", BIN / "render-project-settings.py")
        import runtime_codex
        found = {"v": [{"kind": "npm", "path": "/x/codex", "version": "0.172.0", "via": "/x"}]}
        with mock.patch.object(runtime_ports, "installed", lambda: ["claude"]), \
                mock.patch.object(runtime_ports, "default_name", lambda: "claude"), \
                mock.patch.object(runtime_codex, "installs", lambda projects=None: found["v"]):
            on, off = {"enforce": {"sandbox": True, "git": "platform"}}, {"enforce": {"sandbox": True}}
            self.assertIn("codex", rps.session_runtimes(on))
            self.assertNotIn("codex", rps.session_runtimes(off))
            found["v"] = None   # can't be listed: never taken as none
            self.assertIn("codex", rps.session_runtimes(on))
            found["v"] = []   # none found: rendered all the same (a Codex installed later loads the fenced file)
            self.assertIn("codex", rps.session_runtimes(on))
            self.assertNotIn("codex", rps.session_runtimes(off))


if __name__ == "__main__":
    unittest.main()
