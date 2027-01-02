"""Installed services (docs/design/service-ecosystem.md, step 2a): entries, names, the fetch's rules, and a fixture
service added from a local repository, set up and run under its own read model (where this machine can sandbox)."""
from __future__ import annotations

import json
from unittest import mock
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import installed_services as svc  # noqa: E402
import isolation  # noqa: E402
import names  # noqa: E402
import service_fetch  # noqa: E402

COMMIT = "a" * 40
ENTRY = {"v": 1, "name": "echo-svc", "url": "https://example.org/x.git", "ref": None, "commit": "a" * 40, "interface": 1,
         "run": {"cli": "sh cli.sh", "mcp": "sh cli.sh mcp", "setup": []},
         "granted": {"models": {}, "secrets": [], "principal": False, "network": []}, "added": "2026-11-29"}


def entry(**kw) -> dict:
    e = {"v": 1, "name": "echo-svc", "url": "https://example.org/x.git", "ref": None, "commit": COMMIT,
         "interface": 1, "run": {"cli": "sh cli.sh", "mcp": "sh cli.sh mcp", "setup": []},
         "granted": {"models": {}, "secrets": ["ECHO_KEY"], "principal": False, "network": []},
         "added": "2026-11-28"}
    e.update(kw)
    return e


class Entries(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(svc.entry_problems(entry(), "echo-svc"), [])

    def test_invalid(self):
        for kw in ({"v": 2}, {"name": "Echo"}, {"commit": "abc"}, {"interface": 0}, {"interface": True},
                   {"url": "-x"}, {"run": {"cli": "a"}}, {"granted": {"secrets": ["lower"]}},
                   {"granted": {"principal": "yes"}}, {"port": 1}):
            with self.subTest(kw=kw):
                self.assertTrue(svc.entry_problems(entry(**kw), "echo-svc"))
        self.assertTrue(svc.entry_problems(entry(), "other"))
        self.assertTrue(svc.entry_problems([], None))


class Fetch(unittest.TestCase):
    def test_urls(self):
        for url in ("https://github.com/a/b.git", "ssh://git@host/a/b", "git@github.com:a/b.git"):
            self.assertIsNone(service_fetch.url_problem(url), url)
        for url in ("-u", "--upload-pack=x", "ext::sh -c x", "/local/path", "file:///x", "http://a/b", "a b"):
            self.assertIsNotNone(service_fetch.url_problem(url), url)
        self.assertIsNone(service_fetch.url_problem("/local/path", allow_local=True))

    def test_refs(self):
        for ref in ("v1.2.3", "main", "release/2", "a" * 40):
            self.assertIsNone(service_fetch.ref_problem(ref), ref)
        for ref in ("-x", "a..b", "a b", "x.lock"):
            self.assertIsNotNone(service_fetch.ref_problem(ref), ref)


MANIFEST = """v: 1
name: echo-svc
what: "A test service"
interface: 1
setup: ["echo ok > built.txt"]
cli: {run: "sh cli.sh"}
mcp: {run: "sh cli.sh mcp"}
secrets: [{name: ECHO_KEY, what: "a key", optional: true}]
"""
CLI = r"""case "$1" in
--help) echo "echo-svc help";;
read) if cat "$2" >/dev/null 2>&1 || ls "$2/" >/dev/null 2>&1; then echo "ALLOWED"; else echo "REFUSED"; fi;;
write) if (echo x > "$2") 2>/dev/null; then echo "ALLOWED"; else echo "REFUSED"; fi;;
env) env;;
link) if ln "$2" "$3" 2>/dev/null; then echo "LINKED"; else echo "REFUSED"; fi;;
sleep) sleep "$2";;
flood) head -c 20000000 /dev/zero | tr '\\0' x;;
bigfile) head -c 20000000 /dev/zero > "$BRUNNA_SERVICE_STATE/big" && echo WROTE;;
swap) if rm -rf "$2" 2>/dev/null && ln -s "$3" "$2" 2>/dev/null; then echo "SWAPPED"; else echo "REFUSED"; fi;;
importdata) mkdir -p "$BRUNNA_SERVICE_STATE/imported" && cp -R "$2/." "$BRUNNA_SERVICE_STATE/imported/" && echo "IMPORTED";
  if (echo x > "$2/planted") 2>/dev/null; then echo "WROTE-THE-COPY"; fi
  env | grep -i -c "_proxy=" | sed 's/^/proxies=/'; echo "key=${ECHO_KEY:-none}"
  ;;
esac
"""
DRIVER = """import importlib.util, sys
sys.path.insert(0, sys.argv[1] + "/bin")
spec = importlib.util.spec_from_file_location("svccmd", sys.argv[1] + "/bin/service-cmd.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.guard = lambda: None
sys.exit(m.main(sys.argv[2:]))
"""


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


class Instance(unittest.TestCase):
    """A throwaway instance (config, state, secrets, services root of its own) and a fixture repo."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ("config/projects", "state", "secrets", "services", "src"):
            (self.tmp / d).mkdir(parents=True)
        (self.tmp / "config" / "brunna.json").write_text(json.dumps(
            {"v": 1, "services_root": str(self.tmp / "services"), "registry_dir": "projects"}))
        self.src = self.tmp / "src"
        (self.src / "brunna-service.yaml").write_text(MANIFEST)
        (self.src / "cli.sh").write_text(CLI)
        git("init", "-q", cwd=self.src)
        git("add", "-A", cwd=self.src)
        git("commit", "-qm", "init", cwd=self.src)
        (self.tmp / "drive.py").write_text(DRIVER)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(names.ENV_NEW)}
        for var, sub in (("CONFIG", "config"), ("STATE", "state"), ("SECRETS", "secrets")):
            names.env_set(self.env, var, str(self.tmp / sub))
        names.env_set(self.env, "SERVICE_ALLOW_LOCAL", "1")
        names.env_set(self.env, "SERVICE_WITHDRAWN_REMOTE", "-")   # never the platform's own remote from a test
        self.env["CALLER_SECRET_TOKEN"] = "leak"
        (self.tmp / "state" / "probe").write_text("x")   # the confinement probe reads a file in the platform's state
        import hubconf
        main_state = hubconf._main_checkout(ROOT) / ".state"
        # a test tree's own state folder may be there and empty (the Linux container's copy): give the probe a file
        # in it; a real install's always has some, and is never written here
        if main_state.is_dir() and not any(e.is_file() for e in main_state.iterdir()):
            (main_state / "probe").write_text("x")

    def cli(self, *args, stdin: str = "") -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(self.tmp / "drive.py"), str(ROOT), *args], env=self.env,
                              input=stdin, text=True, capture_output=True, timeout=300)

    def code(self) -> pathlib.Path:
        return next((self.tmp / "services" / "echo-svc" / "code").iterdir())


@unittest.skipIf(isolation.can_sandbox(), "this machine can't sandbox")
class AddAndRun(Instance):
    def test_add_run_and_the_read_model(self):
        r = self.cli("add", str(self.src), "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.tmp / "config" / "services" / "echo-svc.yaml").exists())
        code, base = self.code(), self.tmp / "services" / "echo-svc"
        self.assertEqual((code / "built.txt").read_text().strip(), "ok")   # setup wrote its code folder
        self.assertEqual(self.cli("secret", "echo-svc", "ECHO_KEY", stdin="s3cret\n").returncode, 0)
        out = self.cli("run", "echo-svc", "--", "--help")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("echo-svc help", out.stdout)

        def probe(kind, path):
            return self.cli("run", "echo-svc", "--", kind, str(path)).stdout.strip().splitlines()[-1]
        self.assertEqual(probe("read", code / "cli.sh"), "ALLOWED")
        self.assertEqual(probe("write", base / "state" / "x"), "ALLOWED")
        for path in (self.tmp / "config" / "brunna.json", base / "secrets" / "ECHO_KEY", base / "repo.git" / "HEAD",
                     self.tmp / "secrets", pathlib.Path.home(), "/tmp"):
            with self.subTest(read=path):
                self.assertEqual(probe("read", path), "REFUSED")
        # Landlock has no git fence (a stated limit, docs/design/service-ecosystem.md 2a): only Seatbelt refuses a .git
        # in any case too: git finds .GIT/HEAD through .git on a case-insensitive file system
        fenced = [base / "state" / n for n in (".git", ".GIT", "Head")] if isolation.adapter()[0] == "seatbelt" else []
        for path in (code / "x", base / "secrets" / "x", *fenced, self.tmp / "config" / "x",
                     "/tmp/brunna-service-probe"):
            with self.subTest(write=path):
                self.assertEqual(probe("write", path), "REFUSED")
        env = self.cli("run", "echo-svc", "--", "env").stdout
        self.assertNotIn("CALLER_SECRET_TOKEN", env)   # nothing of the caller's environment
        self.assertIn("ECHO_KEY=s3cret", env)
        self.assertIn(f"{svc.STATE_ENV}={base / 'state'}", env)
        self.assertIn(f"{svc.CALLER_ENV}=owner", env)

        r = self.cli("remove", "echo-svc")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((base / "code").exists())
        self.assertTrue((base / "state").exists())
        self.assertFalse((self.tmp / "config" / "services" / "echo-svc.yaml").exists())

    def test_its_folders_stay_its_own(self):
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        base, victim = self.tmp / "services" / "echo-svc", self.tmp / "victim"
        victim.mkdir()
        (victim / "secret.txt").write_text("owner's")
        out = self.cli("run", "echo-svc", "--", "swap", str(base / "state"), str(victim)).stdout
        if isolation.adapter()[0] == "seatbelt":   # Landlock: removing state/ needs a right on base it doesn't have
            self.assertIn("REFUSED", out)
        # and a link put there some other way is refused before anything runs or is made
        shutil.rmtree(base / "state")
        (base / "state").symlink_to(victim)
        r = self.cli("run", "echo-svc", "--", "read", str(victim / "secret.txt"))
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("ALLOWED", r.stdout)
        self.assertFalse((victim / "home").exists())

    def test_no_hard_link_to_a_file_it_cant_read(self):
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        victim = self.tmp / "victim.txt"
        victim.write_text("owner's")
        state = self.tmp / "services" / "echo-svc" / "state"
        out = self.cli("run", "echo-svc", "--", "link", str(victim), str(state / "l")).stdout
        self.assertIn("REFUSED", out)
        self.assertFalse((state / "l").exists())

    def test_a_running_cli_holds_off_remove(self):
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        names.env_set(self.env, "SERVICE_LOCK_WAIT", "1")
        running = subprocess.Popen([sys.executable, str(self.tmp / "drive.py"), str(ROOT), "run", "echo-svc", "--",
                                    "sleep", "4"], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(running.wait)
        import time
        time.sleep(1.5)
        r = self.cli("remove", "echo-svc")
        self.assertEqual(r.returncode, 1)
        self.assertTrue((self.tmp / "config" / "services" / "echo-svc.yaml").exists())

    def test_required_secrets_are_checked(self):
        (self.src / "brunna-service.yaml").write_text(MANIFEST.replace(
            "secrets: [{name: ECHO_KEY, what: \"a key\", optional: true}]",
            "secrets: [{name: ECHO_KEY, what: \"a key\", optional: true}, {name: NEED_KEY, what: x}]"))
        git("commit", "-qam", "need", cwd=self.src)
        # no terminal: a required secret can't be asked, so add refuses; the entry is made by hand here instead
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 1)
        code = subprocess.run([sys.executable, "-c", """
import sys; sys.path.insert(0, sys.argv[1]); import installed_services as s
e = {"secrets_required": ["NEED_KEY"]}
print(len(s.secret_problems("echo-svc", e)), len(s.secret_problems("echo-svc", {"secrets_required": []})))
""", str(ROOT / "bin")], env=self.env, text=True, capture_output=True)
        self.assertEqual(code.stdout.split(), ["1", "0"], code.stderr)

    def test_nothing_setup_starts_outlives_it(self):
        (self.src / "brunna-service.yaml").write_text(MANIFEST.replace(
            "echo ok > built.txt", "(sleep 2; echo late > late.txt) & echo ok > built.txt"))
        git("commit", "-qam", "late", cwd=self.src)
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        import time
        time.sleep(3)
        self.assertFalse((self.code() / "late.txt").exists())

    def test_a_failing_setup_leaves_nothing(self):
        (self.src / "brunna-service.yaml").write_text(MANIFEST.replace("echo ok > built.txt", "exit 3"))
        git("commit", "-qam", "fail", cwd=self.src)
        r = self.cli("add", str(self.src), "--yes")
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.tmp / "services" / "echo-svc").exists())
        self.assertFalse((self.tmp / "config" / "services" / "echo-svc.yaml").exists())


class Refused(Instance):
    def test_bad_manifest_refused_before_checkout(self):
        (self.src / "brunna-service.yaml").write_text("v: 1\nname: echo-svc\n")
        git("commit", "-qam", "bad", cwd=self.src)
        r = self.cli("add", str(self.src), "--yes")
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.tmp / "services" / "echo-svc").exists())

    def test_remove_takes_only_a_service_name(self):
        (self.tmp / "config" / "projects" / "foo.yaml").write_text("v: 2\n")
        r = self.cli("remove", "../projects/foo")
        self.assertEqual(r.returncode, 1)
        self.assertTrue((self.tmp / "config" / "projects" / "foo.yaml").exists())

    def test_local_source_needs_the_test_switch(self):
        names.env_set(self.env, "SERVICE_ALLOW_LOCAL", "")
        r = self.cli("add", str(self.src), "--yes")
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.tmp / "services" / "echo-svc").exists())

    def test_name_clashes(self):
        (self.tmp / "config" / "projects" / "Echo-Svc.yaml").write_text("v: 2\nname: Echo-Svc\n")
        out = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                              "import installed_services as s; "
                              "print(s.clash('echo-svc', {'Echo-Svc': {}}), s.clash('idea-3', {}), "
                              "s.clash('fine-name', {}))", str(ROOT / "bin")],
                             env=self.env, text=True, capture_output=True)
        first, idea, fine = out.stdout.strip().rsplit(" ", 2)[0], out.stdout, out.stdout.strip().split()[-1]
        self.assertNotEqual(first, "None", out.stderr)
        self.assertIn("idea", idea)
        self.assertEqual(fine, "None")


@unittest.skipIf(isolation.can_sandbox(), "this machine can't sandbox")
class Updates(Instance):
    """Step 2b: following release tags."""

    def tag(self, name: str, cli_word: str | None = None, manifest: str | None = None, force: bool = False):
        if manifest is not None:
            (self.src / "brunna-service.yaml").write_text(manifest)
        if cli_word is not None:
            (self.src / "cli.sh").write_text(CLI.replace('--help) echo "echo-svc help"', f'--help) echo "{cli_word}"'))
        git("commit", "-qam", name, "--allow-empty", cwd=self.src)
        git("tag", *(["-f"] if force else []), name, cwd=self.src)

    def entry(self) -> dict:
        import yaml
        return yaml.safe_load((self.tmp / "config" / "services" / "echo-svc.yaml").read_text())

    def age(self, days: int = 4) -> None:
        """Every sighting made `days` older (the three days' wait, step 8)."""
        import datetime
        f = self.tmp / "state" / "services" / "sightings.json"
        d = json.loads(f.read_text())
        for tags in d.values():
            for s in tags.values():
                s["first"] = (datetime.datetime.fromisoformat(s["first"]) - datetime.timedelta(days=days)).isoformat()
        f.write_text(json.dumps(d))

    def test_follows_release_tags_and_stops_where_it_should(self):
        self.tag("v1.0.0", "one")
        self.assertEqual(self.cli("add", str(self.src), "--ref", "v1.0.0", "--yes").returncode, 0)
        first = self.entry()
        self.assertEqual((first["follow"], list(first["tags"])), ("tags", ["v1.0.0"]))
        self.tag("v1.1.0-rc1", "rc")
        self.tag("v1.1.0", "one-one")
        self.cli("update", "--all")
        self.assertEqual(self.entry()["ref"], "v1.0.0")   # seen today: waits three days
        self.age()
        self.cli("update", "--all")
        e = self.entry()
        self.assertEqual((e["ref"], e["previous"]), ("v1.1.0", first["commit"]))
        self.assertIn("one-one", self.cli("run", "echo-svc", "--", "--help").stdout)
        code = self.tmp / "services" / "echo-svc" / "code"
        self.assertEqual({c.name for c in code.iterdir()}, {e["commit"], first["commit"]})   # the previous one kept

        # asks for more (a new required secret): not taken, said
        self.tag("v1.2.0", "more", MANIFEST.replace("secrets: [{name: ECHO_KEY, what: \"a key\", optional: true}]",
                                  "secrets: [{name: ECHO_KEY, what: \"a key\", optional: true}, {name: NEW_KEY, what: x}]"))
        self.cli("update", "--all")
        self.age()
        r = self.cli("update", "--all")
        self.assertIn("NEW_KEY", r.stderr)
        self.assertEqual(self.entry()["ref"], "v1.1.0")

        # a failing setup: not taken
        self.tag("v1.3.0", manifest=MANIFEST.replace("echo ok > built.txt", "exit 4"))
        self.cli("update", "--all")
        self.age()
        self.cli("update", "--all")
        self.assertEqual(self.entry()["ref"], "v1.1.0")
        self.assertEqual({c.name for c in code.iterdir()}, {e["commit"], first["commit"]})

        # a moved tag stops everything
        git("tag", "-d", "v1.2.0", "v1.3.0", cwd=self.src)
        git("tag", "-f", "v1.1.0", "HEAD~3", cwd=self.src)
        self.tag("v1.4.0", "four", manifest=MANIFEST)
        r = self.cli("update", "--all")
        self.assertIn("v1.1.0", r.stderr)
        self.assertEqual(self.entry()["ref"], "v1.1.0")

    def test_a_ref_by_hand_pins_it(self):
        self.tag("v1.0.0", "one")
        self.assertEqual(self.cli("add", str(self.src), "--ref", "v1.0.0", "--yes").returncode, 0)
        git("branch", "dev", cwd=self.src)
        self.tag("v1.1.0", "one-one")
        git("tag", "-f", "v1.0.0", "v1.1.0", cwd=self.src)   # moved
        r = self.cli("update", "echo-svc", "--ref", "dev", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        e = self.entry()
        self.assertEqual((e["ref"], e["follow"], e["tags"]), ("dev", "none", {}))
        self.cli("update", "--all")   # a pin isn't followed: still at dev
        self.assertEqual(self.entry()["ref"], "dev")
        # taking a release tag by hand after a move: follows again, with only that tag recorded
        r = self.cli("update", "echo-svc", "--ref", "v1.1.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        e = self.entry()
        self.assertEqual((e["follow"], list(e["tags"])), ("tags", ["v1.1.0"]))

    def test_two_spellings_of_one_version(self):
        self.tag("v1.0.0", "one")
        self.tag("1.0.0", "other")
        r = self.cli("add", str(self.src), "--ref", "v1.0.0", "--yes")
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.tmp / "services" / "echo-svc").exists())

    def test_backup_takes_state_and_secrets_only(self):
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        self.cli("secret", "echo-svc", "ECHO_KEY", stdin="v\n")
        out = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import backup; "
                              "print([str(f) for _n, f, _x in backup.services()])", str(ROOT / "bin")],
                             env=self.env, text=True, capture_output=True)
        base = self.tmp / "services" / "echo-svc"
        self.assertEqual(eval(out.stdout.strip().splitlines()[-1]), [str(base / "state"), str(base / "secrets")],
                         out.stderr)


