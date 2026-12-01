"""Step 8 (docs/design/service-ecosystem.md): the catalog once others list services. Listings without interface and
with the GitHub id; withdrawals (a contract of their own, read tolerantly) matched by repository and commit, fetched
from the newest release of the platform's remote; one check where a service's code runs; a new release taken after
three days; follow by notice; keep; check --catalog; the line in init."""
import datetime
import importlib.machinery
import importlib.util
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
import isolation  # noqa: E402
import service_catalog  # noqa: E402
import service_withdrawn as sw  # noqa: E402
from test_installed_services import Instance, git  # noqa: E402


def subprocess_out(argv, cwd) -> str:
    import subprocess
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def load_script(name: str, path: pathlib.Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


class Identity(unittest.TestCase):
    def test_one_repository_whatever_its_address(self):
        same = ["https://github.com/A/B.git", "https://github.com/a/b", "git@github.com:a/b", "git@github.com:A/B.git",
                "ssh://git@github.com:22/a/b/", "https://user@www.github.com/a/b.git/", "https://github.com:443/a/b"]
        same += ["https://github.com/a/B.GIT", "ssh://git@ssh.github.com:443/a/b", "https://github.com./a/b",
                 "https://github.com/a/%62"]
        self.assertEqual({sw.identity(u) for u in same}, {"github.com/a/b"})
        # off GitHub the path keeps its case; another repository is another identity
        self.assertNotEqual(sw.identity("https://example.com/A/B"), sw.identity("https://example.com/a/b"))
        self.assertNotEqual(sw.identity("https://github.com/a/b"), sw.identity("https://github.com/a/bb"))


class Reading(unittest.TestCase):
    def test_tolerant(self):
        text = """v: 1
future_key: x
withdrawn:
- {name: a, url: "https://github.com/x/a", reason: unmaintained, why: w, since: "2026-12-01", new_field: 1}
- {name: b, url: "https://github.com/x/b", reason: some-new-reason, why: w, since: "2026-12-01"}
- {why: "no name or url"}
- {name: c, url: "https://github.com/x/c", reason: unsafe, why: w, since: "x", commits: ["nothex", "%s"]}
""" % ("a" * 40)
        ws, skipped = sw.parse(text)
        self.assertEqual([(w["name"], w["reason"]) for w in ws], [("a", "unmaintained"), ("b", "unsafe"), ("c", "unsafe")])
        self.assertEqual(len(skipped), 1)
        self.assertEqual(ws[2]["commits"], ["a" * 40])

    def test_refused_whole(self):
        for text in ("v: 2\nwithdrawn: []\n", "not: [yaml", "a: &x [1]\nv: 1\nwithdrawn: *x\n", "v: 1\n#" + "x" * sw.MAX):
            with self.assertRaises(ValueError, msg=text[:30]):
                sw.parse(text)

    def test_the_shipped_files_and_the_example(self):
        import yaml
        self.assertEqual(sw.problems(yaml.safe_load(sw.FILE.read_text())), [])
        doc = yaml.safe_load(service_catalog.FILE.read_text())
        self.assertEqual(service_catalog.problems(doc), [])
        self.assertTrue(service_catalog.valid())
        ex = (ROOT / "contracts" / "fixtures" / "service-withdrawn.v1.example.yaml").read_text()
        self.assertEqual(sw.problems(yaml.safe_load(ex)), [])
        import minischema
        schema = json.loads((ROOT / "contracts" / "service-withdrawn.v1.schema.json").read_text())
        self.assertEqual(minischema.errors(schema, yaml.safe_load(ex)), [])
        self.assertEqual(len(sw.parse(ex)[0]), 2)

    def test_listings(self):
        good = {"name": "ab", "url": "https://github.com/x/ab.git", "what": "x", "github_id": 5}
        self.assertEqual(service_catalog.problems({"v": 1, "services": [good]}), [])
        self.assertTrue(service_catalog.problems({"v": 1, "services": [{**good, "interface": 1}]}))   # no interface
        self.assertTrue(service_catalog.problems({"v": 1, "services": [{**good, "github_id": None}]}))   # GitHub: needed
        self.assertEqual(service_catalog.problems({"v": 1, "services": [
            {**good, "url": "https://example.com/x/ab", "github_id": None}]}), [])
        self.assertTrue(service_catalog.problems({"v": 1, "services": [{**good, "github_id": True}]}))
        ws = sw.parse('v: 1\nwithdrawn: [{name: zz, url: "https://github.com/X/AB", reason: unsafe, why: w, since: s}]')[0]
        self.assertTrue(service_catalog.withdrawn_clashes({"services": [good]}, ws))   # its repository, another name
        self.assertTrue(service_catalog.withdrawn_clashes({"services": [{**good, "name": "zz",
                                                                          "url": "https://github.com/x/q"}]}, ws))
        self.assertEqual(service_catalog.withdrawn_clashes({"services": [{**good, "name": "q",
                                                                           "url": "https://github.com/x/q"}]}, ws), [])

    def test_shipped_listings_are_not_withdrawn(self):
        import yaml
        self.assertEqual(service_catalog.withdrawn_clashes(yaml.safe_load(service_catalog.FILE.read_text()),
                                                           sw.local()), [])


@unittest.skipIf(isolation.can_sandbox(), "this machine can't sandbox")
class Withdrawals(Instance):
    def add(self, *extra):
        git("tag", "v1.0.0", cwd=self.src)
        r = self.cli("add", str(self.src), "--ref", "v1.0.0", "--yes", *extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.entry()

    def entry(self) -> dict:
        import yaml
        return yaml.safe_load((self.tmp / "config" / "services" / "echo-svc.yaml").read_text())

    def withdraw(self, reason: str, url: str | None = None, commits=()):
        f = self.tmp / "state" / "services" / "withdrawn.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        url = str(self.src) if url is None else url
        f.write_text(json.dumps({"v": 1, "tag": "v9", "at": datetime.datetime.now().isoformat(), "withdrawn": [
            {"name": "echo-svc", "url": url, "identity": sw.identity(url), "reason": reason, "why": "a test",
             "since": "2026-12-01", "commits": list(commits)}]}))

    def tag(self, name: str):
        git("commit", "-qm", name, "--allow-empty", cwd=self.src)
        git("tag", name, cwd=self.src)

    def age(self, days: int = 4):
        f = self.tmp / "state" / "services" / "sightings.json"
        d = json.loads(f.read_text())
        for tags in d.values():
            for s in tags.values():
                s["first"] = (datetime.datetime.fromisoformat(s["first"]) - datetime.timedelta(days=days)).isoformat()
        f.write_text(json.dumps(d))

    def runs(self) -> bool:
        return "echo-svc help" in self.cli("run", "echo-svc", "--", "--help").stdout

    def test_unsafe_doesnt_run_keep_runs_that_commit_only(self):
        first = self.add()
        self.assertTrue(self.runs())
        self.withdraw("unsafe")
        self.assertFalse(self.runs())
        r = self.cli("list")
        self.assertIn("withdrawn (unsafe)", r.stdout)
        self.tag("v1.1.0")
        self.cli("update", "--all")
        self.age()
        r = self.cli("update", "--all")
        self.assertEqual(self.entry()["commit"], first["commit"])   # not updated
        self.assertNotEqual(self.cli("update", "echo-svc", "--ref", "v1.1.0", "--yes").returncode, 0)
        self.assertNotEqual(self.cli("keep", "echo-svc", stdin="n\n").returncode, 0)
        self.assertEqual(self.cli("keep", "echo-svc", stdin="y\n").returncode, 0)
        self.assertEqual(self.entry()["keep"], first["commit"])
        self.assertTrue(self.runs())
        self.cli("update", "--all")
        self.assertEqual(self.entry()["commit"], first["commit"])   # kept: never updated automatically

    def test_unmaintained_runs_and_isnt_updated(self):
        first = self.add()
        self.withdraw("unmaintained")
        self.assertTrue(self.runs())
        self.tag("v1.1.0")
        self.cli("update", "--all")
        self.age()
        self.cli("update", "--all")
        self.assertEqual(self.entry()["commit"], first["commit"])
        self.assertNotEqual(self.cli("keep", "echo-svc", stdin="y\n").returncode, 0)   # nothing to keep

    def test_by_repository_or_commit_never_by_name(self):
        first = self.add()
        self.withdraw("unsafe", url="https://github.com/someone/echo-svc")   # the same name, another repository
        self.assertTrue(self.runs())
        self.withdraw("unsafe", url="https://github.com/someone/echo-svc", commits=[first["commit"]])
        self.assertFalse(self.runs())   # its commit, whatever address it came from

    def test_add_refuses_an_unsafe_repository(self):
        git("tag", "v1.0.0", cwd=self.src)
        self.withdraw("unsafe")
        r = self.cli("add", str(self.src), "--ref", "v1.0.0", "--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unsafe", r.stderr)
        self.assertFalse((self.tmp / "config" / "services" / "echo-svc.yaml").exists())

    def test_unreadable_withdrawals_update_nothing_and_run(self):
        first = self.add()
        (self.tmp / "state" / "services" / "withdrawn.json").write_text("{not json")
        self.tag("v1.1.0")
        r = self.cli("update", "--all")
        self.assertIn("nothing updated", r.stderr)
        self.assertEqual(self.entry()["commit"], first["commit"])
        self.assertTrue(self.runs())

    def test_three_days_per_tag_and_commit(self):
        first = self.add()
        self.tag("v1.1.0")
        self.cli("update", "--all")   # seen today: not taken
        self.assertEqual(self.entry()["commit"], first["commit"])
        self.age(2)
        git("commit", "-qm", "moved", "--allow-empty", cwd=self.src)
        git("tag", "-f", "v1.1.0", "HEAD", cwd=self.src)   # moved before it was taken: starts again
        self.cli("update", "--all")
        self.age(2)
        self.cli("update", "--all")
        self.assertEqual(self.entry()["commit"], first["commit"])   # two days at its new commit
        self.age(2)
        self.cli("update", "--all")
        self.assertEqual(self.entry()["ref"], "v1.1.0")
        # with a young newest, the newest old enough
        self.tag("v1.2.0")
        self.cli("update", "--all")
        self.age()
        self.tag("v1.3.0")
        self.cli("update", "--all")
        self.assertEqual(self.entry()["ref"], "v1.2.0")
        # by hand: at once
        self.assertEqual(self.cli("update", "echo-svc", "--ref", "v1.3.0", "--yes").returncode, 0)
        self.assertEqual(self.entry()["ref"], "v1.3.0")

    def test_only_some_commits_withdrawn_it_moves_to_a_clean_release(self):
        first = self.add()
        self.tag("v1.1.0")
        bad = subprocess_out(["git", "rev-parse", "HEAD"], self.src)
        self.withdraw("unsafe", url="https://github.com/elsewhere/x", commits=[first["commit"], bad])
        self.assertFalse(self.runs())
        r = self.cli("update", "echo-svc", "--ref", "v1.1.0", "--yes")   # a withdrawn commit: refused before its fetch
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unsafe", r.stderr)
        self.tag("v1.2.0")
        self.assertEqual(self.cli("update", "echo-svc", "--ref", "v1.2.0", "--yes").returncode, 0)
        self.assertTrue(self.runs())

    def test_a_pinned_services_keep_ends_too(self):
        first = self.add()
        self.withdraw("unsafe")
        self.assertEqual(self.cli("keep", "echo-svc", stdin="y\n").returncode, 0)
        self.assertEqual(self.cli("follow", "echo-svc", "none").returncode, 0)
        (self.tmp / "state" / "services" / "withdrawn.json").write_text(json.dumps({"v": 1, "withdrawn": []}))
        self.cli("update", "--all")
        self.assertNotIn("keep", self.entry())
        self.withdraw("unsafe")   # withdrawn again: it doesn't run until asked again
        self.assertFalse(self.runs())
        self.assertEqual(self.entry()["commit"], first["commit"])

    def test_a_keep_ends_when_the_withdrawal_is_lifted(self):
        first = self.add()
        self.withdraw("unsafe")
        self.assertEqual(self.cli("keep", "echo-svc", stdin="y\n").returncode, 0)
        self.assertEqual(self.entry()["keep"], first["commit"])
        (self.tmp / "state" / "services" / "withdrawn.json").write_text(json.dumps({"v": 1, "withdrawn": []}))
        self.tag("v1.1.0")
        self.cli("update", "--all")
        self.assertNotIn("keep", self.entry())
        self.age()
        self.cli("update", "--all")
        self.assertEqual(self.entry()["ref"], "v1.1.0")   # it follows again

    def test_follow_by_notice(self):
        first = self.add("--notify")
        self.assertEqual(self.entry()["follow"], "notify")
        self.tag("v1.1.0")
        self.cli("update", "--all")
        self.age()
        self.cli("update", "--all")
        self.assertEqual(self.entry()["commit"], first["commit"])   # told (a test reaches no bus), not taken
        r = self.cli("update", "echo-svc", "--yes")   # by hand, without --ref
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.entry()["ref"], "v1.1.0")
        git("tag", "v1.1.1", cwd=self.src)
        r = self.cli("update", "echo-svc", "--ref", "v1.1.1", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.entry()["follow"], "notify")   # still told after a take by hand
        self.assertEqual(self.cli("follow", "echo-svc", "tags").returncode, 0)
        self.assertEqual(self.entry()["follow"], "tags")
        self.assertNotEqual(self.cli("follow", "echo-svc", "sometimes").returncode, 0)

    def test_fetched_from_the_remotes_newest_release(self):
        self.add()
        remote = self.tmp / "platform"
        (remote / "catalog").mkdir(parents=True)
        (remote / "catalog" / "withdrawn.yaml").write_text(
            f'v: 1\nwithdrawn: [{{name: echo-svc, url: "{self.src}", reason: unsafe, why: fetched, since: s}}]\n')
        git("init", "-q", cwd=remote)
        git("add", "-A", cwd=remote)
        git("commit", "-qm", "w", cwd=remote)
        git("tag", "v9.9.9", cwd=remote)
        import names
        names.env_set(self.env, "SERVICE_WITHDRAWN_REMOTE", str(remote))
        self.cli("update", "--all")
        got = json.loads((self.tmp / "state" / "services" / "withdrawn.json").read_text())
        self.assertEqual((got["tag"], [w["reason"] for w in got["withdrawn"]]), ("v9.9.9", ["unsafe"]))
        self.assertFalse(self.runs())
        # a newer release that lifts it: lifted
        (remote / "catalog" / "withdrawn.yaml").write_text("v: 1\nwithdrawn: []\n")
        git("commit", "-qam", "lift", cwd=remote)
        git("tag", "v9.9.10", cwd=remote)
        self.cli("update", "--all")
        self.assertTrue(self.runs())
        # one it can't read: the last good copy stays
        (remote / "catalog" / "withdrawn.yaml").write_text("v: 7\n")
        git("commit", "-qam", "future", cwd=remote)
        git("tag", "v9.9.11", cwd=remote)
        self.cli("update", "--all")
        self.assertEqual(json.loads((self.tmp / "state" / "services" / "withdrawn.json").read_text())["tag"], "v9.9.10")


class InForce(unittest.TestCase):
    def test_merged_by_repository_the_stronger_wins_and_the_checkout_stays(self):
        url = "https://github.com/x/a"
        local = [{"name": "a", "url": url, "identity": sw.identity(url), "reason": "unmaintained", "why": "l",
                  "since": "s", "commits": []}]
        fetched = [{"name": "a", "url": url, "identity": sw.identity(url), "reason": "unsafe", "why": "f",
                    "since": "s", "commits": ["b" * 40]}]
        real = (sw.local, sw.fetched)
        self.addCleanup(lambda: (setattr(sw, "local", real[0]), setattr(sw, "fetched", real[1])))
        sw.local, sw.fetched = (lambda: local), (lambda: fetched)
        (w,) = sw.in_force()
        self.assertEqual((w["reason"], w["commits"]), ("unsafe", ["b" * 40]))
        sw.fetched = lambda: []   # a later fetch lifting what it added: the checkout's own stays
        self.assertEqual([w["reason"] for w in sw.in_force()], ["unmaintained"])

    def test_a_hand_edited_fetched_copy(self):
        import tempfile
        import hubconf
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, d, True)
        real = hubconf.STATE
        self.addCleanup(setattr, hubconf, "STATE", real)
        hubconf.STATE = d
        (d / "services").mkdir()
        (d / "services" / "withdrawn.json").write_text(json.dumps({"withdrawn": [
            {"name": "a", "identity": "github.com/x/a", "reason": "weird", "commits": "notalist"}, {"x": 1}]}))
        (w,) = sw.fetched()
        self.assertEqual((w["reason"], w["commits"]), ("unsafe", []))


