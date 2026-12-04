"""The git broker's allowlists (bin/git_allow.py; docs/design/git-broker.md, "The allowlists" and "Step 2 build list",
slice a), pure, on any OS: every subcommand in exactly one class, each refusal with its reason (unknown subcommands and
options, abbreviations, sticky shorts, -c keys, environment variables, an alias, the signing and submodule options, the
owner's other decisions), and a selecting environment running in place.

    bin/run-tests   (or brunna test)
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "bin"))
import git_allow as g  # noqa: E402


def kind(*argv, env=None, cwd=None):
    return g.classify(list(argv), env or {}, cwd)


_en = None


def setUpModule():
    """The reasons are read in English here (their texts in each language: tests/test_i18n_golden_git_broker.py)."""
    global _en
    from unittest import mock
    import os
    _en = mock.patch.dict(os.environ, {"AGENT_HUB_LANG_UI": "en", "BRUNNA_LANG_UI": "en"})
    _en.start()


def tearDownModule():
    _en.stop()


# What a tool's own sandbox set in every command, as its adapter declares it (runtime_claude.sandbox_git_env, measured
# there): its proxy's port changes per session, the safe.directory pairs only when the session folder is a repo
SANDBOX_PARAMS = "'http.proxyAuthMethod=basic' 'credential.http://127.0.0.1:49562.helper='"
SANDBOX_SSH = ("ssh -o ControlMaster=no -o ControlPath=none -o ProxyCommand=\"/bin/sh -c 'eval \\\"\\${SRT_SSH_PROXY_COMMAND"
               ":?unset, but GIT_SSH_COMMAND needs it}\\\"' sh '%h' %p\"")
SANDBOX_COUNT = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "/w/project",
                 "GIT_CONFIG_KEY_1": "safe.directory", "GIT_CONFIG_VALUE_1": "/w/project/*"}
SANDBOX_ENV = {"GIT_CONFIG_PARAMETERS": SANDBOX_PARAMS, "GIT_SSH_COMMAND": SANDBOX_SSH, "GIT_EDITOR": "true",
               **SANDBOX_COUNT}


CWD = "/w/project/sub"   # the call's working folder, inside the session folder SANDBOX_COUNT names


class SandboxSet(unittest.TestCase):
    """A session's own sandbox's git variables (git_allow.sandbox_set): exactly the values its runtime's adapter declares
    (runtime_ports.sandbox_git_env) dropped, never passed on; anything else in them refused as before."""

    def setUp(self):
        import runtime_claude
        from unittest import mock
        self.decl = [runtime_claude.sandbox_git_env()]
        p = mock.patch.object(g, "tables", lambda: self.decl)
        p.start()
        self.addCleanup(p.stop)

    def test_the_declared_forms_are_dropped(self):
        self.assertEqual(self.decl[0]["ssh_commands"], [SANDBOX_SSH])
        for env in (SANDBOX_ENV, {"GIT_CONFIG_PARAMETERS": SANDBOX_PARAMS}, SANDBOX_COUNT,
                    {"GIT_SSH_COMMAND": SANDBOX_SSH},
                    {"GIT_CONFIG_PARAMETERS": SANDBOX_PARAMS.replace("127.0.0.1:49562", "localhost:8080")},
                    # git's own form, 'key'='value', and one pair alone
                    {"GIT_CONFIG_PARAMETERS": "'http.proxyauthmethod'='basic'"}):
            with self.subTest(env=env):
                c = kind("commit", "-q", "-m", "x", env={**env, "GIT_AUTHOR_NAME": "a"}, cwd=CWD)
                self.assertEqual(c.kind, g.P1, c.reason)
                self.assertEqual(c.env, {"GIT_AUTHOR_NAME": "a"}, "none of them passed on")
                self.assertEqual(set(c.dropped), set(env) - {"GIT_EDITOR"})
        self.assertEqual(kind("commit", "-q", "-m", "x", env=SANDBOX_ENV, cwd="/w/project").kind, g.P1, "the folder itself")
        c = kind("commit", "-q", "-m", "x", env=SANDBOX_ENV, cwd=CWD)
        self.assertEqual(c.dropped, ["GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_KEY_1",
                                     "GIT_CONFIG_VALUE_0", "GIT_CONFIG_VALUE_1", "GIT_SSH_COMMAND"])

    def test_each_near_miss_is_refused(self):
        params = {
            "an extra pair": SANDBOX_PARAMS + " 'core.fsmonitor=x'",
            "another key": "'http.proxy=http://127.0.0.1:1'",
            "a helper with a value": "'credential.http://127.0.0.1:49562.helper=!sh -c x'",
            "another host": "'credential.http://example.com:49562.helper='",
            "https": "'credential.https://127.0.0.1:49562.helper='",
            "a path in the url": "'credential.http://127.0.0.1:49562/x.helper='",
            "another auth method": "'http.proxyAuthMethod=anyauth'",
            "an injected quote": "'http.proxyAuthMethod=basic' x'core.fsmonitor=x'",
            "a quote left open": "'http.proxyAuthMethod=basic",
            "text after a quote": "'http.proxyAuthMethod=basic'x",
            "no quotes": "http.proxyAuthMethod=basic",
            "a key with no value": "'http.proxyAuthMethod'",
            "a quoted quote": "'http.proxyAuthMethod=basic'\\'' 'core.fsmonitor=x'",
        }
        for what, value in params.items():
            with self.subTest(what):
                c = kind("commit", "-q", "-m", "x", env={**SANDBOX_ENV, "GIT_CONFIG_PARAMETERS": value}, cwd=CWD)
                self.assertEqual(c.kind, g.REFUSED, value)
                self.assertIn("GIT_CONFIG_PARAMETERS", c.reason)
        counts = {
            "a count mismatch": {**SANDBOX_COUNT, "GIT_CONFIG_COUNT": "1"},
            "a pair past the count": {**SANDBOX_COUNT, "GIT_CONFIG_KEY_2": "core.fsmonitor", "GIT_CONFIG_VALUE_2": "x"},
            "a pair missing": {k: v for k, v in SANDBOX_COUNT.items() if k != "GIT_CONFIG_VALUE_1"},
            "pairs with no count": {k: v for k, v in SANDBOX_COUNT.items() if k != "GIT_CONFIG_COUNT"},
            "a count that isn't one": {**SANDBOX_COUNT, "GIT_CONFIG_COUNT": "02"},
            "another key": {**SANDBOX_COUNT, "GIT_CONFIG_KEY_1": "core.hooksPath"},
            "two folders": {**SANDBOX_COUNT, "GIT_CONFIG_VALUE_1": "/elsewhere/*"},
            "everything safe": {**SANDBOX_COUNT, "GIT_CONFIG_VALUE_0": "*", "GIT_CONFIG_VALUE_1": "*/*"},
            "a relative folder": {**SANDBOX_COUNT, "GIT_CONFIG_VALUE_0": "p", "GIT_CONFIG_VALUE_1": "p/*"},
            "one safe.directory": {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory",
                                   "GIT_CONFIG_VALUE_0": "/w/project"},
            "the root": {**SANDBOX_COUNT, "GIT_CONFIG_VALUE_0": "/", "GIT_CONFIG_VALUE_1": "/*"},
            "a star": {**SANDBOX_COUNT, "GIT_CONFIG_VALUE_0": "/*", "GIT_CONFIG_VALUE_1": "/*/*"},
            "a folder not holding the call": {**SANDBOX_COUNT, "GIT_CONFIG_VALUE_0": "/w/other",
                                              "GIT_CONFIG_VALUE_1": "/w/other/*"},
            "a folder that only starts the same": {**SANDBOX_COUNT, "GIT_CONFIG_VALUE_0": "/w/proj",
                                                   "GIT_CONFIG_VALUE_1": "/w/proj/*"},
            "proxy pairs in the count": {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "http.proxyAuthMethod",
                                         "GIT_CONFIG_VALUE_0": "basic",
                                         "GIT_CONFIG_KEY_1": "credential.http://127.0.0.1:1.helper",
                                         "GIT_CONFIG_VALUE_1": ""},
            "a proxy pair beside the folder": {"GIT_CONFIG_COUNT": "3", **{k: v for k, v in SANDBOX_COUNT.items()
                                                                          if k != "GIT_CONFIG_COUNT"},
                                               "GIT_CONFIG_KEY_2": "http.proxyAuthMethod",
                                               "GIT_CONFIG_VALUE_2": "basic"},
        }
        for what, env in counts.items():
            with self.subTest(what):
                c = kind("commit", "-q", "-m", "x", env={"GIT_CONFIG_PARAMETERS": SANDBOX_PARAMS, **env}, cwd=CWD)
                self.assertEqual(c.kind, g.REFUSED, env)
                self.assertIn("GIT_CONFIG_", c.reason)
        for what, value in (("another command", "ssh -o ProxyCommand=x"), ("one more option", SANDBOX_SSH + " -v"),
                            ("another proxy variable", SANDBOX_SSH.replace("SRT_SSH_PROXY_COMMAND", "X"))):
            with self.subTest(what):
                c = kind("commit", "-q", "-m", "x", env={**SANDBOX_ENV, "GIT_SSH_COMMAND": value}, cwd=CWD)
                self.assertEqual(c.kind, g.REFUSED)
                self.assertIn("GIT_SSH_COMMAND", c.reason)
        for var in ("GIT_SSH", "GIT_SSH_VARIANT"):
            with self.subTest(var):
                c = kind("commit", "-q", "-m", "x", env={**SANDBOX_ENV, var: SANDBOX_SSH}, cwd=CWD)
                self.assertEqual(c.kind, g.REFUSED)
                self.assertIn(var, c.reason)

    def test_no_cwd_no_folder(self):
        c = kind("commit", "-q", "-m", "x", env=SANDBOX_ENV)
        self.assertEqual(c.kind, g.REFUSED, "the session folder is taken only when it holds the call")
        self.assertIn("GIT_CONFIG_COUNT", c.reason)

    def test_only_what_a_runtime_declares(self):
        self.decl = []
        for var, value in (("GIT_CONFIG_PARAMETERS", SANDBOX_PARAMS), ("GIT_SSH_COMMAND", SANDBOX_SSH)):
            c = kind("commit", "-q", "-m", "x", env={var: value}, cwd=CWD)
            self.assertEqual(c.kind, g.REFUSED, var)
        c = kind("commit", "-q", "-m", "x", env=SANDBOX_COUNT, cwd=CWD)
        self.assertEqual(c.kind, g.REFUSED)
        self.decl = [{**self.declared(), "safe_directory": False}]
        self.assertEqual(kind("commit", "-q", "-m", "x", env=SANDBOX_COUNT, cwd=CWD).kind, g.REFUSED)

    @staticmethod
    def declared():
        import runtime_claude
        return runtime_claude.sandbox_git_env()

    def test_the_installed_runtimes_declare_it(self):
        import runtime_ports
        from unittest import mock
        with mock.patch.object(runtime_ports, "protected_runtimes", lambda: ["claude", "none"]):
            self.assertEqual(runtime_ports.sandbox_git_env(), [self.declared()])
        with mock.patch.object(runtime_ports, "protected_runtimes", lambda: ["none"]):
            self.assertEqual(runtime_ports.sandbox_git_env(), [])

    def test_the_parser(self):
        self.assertEqual(g.config_parameters(SANDBOX_PARAMS), [("http.proxyAuthMethod", "basic"),
                                                             ("credential.http://127.0.0.1:49562.helper", "")])
        self.assertEqual(g.config_parameters("'a.b'='c d' 'e.f=g'"), [("a.b", "c d"), ("e.f", "g")])
        self.assertEqual(g.config_parameters("'it'\\''s.x=y'"), [("it's.x", "y")])
        self.assertEqual(g.config_parameters("'a.b'"), [("a.b", None)])
        for bad in ("'a", "a", "'a'b", "'a'='b", "'a'=b"):
            self.assertIsNone(g.config_parameters(bad), bad)


class Classes(unittest.TestCase):
    def test_each_class(self):
        cases = {
            g.IN_PLACE: [("status",), ("log", "--oneline"), ("diff", "--ext-diff"), ("branch",), ("branch", "-a"),
                         ("branch", "--list", "w*"), ("tag",), ("tag", "-l", "v*"), ("stash", "list"),
                         ("worktree", "list"), ("remote", "-v"), ("reflog",), ("config", "--get", "user.name"),
                         ("config", "user.name"), ("hash-object", "f"), ("fsck",), ("format-patch", "--stdout", "HEAD~1"),
                         ("apply", "--stat", "p"), ("clean", "-n"), ("--version",), (), ("commit", "--help"),
                         ("notes", "list"), ("archive", "HEAD")],
            g.P1: [("add", "."), ("rm", "--cached", "f"), ("commit", "-m", "x"), ("hash-object", "-w", "f"),
                   ("apply", "--cached", "p"), ("notes", "add", "-m", "n"), ("notes", "--ref", "x", "append", "-m", "n"),
                   ("gc",), ("branch", "x"), ("branch", "-d", "x"), ("tag", "v1"),
                   ("update-ref", "refs/heads/x", "HEAD"), ("symbolic-ref", "HEAD", "refs/heads/x"),
                   ("update-index", "--refresh"), ("read-tree", "HEAD"), ("write-tree",)],
            g.COMPOSED: [("rm", "f"), ("mv", "a", "b"), ("switch", "x"), ("checkout", "x"), ("reset", "--hard"),
                         ("merge", "x"), ("rebase", "x"), ("stash",), ("stash", "pop"), ("worktree", "add", "x"),
                         ("init", "x"), ("clone", "../u", "d"), ("apply", "p"), ("remote", "rename", "a", "b"),
                         ("pull", "../o"), ("fetch", "./b.bundle"), ("restore", "-S", "f"), ("cherry-pick", "x"),
                         ("revert", "x"), ("am", "p.mbox"), ("checkout", "HEAD", "--", "f")],
            g.NETWORK: [("fetch",), ("pull",), ("ls-remote", "origin"), ("clone", "https://e.invalid/u"),
                        ("pull", "origin"), ("fetch", "origin", "main"), ("clone", "host:path")],
            g.CONFIG: [("config", "user.name", "x"), ("config", "--unset", "user.name"), ("config", "set", "a.b", "c"),
                       ("remote", "add", "origin", "https://e.invalid/x"), ("remote", "set-url", "origin", "u"),
                       ("remote", "remove", "origin")],
        }
        seen = set()
        for want, argvs in cases.items():
            for argv in argvs:
                with self.subTest(argv):
                    c = kind(*argv)
                    self.assertEqual(c.kind, want, c.reason)
                    seen.add(argv)
        self.assertEqual(len(seen), sum(map(len, cases.values())), "each case in one class only")

    def test_the_ops_slice_a_runs(self):
        self.assertEqual({kind(*a).op for a in (("add", "."), ("rm", "--cached", "f"), ("commit", "-m", "x"),
                                                ("hash-object", "-w", "f"), ("apply", "--cached"),
                                                ("notes", "add", "-m", "n"), ("gc",))},
                         {"add", "rm-cached", "commit", "hash-object", "apply-cached", "notes-add", "gc"})

    def test_subcommand_classes_dont_overlap(self):
        groups = [g.READS, g.COMPOSED_SUBS, g.NETWORK_SUBS, set(g.REFUSED_SUBS)]
        for i, a in enumerate(groups):
            for b in groups[i + 1:]:
                self.assertFalse(a & b)


class Refusals(unittest.TestCase):
    def refused(self, *argv, env=None, says=""):
        c = kind(*argv, env=env)
        self.assertEqual(c.kind, g.REFUSED, (argv, c.kind))
        self.assertIn(says, c.reason)
        self.assertIn("nothing was run", g.message(c))
        return c

    def test_unknown_subcommands_and_aliases(self):
        self.refused("frob", says="git frob isn't one")
        self.refused("co", says="an alias is refused")

    def test_by_name(self):
        for sub in ("submodule", "filter-branch", "difftool", "mergetool", "hook", "bisect", "daemon", "send-email",
                    "credential", "credential-store", "remote-https", "fast-import", "bundle", "replace", "maintenance"):
            self.refused(sub)
        self.refused("archive", "--remote=u", "HEAD", says="--remote")
        self.refused("fsck", "--lost-found", says="lost-found")
        self.refused("hash-object", "-w", "--literally", "f", says="--literally")
        self.refused("format-patch", "-o", "d", "HEAD~1", says="--stdout")
        self.refused("reflog", "expire", says="expire")

    def test_unknown_options_and_abbreviations(self):
        self.refused("commit", "--exe", "x", says="unknown option --exe")
        self.refused("commit", "--mess=x", says="unknown option --mess")
        self.refused("add", "--chm=+x", "f", says="unknown option")
        self.refused("commit", "-mx", "-Z", says="unknown option -Z")
        self.refused("commit", "--author", says="needs a value")
        self.refused("add", "-n=1", says="unknown option -=")

    def test_sticky_shorts_and_clusters(self):
        c = kind("commit", "-qam", "msg")
        self.assertEqual(c.opts, [("-q", None), ("-a", None), ("-m", "msg")])
        c = kind("commit", "-mSave", "-a")
        self.assertEqual(c.opts, [("-m", "Save"), ("-a", None)])
        self.assertEqual(c.kind, g.P1, "a value holding S isn't signing")
        c = kind("commit", "-m", "-x", "--", "-p")
        self.assertEqual((c.kind, c.pos), (g.P1, ["-p"]), "after -- every argument is a path")
        c = kind("commit", "-m", "x", "--end-of-options", "--exe")
        self.assertEqual((c.kind, c.pos), (g.P1, ["--exe"]))

    def test_c_keys(self):
        self.refused("-c", "core.fsmonitor=x", "add", ".", says="core.fsmonitor")
        self.refused("-c", "core.hooksPath=/x", "commit", "-m", "x", says="core.hooksPath")
        self.refused("-c", "commit.gpgSign=true", "commit", "-m", "x", says="commit.gpgSign=false")
        self.refused("-c", "user.name", "add", ".", says="without a value")
        c = kind("-c", "user.name=a", "-c", "color.ui=always", "-c", "advice.x=false", "add", ".")
        self.assertEqual(c.kind, g.P1)
        self.assertEqual(c.gopts, ["-c", "user.name=a", "-c", "color.ui=always", "-c", "advice.x=false"])
        self.assertEqual(kind("-c", "core.fsmonitor=x", "status").kind, g.IN_PLACE, "in place runs as the caller")

    def test_environment(self):
        for var in ("GIT_EXTERNAL_DIFF", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_EXEC_PATH", "GIT_TEMPLATE_DIR",
                    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_PROXY_COMMAND",
                    "GIT_SOMETHING_NEW"):
            with self.subTest(var):
                self.refused("add", ".", env={var: "x"}, says=var)
        self.refused("add", ".", env={"GIT_TRACE": "/tmp/t"}, says="names a file")
        c = kind("add", ".", env={"GIT_TRACE": "1", "GIT_AUTHOR_NAME": "a", "LC_ALL": "C", "TZ": "UTC",
                                  "GIT_PAGER": "less", "PATH": "/x", "HOME": "/h"})
        self.assertEqual(c.kind, g.P1)
        self.assertEqual(c.env, {"GIT_TRACE": "1", "GIT_AUTHOR_NAME": "a", "LC_ALL": "C", "TZ": "UTC"})

    def test_a_selecting_environment_goes_in_place(self):
        for var in g.ENV_SELECT:
            with self.subTest(var):
                self.assertEqual(kind("commit", "-m", "x", env={var: "/x"}).kind, g.IN_PLACE)
        self.assertEqual(kind("--git-dir=/x", "commit", "-m", "x").kind, g.IN_PLACE)
        self.assertEqual(kind("--work-tree", "/x", "commit", "-m", "x").kind, g.IN_PLACE)
        self.assertEqual(kind("commit", "-m", "x", env={"GIT_DIR": ""}).kind, g.P1, "an empty one selects nothing")

    def test_signing_and_submodules(self):
        for argv in (("commit", "-S", "-m", "x"), ("commit", "--gpg-sign=K", "-m", "x"), ("tag", "-s", "v1"),
                     ("tag", "-as", "v1"), ("tag", "-u", "K", "v1"), ("tag", "--sign", "v1"),
                     ("merge", "-S", "x"), ("rebase", "--gpg-sign", "x")):
            self.refused(*argv, says="signing")
        self.refused("push", "--signed", says="brunna push")   # every push is the platform's (brunna push)
        for argv in (("clone", "--recurse-submodules", "u"), ("pull", "--recurse-submodules=yes"),
                     ("checkout", "--recurse-submodules", "x"), ("submodule", "add", "u")):
            self.refused(*argv, says="submodules")
        for argv in (("init", "--bare", "x"), ("clone", "--bare", "u"), ("clone", "--mirror", "u"),
                     ("init", "--separate-git-dir", "d", "x")):
            self.refused(*argv, says="bare or separate")

    def test_strategies(self):
        for argv in (("merge", "-s", "evil", "x"), ("merge", "-sevil", "x"), ("rebase", "--strategy=evil"),
                     ("pull", "--strategy", "evil"), ("cherry-pick", "--strategy=evil", "x"),
                     ("revert", "--strategy", "evil", "x")):
            self.refused(*argv, says="merge strategies")
        for s in g.STRATEGIES:
            self.assertEqual(kind("merge", "-s", s, "x").kind, g.COMPOSED)
        self.assertEqual(kind("cherry-pick", "-s", "x").kind, g.COMPOSED, "cherry-pick -s is --signoff")

    def test_interactive_and_editors(self):
        for argv in (("add", "-p"), ("add", "-ip"), ("add", "--patch"), ("add", "-e"), ("commit", "-p", "-m", "x"),
                     ("commit", "--interactive")):
            self.refused(*argv, says="apply --cached")
        for argv in (("commit", "-e", "-m", "x"), ("commit", "-c", "HEAD"), ("commit", "--squash=HEAD"),
                     ("commit", "--fixup=reword:HEAD"), ("notes", "add")):
            self.refused(*argv, says="editor")
        self.refused("commit", env={"EDITOR": "vim"}, says="-m or -F")
        self.assertEqual(kind("commit", env={"GIT_EDITOR": "true"}).kind, g.P1, "no editor of the caller's")
        self.assertEqual(kind("commit", "--amend", "--no-edit", env={"EDITOR": "vim"}).kind, g.P1)
        self.assertEqual(kind("commit", "-F", "-", env={"VISUAL": "code"}).kind, g.P1)

    def test_config_forms(self):
        self.refused("config", "--global", "user.name", "x", says="repo's own config")
        self.refused("config", "--add", "a.b", "c", says="--add")
        self.refused("config", "--unset-all", "a.b", says="--unset-all")
        self.refused("config", "--bool", "a.b", "true", says="plain values")
        self.refused("config", "--unset", "a.b", "c", says="one key")
        c = kind("config", "--local", "user.name", "x")
        self.assertEqual((c.kind, c.op, c.pos), (g.CONFIG, "config-set", ["user.name", "x"]))
        self.refused("remote", "add", "-f", "o", "u", says="unknown option -f")
        self.refused("remote", "set-url", "--push", "o", "u", says="--push")
        self.refused("remote", "add", "-bad", "u", says="")
        self.refused("remote", "add", "o/x", "u", says="plain remote name")
        self.refused("remote", "set-branches", "o", "x", says="set-branches")

    def test_notes_ref(self):
        self.refused("notes", "--ref", "refs/heads/main", "add", "-m", "x", says="notes refs")
        self.refused("notes", "--ref", "../x", "add", "-m", "x", says="notes refs")
        self.assertEqual(kind("notes", "--ref=refs/notes/x", "add", "-m", "x").kind, g.P1)

    def test_relevant_env_keeps_only_what_is_read(self):
        env = {"PATH": "/x", "HOME": "/h", "GIT_DIR": "d", "LANG": "C", "EDITOR": "vim", "SSH_AUTH_SOCK": "/s",
               "LC_CTYPE": "UTF-8", "AWS_SECRET": "k"}
        self.assertEqual(g.relevant_env(env), {"GIT_DIR": "d", "LANG": "C", "EDITOR": "vim", "LC_CTYPE": "UTF-8"})


class PreCommitClone(unittest.TestCase):
    """The pre-commit framework's clone of a hook repo (docs/design/git-broker.md, "Step 3, the pre-commit framework's
    own repos", M8): each of its calls classified as the broker serves it (`submodule update` is the broker's to answer:
    done where there is no submodule, tests/test_git_hooks.py PreCommitRepos)."""
    refused = Refusals.refused

    def test_its_calls(self):
        c = kind("-c", "core.useBuiltinFSMonitor=false", "init", "--template=", "/h/repo1")
        self.assertEqual((c.kind, c.op, c.pos, c.gopts), (g.COMPOSED, "init", ["/h/repo1"],
                                                          ["-c", "core.useBuiltinFSMonitor=false"]))
        c = kind("-c", "core.useBuiltinFSMonitor=false", "remote", "add", "origin", "https://e.invalid/h.git")
        self.assertEqual((c.kind, c.op), (g.CONFIG, "remote-add"))
        self.refused("-c", "protocol.version=2", "fetch", "origin", "v1", "--depth=1", says="shallow")
        self.assertEqual(kind("-c", "protocol.version=2", "fetch", "origin", "--tags").op, "fetch-net")
        self.assertEqual(kind("checkout", "v1").op, "checkout")
        for argv in (("-c", "protocol.version=2", "submodule", "update", "--init", "--recursive", "--depth=1"),
                     ("submodule", "update", "--init", "--recursive"), ("submodule", "update", "--depth", "3")):
            c = kind(*argv)
            self.assertEqual((c.kind, c.op), (g.SUBMODULE, "submodule-update"), argv)

    def test_the_inert_keys_are_pinned(self):
        self.refused("-c", "core.useBuiltinFSMonitor=true", "add", ".", says="core.useBuiltinFSMonitor=false")
        self.refused("-c", "protocol.version=1", "add", ".", says="protocol.version=2")
        self.assertEqual(kind("-c", "CORE.USEBUILTINFSMONITOR=FALSE", "add", ".").kind, g.P1)

    def test_template_only_empty(self):
        self.refused("init", "--template", "/h/r", says="only empty")
        self.refused("init", "--template=/t", "/h/r", says="only empty")
        self.refused("init", "--template=~", says="only empty")

    def test_only_that_submodule_form(self):
        self.refused("submodule", "update", "--init", "path", says="submodules aren't served")
        self.refused("submodule", "update", "--", "path", says="submodules aren't served")
        self.refused("submodule", "update", "--remote", says="unknown option --remote")
        self.refused("submodule", "update", "--depth=x", says="--depth takes a number")
        self.refused("submodule", "--quiet", "update", says="submodules aren't served")
        for action in ("add", "init", "sync", "foreach", "status", "deinit", "absorbgitdirs", "set-url"):
            self.refused("submodule", action, "x", says="submodules aren't served")
        self.refused("submodule", says="submodules aren't served")
        self.refused("submodule", "update", "--recurse-submodules", says="submodules aren't served")


if __name__ == "__main__":
    unittest.main()