class SandboxedConsumers(Instance):
    """Step 3b: who a sandboxed project is served (consumed(), the session's runtime given)."""

    def consumed(self, callers=None, runtime="claude"):
        import yaml
        ws = self.tmp / "boxed"
        ws.mkdir(exist_ok=True)
        (self.tmp / "config" / "services").mkdir(exist_ok=True)
        entry = {**__import__("copy").deepcopy(ENTRY), **({"callers": callers} if callers is not None else {})}
        (self.tmp / "config" / "services" / "echo-svc.yaml").write_text(yaml.safe_dump(entry))
        (self.tmp / "config" / "projects" / "boxed.yaml").write_text(yaml.safe_dump(
            {"v": 2, "name": "boxed", "paths": {"workspace": str(ws)}, "enforce": {"sandbox": True},
             "consumes": [{"contract": "service", "from": "echo-svc", "v": 1}]}))
        subprocess.run([sys.executable, str(ROOT / "bin" / "registry.py"), "refresh"], env=self.env, capture_output=True)
        r = subprocess.run([sys.executable, "-c", "import json, sys; sys.path.insert(0, sys.argv[1]); import service_index as s; "
                            "ok, why = s.consumed('boxed', runtime=None if sys.argv[2] == '-' else sys.argv[2]); "
                            "print(json.dumps([x.name for x in ok]))", str(ROOT / "bin"), runtime or "-"],
                           env=self.env, text=True, capture_output=True)
        return json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else r.stderr

    def test_only_by_name_and_only_in_a_confining_runtime(self):
        self.assertEqual(self.consumed(), [])                       # default callers: never a sandboxed project
        self.assertEqual(self.consumed(["boxed"]), ["echo-svc"])
        self.assertEqual(self.consumed(["boxed"], runtime="codex"), [])   # doesn't confine its sessions
        self.assertEqual(self.consumed(["boxed"], runtime=None), [])      # can't be told