class Mail(unittest.TestCase):
    def test_a_withdrawn_service_puts_no_questions(self):
        import installed_services
        import service_mail
        entries = {"q": {"name": "q", "url": "https://github.com/x/q", "commit": "c" * 40,
                         "granted": {"principal": True}}}
        real = (installed_services.entries, service_mail.records_on, sw.in_force)
        self.addCleanup(lambda: (setattr(installed_services, "entries", real[0]),
                                 setattr(service_mail, "records_on", real[1]), setattr(sw, "in_force", real[2])))
        installed_services.entries = lambda: entries
        service_mail.records_on = lambda: True
        sw.in_force = lambda: []
        self.assertEqual(list(service_mail.boxes()), ["q"])
        sw.in_force = lambda: [{"name": "q", "identity": "github.com/x/q", "reason": "unsafe", "why": "",
                                "since": "", "commits": []}]
        self.assertEqual(list(service_mail.boxes()), [])


class ToldOnce(unittest.TestCase):
    def test_a_release_is_told_once_and_again_when_unsent(self):
        import tempfile
        import alert
        import hubconf
        m = load_script("svccmd_told", ROOT / "bin" / "service-cmd.py")
        m.say = lambda *_a: None
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, d, True)
        real = (hubconf.STATE, alert._hubbus)
        self.addCleanup(lambda: (setattr(hubconf, "STATE", real[0]), setattr(alert, "_hubbus", real[1])))
        hubconf.STATE = d
        sent = []
        alert._hubbus = lambda *a, **k: False
        m._tell_release("s", "v1.1.0")
        self.assertFalse((d / "services" / "told-releases.json").exists())   # not sent: not marked
        alert._hubbus = lambda *a, **k: sent.append(a) or True
        m._tell_release("s", "v1.1.0")
        m._tell_release("s", "v1.1.0")
        self.assertEqual(len(sent), 1)
        m._tell_release("s", "v1.2.0")
        self.assertEqual(len(sent), 2)