class SessionRuntime(unittest.TestCase):
    def test_the_nearest_session_process(self):
        import runtime_ports
        if "claude" not in runtime_ports.installed():
            self.skipTest("Claude Code's adapter isn't installed here")
        desktop = "/Users/u/.claude/remote/ccd-cli/2.1.325-1b2c3c6aecdd --output-format stream-json"
        self.assertEqual(runtime_ports.session_runtime([(9, "/bin/zsh"), (8, desktop), (1, "/sbin/launchd")]), "claude")
        self.assertEqual(runtime_ports.session_runtime([(9, "/Users/u/.local/share/claude/versions/2.1.330")]), "claude")
        self.assertIsNone(runtime_ports.session_runtime([(9, "node /Users/u/.claude/plugins/x/server.js"),
                                                         (1, "/sbin/launchd")]))
        self.assertIsNone(runtime_ports.session_runtime([(1, "/sbin/launchd")]))
        self.assertEqual(runtime_ports.session_runtime([(1, "claude --resume")]), "claude")   # a container's init
        if "codex" not in runtime_ports.installed():   # an uninstalled runtime's session inside Claude's: unknown
            self.assertIsNone(runtime_ports.session_runtime([(9, "/usr/local/bin/codex"), (8, desktop)]))


class Manifests(unittest.TestCase):
    def test_a_link_a_fifo_or_too_big_is_refused(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "secret").write_text("v: 1\nname: secret-content\n")
        for how in ("link", "fifo", "big"):
            with self.subTest(how=how):
                f = tmp / "brunna-service.yaml"
                if f.exists() or f.is_symlink():
                    f.unlink()
                if how == "link":
                    f.symlink_to(tmp / "secret")
                elif how == "fifo":
                    os.mkfifo(f)
                else:
                    f.write_text("x" * (70 << 10))
                import service_manifest
                doc, errs = service_manifest.check(tmp)
                self.assertIsNone(doc)
                self.assertTrue(errs)
                self.assertNotIn("secret-content", " ".join(errs))


@unittest.skipIf(isolation.can_sandbox(), "this machine can't sandbox")
class Asking(Instance):
    """Step 4: a program's own records to the owner, through its outbox; the built-in owner side's answer back."""

    def setUp(self):
        super().setUp()
        cfg = json.loads((self.tmp / "config" / "brunna.json").read_text())
        cfg.update({"mailbox": {"records": True}, "bus_dir": str(self.tmp / "bus"), "principal_handoff":
                    {"send_version": "0.6", "principal_side_reads": ["0.5", "0.6"]}})
        (self.tmp / "config" / "brunna.json").write_text(json.dumps(cfg))
        (self.src / "brunna-service.yaml").write_text(MANIFEST + "principal: true\n")
        git("commit", "-qam", "asks", cwd=self.src)
        r = self.cli("add", str(self.src), "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.state = self.tmp / "services" / "echo-svc" / "state"

    def hb(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "bin" / "hubbus"), *args], env=self.env, text=True,
                              capture_output=True, timeout=120)

    def owner(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "bin" / "owner.py"), *args], env=self.env, text=True,
                              capture_output=True, timeout=120)

    def put(self, name: str, entry) -> None:
        box = self.state / ".brunna" / "outbox"
        box.mkdir(parents=True, exist_ok=True)
        (box / f"{name}.json").write_text(json.dumps(entry))

    def question(self, key="svc-echo-svc-q1", **over) -> dict:
        rec = {"ph": "0.6", "ext": "decisions/0.6", "project": "echo-svc", "origin": "requester",
               "by": "project:echo-svc", "id": f"r:{key}", "type": "raised", "key": key, "ts": "2026-11-29T03:00:00Z",
               "terms": {"text": "Delete 30 GB of old results? a: delete; b: keep. Dismissed or unanswered: kept. Only "
                                 "the options are acted on.",
                         "options": [{"id": "a", "label": "Delete them"}, {"id": "b", "label": "Keep them"}],
                         "default": "b"}, "terms_rev": 1}
        rec.update(over)
        return rec

    def view(self) -> dict:
        return json.loads((self.state / ".brunna" / "inbox.json").read_text())

    def test_asked_answered_and_back(self):
        self.put("1", {"v": 1, "op": "record", "record": self.question()})
        r = self.hb("dispatch")
        self.assertFalse((self.state / ".brunna" / "outbox" / "1.json").exists(), r.stderr)
        v = self.view()
        self.assertEqual([x["record"]["type"] for x in v["records"]], ["raised"], v)
        self.assertEqual(v["key_prefix"], "svc-echo-svc-")
        self.assertTrue(v["program_sides"])
        r = self.owner("answer", "svc-echo-svc-q1", "Keep them")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.hb("dispatch")
        settled = [x["record"] for x in self.view()["records"] if x["record"]["type"] == "settled"]
        self.assertEqual(settled[-1]["answer"], {"option": "b", "text": "Keep them"})
        self.assertNotIn("note", settled[-1])

    def test_refused(self):
        bad = [("letter", {"v": 1, "op": "send", "to": "owner", "type": "question", "text": "x"}),
               ("other-by", {"v": 1, "op": "record", "record": self.question(by="project:someone")}),
               ("other-project", {"v": 1, "op": "record", "record": self.question(project="someone")}),
               ("no-prefix", {"v": 1, "op": "record", "record": self.question(key="q2", id="r:q2")}),
               ("no-default", {"v": 1, "op": "record", "record": self.question(
                   key="svc-echo-svc-q3", id="r:svc-echo-svc-q3",
                   terms={"text": "x", "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]})}),
               ("settled", {"v": 1, "op": "record", "record": self.question(type="settled")})]
        for name, entry in bad:
            self.put(name, entry)
        self.hb("dispatch")
        v = self.view()
        self.assertEqual(v["records"], [])
        self.assertEqual(len(v["refused"]), len(bad), v["refused"])

    def test_a_folder_in_the_outbox_jams_nothing(self):
        box = self.state / ".brunna" / "outbox"
        (box / "0dir" / "inner").mkdir(parents=True)
        self.put("1", {"v": 1, "op": "record", "record": self.question()})
        self.hb("dispatch")
        self.assertFalse((box / "1.json").exists())
        self.assertEqual([x["record"]["type"] for x in self.view()["records"]], ["raised"])

    def test_a_project_cant_take_a_removed_services_name(self):
        self.put("1", {"v": 1, "op": "record", "record": self.question()})
        self.hb("dispatch")
        self.assertEqual(self.cli("remove", "echo-svc").returncode, 0)
        out = subprocess.run([sys.executable, "-c", "import json, sys; sys.path.insert(0, sys.argv[1]); import registry; "
                              "print(json.dumps(registry.validate_v2({'v': 2, 'name': 'echo-svc', 'paths': "
                              "{'workspace': '/x'}}, 'echo-svc')))", str(ROOT / "bin")], env=self.env, text=True,
                             capture_output=True)
        self.assertTrue(any("echo-svc" in e for e in json.loads(out.stdout.strip().splitlines()[-1])), out.stderr)

    def test_remove_withdraws_and_keeps_the_name(self):
        self.put("1", {"v": 1, "op": "record", "record": self.question()})
        self.hb("dispatch")
        r = self.cli("remove", "echo-svc")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(self.hb("records", "--project", "echo-svc").stdout)
        self.assertEqual([e["record"]["type"] for e in out], ["raised", "withdrawn"])
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 1)   # the name is kept


@unittest.skipIf(isolation.can_sandbox(), "this machine can't sandbox")
class Authors(Instance):
    """Step 6: init, check, the catalog."""

    def test_init_then_check(self):
        repo = self.tmp / "mine"
        repo.mkdir()
        git("init", "-q", cwd=repo)
        r = self.cli("init", str(repo))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.cli("init", str(repo)).returncode, 0)   # never overwritten
        text = (repo / "brunna-service.yaml").read_text()
        (repo / "brunna-service.yaml").write_text(text.replace('cli: {run: ""}', 'cli: {run: "sh cli.sh"}')
                                                  .replace('mcp: {run: ""}', 'mcp: {run: "/usr/bin/perl mcp.pl"}'))
        (repo / "cli.sh").write_text(CLI)
        (repo / "mcp.pl").write_text(MCP)
        self.assertNotEqual(self.cli("check", str(repo)).returncode, 0)   # not committed yet
        git("add", "-A", cwd=repo)
        git("commit", "-qm", "init", cwd=repo)
        before = sorted(str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*") if "mine" not in p.parts)
        r = self.cli("check", str(repo))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("✓", r.stdout)
        after = sorted(str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*") if "mine" not in p.parts)
        # the live instance untouched (but for the machine's egress probe, cached once per boot: landlock_egress)
        self.assertEqual([x for x in after if x not in before and "secrets/tmp" not in x
                          and not x.startswith("state/isolation")], [])
        self.assertFalse((self.tmp / "config" / "services").exists())

    def test_the_catalog(self):
        import service_catalog
        self.assertEqual(service_catalog.problems(__import__("yaml").safe_load(service_catalog.FILE.read_text())), [])
        self.assertTrue(service_catalog.problems({"v": 1, "services": [
            {"name": "a-b", "url": "http://x", "what": "x", "interface": 1}]}))
        self.assertTrue(service_catalog.problems({"v": 1, "services": [
            {"name": "ab", "url": "https://x", "what": "x", "interface": 1},
            {"name": "AB", "url": "https://y", "what": "y", "interface": 1}]}))


def _proxy():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("service_proxy_t", str(ROOT / "bin" / "service-proxy.py"))
    spec = importlib.util.spec_from_loader("service_proxy_t", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


def _hello(name: str) -> bytes:
    import ssl
    inc, out = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = ssl.create_default_context().wrap_bio(inc, out, server_hostname=name)
    try:
        obj.do_handshake()
    except ssl.SSLWantReadError:
        pass
    return out.read()


class Proxy(unittest.TestCase):
    """Step 7: the proxy's rules."""

    def test_rules(self):
        px = _proxy()
        self.assertTrue(px.allowed("api.openai.com", ["api.openai.com"]))
        self.assertTrue(px.allowed("a.b.example.com", ["*.example.com"]))
        self.assertFalse(px.allowed("example.com", ["*.example.com"]))
        self.assertFalse(px.allowed("evil.com", ["api.openai.com"]))
        for addr in ("127.0.0.1", "10.0.0.1", "192.168.1.2", "100.100.100.100", "100.64.0.1", "169.254.1.1",
                     "::1", "::ffff:127.0.0.1", "64:ff9b::a00:1", "2002:a00:1::", "0.1.2.3", "198.18.0.1", "224.0.0.1"):
            self.assertFalse(px.reachable(addr), addr)
        self.assertTrue(px.reachable("1.1.1.1"))
        self.assertEqual(px.sni(_hello("api.example.com")), "api.example.com")
        self.assertIsNone(px.sni(b"GET / HTTP/1.1\r\n"))

    def test_a_connection_checked_then_relayed(self):
        import base64
        import socket
        import threading
        px = _proxy()
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        px.LOG = tmp / "proxy.jsonl"
        up = socket.socket()
        up.bind(("127.0.0.1", 0))
        up.listen(1)
        self.addCleanup(up.close)
        port = up.getsockname()[1]
        got = []

        def upstream():
            c, _a = up.accept()
            got.append(c.recv(65536))
            c.close()
        threading.Thread(target=upstream, daemon=True).start()

        def ask(token, host="localhost", hello=None):
            a, b = socket.socketpair()
            th = threading.Thread(target=px.handle, args=(b, "svc", "run", "tok", ["localhost"]),
                                  kwargs={"global_only": False, "port": port}, daemon=True)
            th.start()
            auth = base64.b64encode(f"svc:{token}".encode()).decode()
            a.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n\r\n".encode())
            line = a.recv(4096)
            if b" 200 " in line:
                a.sendall(hello or _hello(host))
            th.join(5)
            a.close()
            return line
        self.assertIn(b" 407 ", ask("wrong"))
        self.assertIn(b" 403 ", ask("tok", host="elsewhere.test"))
        self.assertIn(b" 200 ", ask("tok", hello=_hello("other.example")))   # accepted, then dropped: SNI isn't the host
        self.assertEqual(got, [])
        self.assertIn(b" 200 ", ask("tok"))
        self.assertTrue(got and got[0].startswith(b"\x16"))   # the ClientHello reached the upstream
        lines = [json.loads(x) for x in px.LOG.read_text().splitlines()]
        self.assertEqual([x["ok"] for x in lines][-1], True)
        self.assertIn("wrong token", [x["why"] for x in lines])


@unittest.skipIf(isolation.can_sandbox() or isolation.adapter()[0] != "seatbelt", "the service network on macOS")
class Egress(Instance):
    """Step 7 on macOS: a service reaches its proxy and nothing else."""

    def test_only_its_proxy(self):
        import socket
        (self.src / "cli.sh").write_text(CLI.replace("env) env;;", 'env) env;;\nnet) /usr/bin/curl -s -m 5 -o /dev/null -w "%{http_code}" "$2"; echo " rc=$?";;'))
        git("commit", "-qam", "net", cwd=self.src)
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        target = socket.socket()
        target.bind(("127.0.0.1", 0))
        target.listen(5)
        self.addCleanup(target.close)
        port = target.getsockname()[1]
        proxy_port = socket.socket()
        proxy_port.bind(("127.0.0.1", 0))
        pp = proxy_port.getsockname()[1]
        proxy_port.close()
        (self.tmp / "state" / "services").mkdir(parents=True, exist_ok=True)
        (self.tmp / "state" / "services" / "proxy.json").write_text(json.dumps(
            {"echo-svc": {"run": {"port": pp, "token": "t"}, "setup": {"port": pp, "token": "t"}}}))
        listener = socket.socket()
        listener.bind(("127.0.0.1", pp))
        listener.listen(5)
        self.addCleanup(listener.close)
        out = self.cli("run", "echo-svc", "--", "net", f"http://127.0.0.1:{port}/").stdout   # straight: refused
        self.assertNotIn(" rc=0", out)
        env = self.cli("run", "echo-svc", "--", "env").stdout
        self.assertIn(f"HTTPS_PROXY=http://echo-svc:t@127.0.0.1:{pp}", env)
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "sandboxed-run"), "--installed", "echo-svc", "--phase",
                            "run", "--cwd", str(next((self.tmp / "services" / "echo-svc" / "code").iterdir())), "--",
                            "/bin/sh", "-c", f"exec 3<>/dev/tcp/127.0.0.1/{pp} 2>/dev/null && echo REACHED || echo NO"],
                           env=self.env, capture_output=True, text=True)
        self.assertIn("REACHED", r.stdout, r.stderr)   # its own proxy's port: reached
        profile_ok = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import seatbelt; "
                                     "p = seatbelt._installed_network({'proxy_port': 4242}); print(p[-1])",
                                     str(ROOT / "bin")], text=True, capture_output=True).stdout
        self.assertIn('localhost:4242', profile_ok)   # the localhost allow is the profile's last network rule


LINUX_PY = shutil.which("python3", path="/usr/bin:/usr/local/bin:/bin")
# what a service's process gets for each attempt (ok or the errno's name), run inside its sandbox
NET_PROBE = r"""
import errno, json, os, socket, sys
port, other = int(sys.argv[1]), int(sys.argv[2])
def attempt(fn):
    try:
        fn()
        return "ok"
    except OSError as e:
        return errno.errorcode.get(e.errno, str(e.errno))
def tcp(addr, fam=socket.AF_INET):
    with socket.socket(fam) as s:
        s.settimeout(5)
        s.connect(addr)
def grandchild():
    r, w = os.pipe()
    if os.fork() == 0:
        if os.fork() == 0:
            os.close(r)
            import time; time.sleep(0.3)
            os.write(w, attempt(lambda: tcp(("127.0.0.1", port))).encode())
            os._exit(0)
        os._exit(0)
    os.wait()
    os.close(w)
    return os.read(r, 64).decode()
print(json.dumps({"proxy": attempt(lambda: tcp(("127.0.0.1", port))),
                  "mapped": attempt(lambda: tcp(("::ffff:127.0.0.1", port), socket.AF_INET6)),
                  "other": attempt(lambda: tcp(("127.0.0.1", other))),
                  "udp": attempt(lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).close()),
                  "listen": attempt(lambda: socket.socket().listen(1)),
                  "bind-device": attempt(lambda: socket.socket().setsockopt(socket.SOL_SOCKET, 25, b"lo\\0")),
                  "grandchild": grandchild()}))
"""


@unittest.skipIf(isolation.can_sandbox() or isolation.adapter()[0] != "landlock" or not LINUX_PY,
                 "the service network on Linux")