class Relay(unittest.TestCase):
    def test_a_withdrawn_service_is_stopped_at_its_next_call(self):
        import service_tools

        class Child:
            stopped = False

            def stop(self):
                Child.stopped = True
        s = service_tools.Services("p", None)
        s.started = True
        s.children = {"x": Child()}
        s.routes = {"x__t": ("x", "t")}
        s._withdrawn = lambda name: "x was withdrawn as unsafe"
        res = s.call("x__t", {})
        self.assertTrue(res["isError"])
        self.assertTrue(Child.stopped)
        self.assertNotIn("x__t", s.routes)
        self.assertTrue(s.call("x__t", {})["isError"])   # gone since: said, no KeyError

    def test_the_timer_stops_one_and_survives_a_bad_read(self):
        import service_tools

        class Child:
            stopped = False

            def stop(self):
                self.stopped = True
        s = service_tools.Services("p", None)
        a, b = Child(), Child()
        s.children = {"a": a, "b": b}
        s.routes = {"a__t": ("a", "t"), "b__t": ("b", "t")}

        def withdrawn(name):
            if name == "a":
                raise OSError("a bad read")
            return "b was withdrawn"
        s._withdrawn = withdrawn
        s._recheck_once()
        self.assertEqual((a.stopped, b.stopped, sorted(s.routes)), (False, True, ["a__t"]))