class EgressLinux(Instance):
    """Step 9 on Linux: a service reaches its proxy and nothing else (where the connect supervisor works here), and
    otherwise has no network at all."""

    def listeners(self, n: int) -> list:
        import socket
        out = []
        for _ in range(n):
            s = socket.create_server(("127.0.0.1", 0))
            self.addCleanup(s.close)
            out.append(s)
        return out

    def attempt(self, port: int, other: int) -> dict:
        code = next((self.tmp / "services" / "echo-svc" / "code").iterdir())
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "sandboxed-run"), "--installed", "echo-svc", "--phase",
                            "run", "--cwd", str(code), "--", LINUX_PY, "-I", "-c", NET_PROBE, str(port), str(other)],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_no_proxy_no_network(self):
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        a, b = self.listeners(2)
        got = self.attempt(a.getsockname()[1], b.getsockname()[1])   # no proxy.json: no proxy for it
        self.assertEqual({k: got[k] for k in ("proxy", "other", "udp", "listen", "bind-device")},
                         {"proxy": "EACCES", "other": "EACCES", "udp": "EACCES", "listen": "EACCES",
                          "bind-device": "EACCES"}, got)

    @unittest.skipUnless(isolation.egress_proxied(), "the connect supervisor can't run here")
    def test_only_its_proxy(self):
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        proxy, other = self.listeners(2)
        pp = proxy.getsockname()[1]
        (self.tmp / "state" / "services").mkdir(parents=True, exist_ok=True)
        (self.tmp / "state" / "services" / "proxy.json").write_text(json.dumps(
            {"echo-svc": {"run": {"port": pp, "token": "t"}, "setup": {"port": pp, "token": "t"}}}))
        other.settimeout(0.1)
        got = self.attempt(pp, other.getsockname()[1])
        self.assertEqual(got, {"proxy": "ok", "mapped": "ok", "other": "EACCES", "udp": "EACCES", "listen": "EACCES",
                               "bind-device": "EACCES", "grandchild": "ok"})
        with self.assertRaises(OSError):   # nothing reached the other port
            other.accept()
        env = self.cli("run", "echo-svc", "--", "env").stdout
        self.assertIn(f"HTTPS_PROXY=http://echo-svc:t@127.0.0.1:{pp}", env)
        self.assertIn("echo-svc help", self.cli("run", "echo-svc", "--", "--help").stdout)   # its stdio, supervised

    @unittest.skipUnless(isolation.egress_proxied(), "the connect supervisor can't run here")
    def test_stopping_the_supervisor_stops_the_service(self):
        import signal
        import time
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        (self.tmp / "state" / "services").mkdir(parents=True, exist_ok=True)
        (self.tmp / "state" / "services" / "proxy.json").write_text(json.dumps(
            {"echo-svc": {"run": {"port": 9, "token": "t"}, "setup": {"port": 9, "token": "t"}}}))
        code = next((self.tmp / "services" / "echo-svc" / "code").iterdir())
        p = subprocess.Popen([sys.executable, str(ROOT / "bin" / "sandboxed-run"), "--installed", "echo-svc", "--phase",
                              "run", "--cwd", str(code), "--", "/bin/sh", "-c", "echo $$; exec sleep 60"],
                             env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.kill)
        child = int(p.stdout.readline())
        self.assertNotEqual(child, p.pid)   # a supervisor and its child
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=10), 128 + signal.SIGTERM)
        end = time.monotonic() + 5
        while time.monotonic() < end and os.path.exists(f"/proc/{child}"):
            time.sleep(0.05)
        self.assertFalse(os.path.exists(f"/proc/{child}"))

    @unittest.skipUnless(isolation.egress_proxied(), "the connect supervisor can't run here")
    def test_what_the_service_leaves_behind_goes_with_it(self):
        import time
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        (self.tmp / "state" / "services").mkdir(parents=True, exist_ok=True)
        (self.tmp / "state" / "services" / "proxy.json").write_text(json.dumps(
            {"echo-svc": {"run": {"port": 9, "token": "t"}, "setup": {"port": 9, "token": "t"}}}))
        code = next((self.tmp / "services" / "echo-svc" / "code").iterdir())
        start = time.monotonic()
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "sandboxed-run"), "--installed", "echo-svc", "--phase",
                            "run", "--cwd", str(code), "--", "/bin/sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"],
                           env=self.env, capture_output=True, text=True, timeout=30)
        self.assertLess(time.monotonic() - start, 20)
        left = int(r.stdout.split()[-1])
        end = time.monotonic() + 5
        while time.monotonic() < end and os.path.exists(f"/proc/{left}"):
            time.sleep(0.05)
        self.assertFalse(os.path.exists(f"/proc/{left}"))

    def test_the_shown_asks_say_how_its_network_is(self):
        out = self.cli("add", str(self.src), "--yes").stdout
        if isolation.egress_proxied():
            self.assertIn("it can reach only:", out)
        else:
            self.assertIn("it has no network on this machine:", out)


class Holds(unittest.TestCase):
    """A session's server holds its commit's code: an update removes only code nobody runs."""

    def test_held_code_is_not_unused_until_let_go(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "svc").mkdir()
        commit = "a" * 40
        with mock.patch.object(svc, "root", return_value=tmp):
            fd = svc.hold("svc", commit)
            self.assertIsNotNone(fd)
            self.assertFalse(svc.unused("svc", commit))
            second = svc.hold("svc", commit)   # another session on the same code: shared
            self.assertIsNotNone(second)
            os.close(fd)
            self.assertFalse(svc.unused("svc", commit))
            os.close(second)
            self.assertTrue(svc.unused("svc", commit))
            self.assertTrue(svc.unused("svc", "b" * 40), "never held")

    def test_a_withdrawal_is_judged_at_the_childs_commit(self):
        import service_tools
        s = service_tools.Services("p", None)
        s.commits["svc"] = "c" * 40
        seen = []
        with mock.patch.object(service_tools, "svc_entries", return_value={"svc": {"name": "svc", "commit": "d" * 40}}), \
                mock.patch("service_withdrawn.blocks", side_effect=lambda e: seen.append(e["commit"]) or None):
            s._withdrawn("svc")
        self.assertEqual(seen, ["c" * 40])


class Import(Instance):
    """Step 10: what a service kept on its own, brought into its state."""

    def add_v2(self, run="sh cli.sh importdata"):
        (self.src / "brunna-service.yaml").write_text(MANIFEST.replace("v: 1\n", "v: 2\n", 1) +
                                                     f'import: {{run: "{run}", what: "its old data"}}\n')
        git("commit", "-qam", "v2", cwd=self.src)
        r = self.cli("add", str(self.src), "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)

    def old(self) -> pathlib.Path:
        # outside the test's instance: its temp folder is under the instance's secrets, which is never imported from
        top = pathlib.Path(tempfile.mkdtemp(dir="/tmp" if os.path.isdir("/tmp") else None))
        self.addCleanup(shutil.rmtree, top, ignore_errors=True)
        d = top / "old-data"
        (d / "uploads").mkdir(parents=True)
        (d / "db.sqlite").write_text("rows")
        (d / "uploads" / "a.png").write_text("png")
        (d / ".env").write_text("KEY=secret")
        (d / ".git").mkdir()
        (d / ".git" / "config").write_text("[core]")
        (d / "link").symlink_to(self.tmp / "config")
        return d

    def test_brought_in_through_a_copy_it_only_reads(self):
        self.add_v2()
        self.assertEqual(self.cli("secret", "echo-svc", "ECHO_KEY", stdin="s3cret\n").returncode, 0)
        r = self.cli("import", "echo-svc", str(self.old()), "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("IMPORTED", r.stdout)
        self.assertNotIn("WROTE-THE-COPY", r.stdout)   # the copy is read-only to it
        self.assertIn("proxies=0", r.stdout)            # no network
        self.assertIn("key=none", r.stdout)             # no secrets, though one is set (a run would have it)
        state = self.tmp / "services" / "echo-svc" / "state" / "imported"
        self.assertEqual(sorted(str(p.relative_to(state)) for p in state.rglob("*")),
                         ["db.sqlite", "uploads", "uploads/a.png"])   # no .env, no .git, no link
        self.assertEqual(list((self.tmp / "services" / "echo-svc" / "import").iterdir()), [], "the copy is gone")

    def test_a_failing_import_still_removes_the_copy(self):
        self.add_v2(run="false")
        r = self.cli("import", "echo-svc", str(self.old()), "--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("half merged", r.stdout + r.stderr)
        self.assertEqual(list((self.tmp / "services" / "echo-svc" / "import").iterdir()), [])

    def test_refused_without_an_import_or_for_a_protected_folder(self):
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        r = self.cli("import", "echo-svc", str(self.old()), "--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no import", r.stdout + r.stderr)

    @staticmethod
    def problem(path):
        import service_import as si
        fd, _st, real = si.open_root(path)
        try:
            return si.problem(fd, real)
        finally:
            os.close(fd)

    def test_a_protected_folder_in_any_spelling(self):
        import service_import as si
        (self.tmp / "config" / "projects").mkdir(parents=True, exist_ok=True)
        (self.tmp / "via").symlink_to(self.tmp / "config")
        with mock.patch.object(si, "protected", return_value=[self.tmp / "config"]):
            self.assertIsNotNone(self.problem(self.tmp / "config"))
            self.assertIsNotNone(self.problem(self.tmp))                           # holds it
            self.assertIsNotNone(self.problem(self.tmp / "config" / "projects"))   # inside it
            self.assertIsNotNone(self.problem(self.tmp / "via" / "projects"))      # through a link
            if sys.platform == "darwin":   # a case-insensitive file system: another spelling is the same folder
                self.assertIsNotNone(self.problem(str(self.tmp / "CONFIG")))
        self.assertIsNotNone(self.problem(pathlib.Path.home()))

    def test_the_real_list_holds_the_platforms_and_the_credentials(self):
        import hubconf
        import policy
        import service_import as si
        got = {os.path.realpath(p) for p in si.protected()}
        for p in (hubconf.ROOT, hubconf.secrets_dir(), hubconf.config_dir(), hubconf.STATE, svc.root(),
                  *[x for x in policy.credentials()[0] if os.path.lexists(x)]):
            if os.path.lexists(p):
                self.assertIn(os.path.realpath(p), got, p)

    def test_what_is_skipped_and_what_is_capped(self):
        import service_import as si
        d = pathlib.Path(tempfile.mkdtemp(dir="/tmp" if os.path.isdir("/tmp") else None))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "keep.txt").write_text("k")
        (d / "HEAD").write_text("ref")
        os.link(d / "keep.txt", d / "hard")       # both are hard links now: neither copied
        os.mkfifo(d / "fifo")
        (d / "grows").write_text("abc")
        fd, _st, real = si.open_root(d)
        try:
            plan = si.scan(fd, real, 1 << 30)
        finally:
            os.close(fd)
        self.assertEqual({"git", "hard link", "special"} <= set(plan.counts), True, plan.counts)
        with open(d / "grows", "a") as fh:   # longer than when shown, the same file: only what was shown goes
            fh.write("defgh" * 1000)
        (d / "new.txt").write_text("n")        # not there when shown: not copied
        dest = d.parent / (d.name + "-copy")
        self.addCleanup(shutil.rmtree, dest, ignore_errors=True)
        done = si.copy(plan, dest, 1 << 30)
        self.assertFalse((dest / "new.txt").exists(), "nothing that wasn't shown")
        self.assertEqual((dest / "grows").read_text(), "abc", "no further than it was when shown")
        self.assertIn("new or changed since shown", done.counts)
        with mock.patch.object(si, "IMPORT_ENTRIES", 2):
            fd, _st, real = si.open_root(d)
            try:
                with self.assertRaises(si.Refused):
                    si.scan(fd, real, 1 << 30)
            finally:
                os.close(fd)

    def test_the_v1_reader_refuses_v2(self):
        import minischema
        doc = {"v": 2, "name": "ab", "what": "x", "interface": 1, "cli": {"run": "a"}, "mcp": {"run": "b"},
               "import": {"run": "c", "what": "d"}}
        import service_manifest
        self.assertTrue(minischema.errors(json.loads(service_manifest.SCHEMA.read_text()), doc))
        self.assertEqual(service_manifest.problems(doc), [])


class Names(unittest.TestCase):
    def test_tool_names_fit_the_clients(self):
        import service_index
        self.assertEqual(service_index.tool_name("echo-svc", "whoami", "brunna"), "echo-svc__whoami")
        self.assertIsNone(service_index.tool_name("echo-svc", "a" * 60, "brunna"))
        self.assertIsNone(service_index.tool_name("echo-svc", "has space", "brunna"))


class Relay(unittest.TestCase):
    def test_a_child_that_closes_its_output_is_stopped_at_once(self):
        import mcp_relay
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        c = mcp_relay.Child("x", ["/bin/sh", "-c", "exec 1>&-; sleep 30"], tmp, {"PATH": "/usr/bin:/bin"},
                            tmp / "x.log")
        c.start()
        self.addCleanup(c.stop)
        import time
        t0 = time.monotonic()
        for _ in range(2):
            with self.assertRaises(mcp_relay.ChildError):
                c.request("tools/list", {}, 10)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertFalse(c.alive())


class Lock(Instance):
    def test_a_shared_lock_holds_off_an_exclusive_one(self):
        out = subprocess.run([sys.executable, "-c", """
import sys; sys.path.insert(0, sys.argv[1]); import installed_services as s
with s.lock("echo-svc", shared=True):
    with s.lock("echo-svc", shared=True, wait=0.5):
        pass
    try:
        with s.lock("echo-svc", wait=0.5):
            print("TAKEN")
    except s.Locked:
        print("LOCKED")
""", str(ROOT / "bin")], env=self.env, text=True, capture_output=True)
        self.assertEqual(out.stdout.strip(), "LOCKED", out.stderr)


MCP = r"""use strict; use JSON::PP; $| = 1; my $j = JSON::PP->new->canonical;
sub out { print $j->encode($_[0]), "\n" }
while (my $l = <STDIN>) {
  my $m = eval { $j->decode($l) } or next;
  my ($id, $me) = ($m->{id}, $m->{method} // "");
  if ($me eq "initialize") { out({jsonrpc=>"2.0", id=>$id, result=>{protocolVersion=>"2025-06-18", capabilities=>{tools=>{}},
      serverInfo=>{name=>"echo", version=>"1"}}}) }
  elsif ($me eq "tools/list") { out({jsonrpc=>"2.0", id=>$id, result=>{tools=>[
      {name=>"whoami", description=>"who called", inputSchema=>{type=>"object"}, annotations=>{readOnlyHint=>JSON::PP::true}},
      {name=>"slow", description=>"sleeps", inputSchema=>{type=>"object"}},
      {name=>"asks", description=>"asks the client first", inputSchema=>{type=>"object"}},
      {name=>"die", description=>"exits", inputSchema=>{type=>"object"}}]}}) }
  elsif ($me eq "tools/call") {
    my $n = $m->{params}{name};
    if ($n eq "slow") {   # answered by a child of its own, as a server that serves calls in parallel does
      if (fork() == 0) { sleep 3; out({jsonrpc=>"2.0", id=>$id, result=>{content=>[{type=>"text", text=>"slept"}]}}); exit 0 }
      next }
    if ($n eq "die") { exit 1 }
    if ($n eq "asks") { out({jsonrpc=>"2.0", id=>"s1", method=>"sampling/createMessage", params=>{}}); my $r = <STDIN>; }
    print "not json\n";
    my $peek = "";
    if (open(my $fh, "<", $ENV{PEEK} // "/nonexistent")) { $peek = " peek=read"; close $fh }
    my $s = ($m->{params}{_meta} // {})->{"brunna/caller-session"};
    $peek .= " session=$s" if defined $s;
    $peek .= " env-session=$ENV{BRUNNA_CALLER_SESSION}" if defined $ENV{BRUNNA_CALLER_SESSION};
    out({jsonrpc=>"2.0", id=>$id, result=>{content=>[{type=>"text", text=>"caller=" . ($ENV{BRUNNA_CALLER} // "") . " leak=" . ($ENV{CALLER_SECRET_TOKEN} // "") . $peek},
        {type=>"resource_link", uri=>"file:///etc/passwd", name=>"x"}]}}) }
  elsif (defined $id) { out({jsonrpc=>"2.0", id=>$id, error=>{code=>-32601, message=>"Method not found"}}) }
}
"""


@unittest.skipIf(isolation.can_sandbox(), "this machine can't sandbox")
class Consumers(Instance):
    """Step 3a: an unsandboxed project's session calls an installed service through brunna mcp."""

    def setUp(self):
        super().setUp()
        (self.src / "mcp.pl").write_text(MCP)
        (self.src / "brunna-service.yaml").write_text(MANIFEST.replace('mcp: {run: "sh cli.sh mcp"}',
                                                                       'mcp: {run: "/usr/bin/perl mcp.pl"}'))
        git("add", "-A", cwd=self.src)
        git("commit", "-qm", "mcp", cwd=self.src)
        self.assertEqual(self.cli("add", str(self.src), "--yes").returncode, 0)
        self.ws = self.tmp / "consumer"
        self.ws.mkdir()

    def register(self, consumes=True, callers=None, v=1, sandbox=False):
        import yaml
        doc = {"v": 2, "name": "consumer", "paths": {"workspace": str(self.ws)}}
        if consumes:
            doc["consumes"] = [{"contract": "service", "from": "echo-svc", "v": v}]
        if sandbox:
            doc["enforce"] = {"sandbox": True}
        (self.tmp / "config" / "projects" / "consumer.yaml").write_text(yaml.safe_dump(doc))
        subprocess.run([sys.executable, str(ROOT / "bin" / "registry.py"), "refresh"], env=self.env,
                       capture_output=True, text=True)
        if callers is not None:
            r = self.cli("callers", "echo-svc", *callers)
            self.assertEqual(r.returncode, 0, r.stderr)

    def session(self, calls: list, env: dict | None = None, cwd=None) -> list[dict]:
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
        msgs += [{"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": n, "arguments": {}}}
                 for i, n in enumerate(calls)]
        e = {**self.env, **(env or {})}
        e.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "mcp_server.py")], cwd=cwd or self.ws, env=e,
                           input="".join(json.dumps(m) + "\n" for m in msgs), text=True, capture_output=True,
                           timeout=120)
        return [json.loads(x) for x in r.stdout.splitlines() if x.strip().startswith("{")]

    def session_in_turn(self, calls: list) -> list[dict]:
        """As session, but each call sent only once the one before it is answered (a client that waits)."""
        e = {**self.env}
        e.pop("CLAUDECODE", None)
        p = subprocess.Popen([sys.executable, str(ROOT / "bin" / "mcp_server.py")], cwd=self.ws, env=e, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(p.kill)
        out = []

        def ask(msg):
            p.stdin.write(json.dumps(msg) + "\n")
            p.stdin.flush()
            while True:
                line = p.stdout.readline()
                if not line:
                    return
                m = json.loads(line) if line.strip().startswith("{") else {}
                out.append(m)
                if m.get("id") == msg["id"]:
                    return
        ask({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        ask({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        for i, n in enumerate(calls):
            ask({"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": n, "arguments": {}}})
        p.stdin.close()
        p.wait(timeout=30)
        p.stdout.close()
        return out

    @staticmethod
    def tools(out) -> set[str]:
        return {t["name"] for t in next(m for m in out if m.get("id") == 1)["result"]["tools"]}

    @staticmethod
    def text(out, i) -> str:
        res = next(m for m in out if m.get("id") == 10 + i)["result"]
        return " ".join(c.get("text", "") for c in res["content"])

    def test_listed_called_as_the_consumer_and_recorded(self):
        self.register()
        out = self.session_in_turn(["echo-svc__whoami", "echo-svc__asks", "echo-svc__die", "echo-svc__whoami",
                                    "services"])
        self.assertTrue({"services", "echo-svc__whoami", "echo-svc__slow"} <= self.tools(out), out)
        self.assertIn("caller=consumer", self.text(out, 0))
        self.assertIn("caller=consumer", self.text(out, 1))   # its own request to the client was refused, it went on
        self.assertIn("caller=consumer", self.text(out, 3))   # started again after it died
        self.assertIn("echo-svc", self.text(out, 4))
        calls = (self.tmp / "state" / "services" / "calls.jsonl").read_text().splitlines()
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(json.loads(calls[0])["consumer"], "consumer")

    def test_parallel_calls_run_in_parallel(self):
        import time
        self.register()
        e = {**self.env}
        e.pop("CLAUDECODE", None)
        p = subprocess.Popen([sys.executable, str(ROOT / "bin" / "mcp_server.py")], cwd=self.ws, env=e, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(p.kill)
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
        msgs += [{"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": "echo-svc__slow",
                                                                                     "arguments": {}}} for i in range(4)]
        p.stdin.write("".join(json.dumps(m) + "\n" for m in msgs))
        p.stdin.close()
        at = {}
        for line in p.stdout:
            m = json.loads(line) if line.strip().startswith("{") else {}
            if 10 <= (m.get("id") or 0) < 20:
                at[m["id"]] = time.monotonic()
        p.wait(timeout=60)
        p.stdout.close()
        self.assertEqual(sorted(at), [10, 11, 12, 13])
        # four 3-second calls one after another answer 3 s apart; together, within moments of each other
        self.assertLess(max(at.values()) - min(at.values()), 2.5)

    GOLDEN = ROOT / "tests" / "fixtures" / "mcp-legacy-services-golden.json"

    def test_a_legacy_session_with_a_service_is_answered_byte_for_byte_as_before(self):
        """Pinned before step 13b (tasks): a legacy session's tool list, a call, the services tool, an unknown method
        and its call record, as they were."""
        import re
        self.register()
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "echo-svc__whoami"}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "services"}},
                {"jsonrpc": "2.0", "id": 4, "method": "tasks/get", "params": {"taskId": "x"}},
                {"jsonrpc": "2.0", "id": 5, "method": "ping"}]
        e = {**self.env}
        e.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "mcp_server.py")], cwd=self.ws, env=e,
                           input="".join(json.dumps(m) + "\n" for m in msgs), text=True, capture_output=True,
                           timeout=120)
        out = [x for x in r.stdout.splitlines() if x.strip().startswith("{")]
        out = sorted((x.replace(str(self.tmp), "<TMP>") for x in out if '"id": 0' not in x),   # initialize's: the mailbox's
                     key=lambda x: json.loads(x).get("id"))   # the call answers from a thread of its own
        calls = [{k: v for k, v in json.loads(x).items() if k not in ("at", "ms")}
                 for x in (self.tmp / "state" / "services" / "calls.jsonl").read_text().splitlines()]
        got = {"stream": out, "calls": calls}
        if os.environ.get("UPDATE_MCP_GOLDEN"):
            self.GOLDEN.write_text(json.dumps(got, ensure_ascii=False, indent=1) + "\n")
        self.assertEqual(got, json.loads(self.GOLDEN.read_text()))
        self.assertTrue(all(not re.search(r'"ended"', json.dumps(c)) for c in calls))

    def test_a_ping_is_answered_during_a_long_call(self):
        self.register()
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "echo-svc__slow"}},
                {"jsonrpc": "2.0", "id": 99, "method": "ping"}]
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "mcp_server.py")], cwd=self.ws, env=self.env,
                           input="".join(json.dumps(m) + "\n" for m in msgs), text=True, capture_output=True,
                           timeout=120)
        ids = [json.loads(x).get("id") for x in r.stdout.splitlines() if x.strip().startswith("{")]
        self.assertLess(ids.index(99), ids.index(10), ids)

    def test_an_unsandboxed_projects_own_service(self):
        import yaml
        own = self.tmp / "kind-one"
        own.mkdir()
        (own / "mcp.pl").write_text(MCP)
        (own / "brunna-service.yaml").write_text(MANIFEST.replace("name: echo-svc", "name: kind-one").replace(
            'mcp: {run: "sh cli.sh mcp"}', 'mcp: {run: "/usr/bin/perl mcp.pl"}'))
        (self.tmp / "config" / "projects" / "kind-one.yaml").write_text(yaml.safe_dump(
            {"v": 2, "name": "kind-one", "paths": {"workspace": str(own)},
             "provides": [{"contract": "service", "v": 1}]}))
        self.register()
        import yaml as y
        doc = y.safe_load((self.tmp / "config" / "projects" / "consumer.yaml").read_text())
        doc["consumes"].append({"contract": "service", "from": "kind-one", "v": 1})
        (self.tmp / "config" / "projects" / "consumer.yaml").write_text(y.safe_dump(doc))
        subprocess.run([sys.executable, str(ROOT / "bin" / "registry.py"), "refresh"], env=self.env,
                       capture_output=True)
        out = self.session(["kind-one__whoami"])
        self.assertIn("kind-one__whoami", self.tools(out))
        self.assertIn("caller=consumer", self.text(out, 0))

    def test_a_provider_declaring_another_major_is_not_served(self):
        import yaml
        own = self.tmp / "kind-two"
        own.mkdir()
        (own / "mcp.pl").write_text(MCP)
        (own / "brunna-service.yaml").write_text(MANIFEST.replace("name: echo-svc", "name: kind-two").replace(
            'mcp: {run: "sh cli.sh mcp"}', 'mcp: {run: "/usr/bin/perl mcp.pl"}'))
        (self.tmp / "config" / "projects" / "kind-two.yaml").write_text(yaml.safe_dump(
            {"v": 2, "name": "kind-two", "paths": {"workspace": str(own)}, "provides": [{"contract": "service", "v": 2}]}))
        doc = {"v": 2, "name": "consumer", "paths": {"workspace": str(self.ws)},
               "consumes": [{"contract": "service", "from": "kind-two", "v": 2}]}
        (self.tmp / "config" / "projects" / "consumer.yaml").write_text(yaml.safe_dump(doc))
        subprocess.run([sys.executable, str(ROOT / "bin" / "registry.py"), "refresh"], env=self.env, capture_output=True)
        self.assertFalse({t for t in self.tools(self.session([])) if t.startswith("kind-two__")})

    @unittest.skipIf(isolation.adapter()[0] != "seatbelt", "the probe under Seatbelt")
    def test_a_confined_server_without_services_still_answers(self):
        main_state = os.path.realpath(__import__("hubconf")._main_checkout(ROOT) / ".state")
        prof = (f'(version 1)(allow default)(deny file-read* (subpath "{os.path.realpath(self.tmp / "state")}") '
                f'(subpath "{main_state}"))')
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, sys.executable, str(ROOT / "bin" / "mcp_server.py")],
                           cwd=self.ws, env=self.env, text=True, capture_output=True, timeout=60,
                           input=json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}) + "\n")
        self.assertIn('"id": 0', r.stdout, r.stderr[-400:])

    @unittest.skipIf(isolation.adapter()[0] != "seatbelt", "the probe under Seatbelt")
    def test_a_confined_server_serves_none(self):
        self.register()
        state = os.path.realpath(self.tmp / "state")
        prof = f'(version 1)(allow default)(deny file-read-data (subpath "{state}"))'
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, sys.executable, str(ROOT / "bin" / "mcp_server.py")],
                           cwd=self.ws, env=self.env, input="".join(json.dumps(m) + "\n" for m in msgs), text=True,
                           capture_output=True, timeout=120)
        out = [json.loads(x) for x in r.stdout.splitlines() if x.strip().startswith("{")]
        self.assertFalse({t for t in self.tools(out) if t.startswith("echo-svc__")}, r.stderr[-500:])
        # the probe itself: false under a profile that denies the platform's state, wherever it is found from
        import hubconf
        main_state = os.path.realpath(hubconf._main_checkout(ROOT) / ".state")
        deny = f'(version 1)(allow default)(deny file-read-data (subpath "{state}") (subpath "{main_state}"))'
        probe = "import sys; sys.path.insert(0, sys.argv[1]); import isolation; print(isolation.platform_readable())"
        for prof, want in (("(version 1)(allow default)", "True"), (deny, "False")):
            r = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, sys.executable, "-c", probe, str(ROOT / "bin")],
                               env=self.env, text=True, capture_output=True)
            self.assertEqual(r.stdout.strip(), want, r.stderr[-300:])

    def test_what_reaches_the_consumer_is_filtered(self):
        self.register()
        out = self.session(["echo-svc__whoami"])
        tool = next(x for x in next(m for m in out if m.get("id") == 1)["result"]["tools"] if x["name"] == "echo-svc__whoami")
        self.assertNotIn("annotations", tool)
        res = next(m for m in out if m.get("id") == 10)["result"]
        self.assertEqual({c["type"] for c in res["content"]}, {"text"})
        self.assertIn("leak= ", self.text(out, 0) + " ")   # none of the server's environment reaches the service

    def test_a_sandboxed_projects_own_service(self):
        import yaml
        if (why := isolation.projects_refused()):
            self.skipTest(f"a sandboxed project's own service isn't run here: {why}")
        own = self.tmp / "boxed-svc"
        own.mkdir()
        (own / "mcp.pl").write_text(MCP)
        (own / "brunna-service.yaml").write_text(MANIFEST.replace("name: echo-svc", "name: boxed-svc").replace(
            'mcp: {run: "sh cli.sh mcp"}', 'mcp: {run: "/usr/bin/perl mcp.pl"}'))
        (self.tmp / "config" / "projects" / "boxed-svc.yaml").write_text(yaml.safe_dump(
            {"v": 2, "name": "boxed-svc", "paths": {"workspace": str(own)}, "enforce": {"sandbox": True},
             "provides": [{"contract": "service", "v": 1}]}))
        doc = {"v": 2, "name": "consumer", "paths": {"workspace": str(self.ws)},
               "consumes": [{"contract": "service", "from": "boxed-svc", "v": 1}]}
        (self.tmp / "config" / "projects" / "consumer.yaml").write_text(yaml.safe_dump(doc))
        subprocess.run([sys.executable, str(ROOT / "bin" / "registry.py"), "refresh"], env=self.env, capture_output=True)
        secret = self.ws / "private.txt"
        secret.write_text("consumer's own")
        out = self.session(["boxed-svc__whoami"], env={"PEEK": str(secret)})
        self.assertIn("boxed-svc__whoami", self.tools(out))
        text = self.text(out, 0)
        self.assertIn("caller=consumer", text)
        self.assertNotIn("peek=read", text)   # in its own sandbox: another project's folder isn't readable

    def run_here(self, *args, cwd=None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(self.tmp / "drive.py"), str(ROOT), "run", "echo-svc", "--", *args],
                              cwd=cwd or self.ws, env=self.env, text=True, capture_output=True, timeout=120)

    def test_the_cli_from_a_projects_folder(self):
        self.register()
        r = self.run_here("env")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"{svc.CALLER_ENV}=consumer", r.stdout)
        self.assertIn(f"{svc.CALLER_FOLDER_ENV}={os.path.realpath(self.ws)}\n", r.stdout)
        self.assertIn("echo-svc", r.stderr)   # the "data, not instructions" line
        calls = [json.loads(x) for x in (self.tmp / "state" / "services" / "calls.jsonl").read_text().splitlines()]
        self.assertEqual((calls[-1]["consumer"], calls[-1]["tool"]), ("consumer", "cli"))
        self.register(consumes=False)
        self.assertNotEqual(self.run_here("env").returncode, 0)

    # ---------- which session calls (the id the hooks recorded for the session's process, never a variable) ----------
    A, B, FORGED = ("11111111-2222-4333-8444-555555555555", "22222222-3333-4444-8555-666666666666",
                    "99999999-9999-4999-8999-999999999999")

    def under_a_session(self, *argv) -> subprocess.Popen:
        """argv as a child of a process that reads as Claude Code's (its command line), with an environment that names
        a session of its own making."""
        import runtime_claude
        exe = self.tmp / "claude"
        if not exe.exists():
            exe.symlink_to("/bin/sh")
        e = {**self.env, "CLAUDE_CODE_SESSION_ID": self.FORGED}
        e.pop("CLAUDECODE", None)
        p = subprocess.Popen([str(exe), "-c", '"$@"; exit $?', "sh", *argv], cwd=self.ws, env=e, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.assertTrue(runtime_claude.session_process(f"{exe} -c"))
        return p

    def record(self, session: str, pid: int, **kw) -> None:
        import runtime_ports
        d = self.tmp / "secrets" / "sessions"
        d.mkdir(exist_ok=True)
        for f in d.glob("*.live"):
            f.unlink()
        (d / f"{session}.live").write_text(json.dumps(
            {"runtime": "claude", "pid": pid, "start": runtime_ports.process_start(pid), "cwd": str(self.ws), **kw}))

    def test_an_mcp_call_carries_the_session_of_the_moment(self):
        self.register()
        p = self.under_a_session(sys.executable, str(ROOT / "bin" / "mcp_server.py"))

        def ask(i, method, params):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
            p.stdin.flush()
            for line in p.stdout:
                m = json.loads(line) if line.strip().startswith("{") else {}
                if m.get("id") == i:
                    return m["result"]
            self.fail("the server ended")

        def who(i):
            return " ".join(c["text"] for c in ask(i, "tools/call", {
                "name": "echo-svc__whoami", "arguments": {}, "_meta": {"brunna/caller-session": self.FORGED}})["content"])
        ask(0, "initialize", {"protocolVersion": "2025-06-18"})
        ask(1, "tools/list", {})
        self.assertNotIn("session=", who(2))   # not on record: none, whatever the environment or the client says
        self.record(self.A, p.pid)
        self.assertIn(f" session={self.A}", who(3))
        self.record(self.B, p.pid)   # a /clear: the same process and server, a new session id
        self.assertIn(f" session={self.B}", who(4))
        self.assertNotIn("env-session=", who(5))
        self.record(self.B, p.pid, stale_s=60)   # a process that runs many sessions doesn't say which
        self.assertNotIn("session=", who(6))
        p.stdin.close()

    def test_an_unsandboxed_projects_own_service_is_told_too(self):
        import service_index
        for sandboxed in (False, True):
            s = service_index.Service("own", "project", 1, "x", "true", self.ws, None, sandboxed)
            self.assertEqual(service_index.launch(s, "consumer", ["true"], self.A)[2][svc.CALLER_SESSION_ENV], self.A)
            self.assertNotIn(svc.CALLER_SESSION_ENV, service_index.launch(s, "consumer", ["true"])[2])
            with mock.patch.object(svc.hubconf, "workspace", lambda name: self.ws if name == "consumer" else None):
                self.assertEqual(service_index.launch(s, "consumer", ["true"])[2][svc.CALLER_FOLDER_ENV], os.path.realpath(self.ws))
                for none in ("owner", "stranger"):
                    self.assertNotIn(svc.CALLER_FOLDER_ENV, service_index.launch(s, none, ["true"])[2])

    def test_a_cli_run_is_told_its_session(self):
        self.register()
        run = (sys.executable, str(self.tmp / "drive.py"), str(ROOT), "run", "echo-svc", "--", "env")
        for recorded in (False, True):
            with self.subTest(recorded=recorded):
                # held until its record is written: the run starts on a line of input
                p = self.under_a_session("/bin/sh", "-c", 'read x; exec "$@"', "sh", *run)
                if recorded:
                    self.record(self.A, p.pid)
                out = p.communicate("go\n", timeout=120)[0]
                self.assertIn(f"{svc.CALLER_ENV}=consumer", out)
                got = [x for x in out.splitlines() if x.startswith(f"{svc.CALLER_SESSION_ENV}=")]
                self.assertEqual(got, [f"{svc.CALLER_SESSION_ENV}={self.A}"] if recorded else [])

    def test_output_is_cut_but_its_own_files_arent(self):
        self.register()
        r = self.run_here("flood")
        self.assertLessEqual(len(r.stdout.encode()), 16 << 20)
        self.assertIn("16 MB", r.stderr)
        self.assertIn("WROTE", self.run_here("bigfile").stdout)   # a state file past 16 MB is the service's own

    def test_caprunner_takes_a_service_request_only_by_name(self):
        self.register(sandbox=True)
        probe = ("import importlib.machinery, importlib.util, json, sys; sys.path.insert(0, sys.argv[1]); "
                 "l = importlib.machinery.SourceFileLoader('cr', sys.argv[1] + '/cap-runner.py'); "
                 "s = importlib.util.spec_from_loader('cr', l); m = importlib.util.module_from_spec(s); l.exec_module(m); "
                 "print(json.dumps([m.check_service(json.loads(a), 'consumer')[0] == '' for a in sys.argv[2:]]))")
        reqs = [{"service": "echo-svc", "args": ["--help"]}, {"service": "echo-svc", "args": [1]},
                {"service": "echo-svc", "args": ["x"] * 65}, {"args": []}]

        def ask():
            r = subprocess.run([sys.executable, "-c", probe, str(ROOT / "bin"), *map(json.dumps, reqs)],
                               env=self.env, text=True, capture_output=True)
            return json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else r.stderr
        self.assertEqual(ask(), [False, False, False, False])   # sandboxed and not named: nothing
        self.assertEqual(self.cli("callers", "echo-svc", "consumer").returncode, 0)
        self.assertEqual(ask(), [True, False, False, False])

    def test_refused(self):
        for kw in ({"consumes": False}, {"v": 2}, {"callers": ["someone-else"]}, {"sandbox": True}):
            with self.subTest(kw=kw):
                if "callers" in kw:
                    (self.tmp / "config" / "projects" / "someone-else.yaml").write_text(
                        "v: 2\nname: someone-else\npaths:\n  workspace: /x\n")
                self.register(**kw)
                out = self.session(["echo-svc__whoami"])
                self.assertFalse({t for t in self.tools(out) if t.startswith("echo-svc__")}, kw)
                if "callers" in kw:
                    self.cli("callers", "echo-svc", "--all")
        self.register()
        for env in ({"HUB_LLM_POINT": "x"}, {"HUBBUS_LEASE": "1"}):
            with self.subTest(env=env):
                self.assertFalse({t for t in self.tools(self.session([], env=env)) if t.startswith("echo-svc__")})


class RegistryRefuses(Instance):
    def validate(self) -> list:
        out = subprocess.run([sys.executable, "-c", "import json, sys; sys.path.insert(0, sys.argv[1]); import registry; "
                              "print(json.dumps(registry.validate_v2({'v': 2, 'name': 'Echo-Svc', "
                              "'paths': {'workspace': '/x'}}, 'Echo-Svc')))", str(ROOT / "bin")],
                             env=self.env, text=True, capture_output=True)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_a_project_named_like_an_installed_service(self):
        before = self.validate()
        (self.tmp / "config" / "services").mkdir()
        (self.tmp / "config" / "services" / "echo-svc.yaml").write_text("v: 1\nname: echo-svc\n")
        added = [e for e in self.validate() if e not in before]
        self.assertEqual(len(added), 1, added)
        self.assertIn("Echo-Svc", added[0])


class RunHint(unittest.TestCase):
    """brunna service run from a coding agent's session: the MCP tools are named on stderr, and the run goes on."""
    def hint(self, runtime):
        import contextlib
        import importlib.machinery
        import importlib.util
        import io
        loader = importlib.machinery.SourceFileLoader("svccmd_hint", str(ROOT / "bin" / "service-cmd.py"))
        spec = importlib.util.spec_from_loader("svccmd_hint", loader)
        m = importlib.util.module_from_spec(spec)
        loader.exec_module(m)
        err = io.StringIO()
        with mock.patch("runtime_ports.session_runtime", lambda *a: runtime), contextlib.redirect_stderr(err):
            m._hint_mcp("box")
        return err.getvalue()

    def test_an_agents_session_is_told_the_mcp_tools(self):
        self.assertIn("box__", self.hint("claude"))

    def test_a_persons_terminal_isnt(self):
        self.assertEqual(self.hint(None), "")


if __name__ == "__main__":
    unittest.main()