class CheckCatalog(unittest.TestCase):
    def setUp(self):
        self.m = load_script("svccmd_check", ROOT / "bin" / "service-cmd.py")
        self.listed = [{"name": "ab", "url": "https://github.com/x/ab.git", "what": "x", "github_id": 5}]
        self.m.service_catalog = __import__("service_catalog")
        import service_releases
        self.rel = service_releases
        self.real = (service_catalog.load, service_releases.github_id)
        self.addCleanup(self.restore)
        service_catalog.load = lambda: self.listed
        self.m._release_tags = lambda url, local: ({"v1.0.0": "a" * 40}, [], {})
        self.m.cmd_check = lambda args: 0
        self.m.say = lambda *_a: None

    def restore(self):
        service_catalog.load, self.rel.github_id = self.real

    def test_github_id(self):
        self.rel.github_id = lambda url: (5, None)
        self.assertEqual(self.m._check_catalog([]), 0)
        self.rel.github_id = lambda url: (6, None)   # re-registered under the old name
        self.assertEqual(self.m._check_catalog([]), 1)
        self.rel.github_id = lambda url: (None, "gone")
        self.assertEqual(self.m._check_catalog([]), 1)
        self.rel.github_id = lambda url: (None, "rate-limited")   # said, not a failure
        self.assertEqual(self.m._check_catalog([]), 0)
        self.assertEqual(self.m._check_catalog(["nope"]), 1)


class InitLine(unittest.TestCase):
    def test_only_with_a_catalog(self):
        import contextlib
        import io
        m = load_script("agenthub_t", ROOT / "bin" / "agenthub")
        real = service_catalog.load
        self.addCleanup(setattr, service_catalog, "load", real)
        for listed, want in (([], ""), ([{"name": "ab"}], "brunna service list --available")):
            service_catalog.load = lambda listed=listed: listed
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                m.services_hint()
            self.assertEqual(want in out.getvalue() and bool(out.getvalue()), bool(want))


if __name__ == "__main__":
    unittest.main()
