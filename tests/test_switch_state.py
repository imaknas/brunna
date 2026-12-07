"""The switch record decides (docs/design/git-broker.md, "Switch state: the rebuild's record is the authority", r5):
while <state>/git-broker/<project>/switch.json exists the project is published fenced, with the record's folders,
whatever its registry entry says; an entry overlapping a recorded folder is published disabled; only the rebuild
writes a record and only `brunna git-broker off` removes one, under the registry's lock with a publish. Each test runs
the platform's code in a child process on a throwaway config and state (nothing live is read or written)."""
import errno
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import unicodedata
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import switch_state  # noqa: E402

PRELUDE = textwrap.dedent("""
    import json, os, pathlib, sys
    sys.path.insert(0, sys.argv[1])
    import hubconf, registry, switch_state, isolation, policy
    STATE = hubconf.STATE
    def rec(name, ws, rt=None, state="rebuilt", git=True):
        r = switch_state.record(state, ws, rt, git=switch_state.git_identity(ws) if git and state == "rebuilt" else None,
                                at="20261204-000000" if state == "rebuilt" else None)
        switch_state.write(name, r, STATE)
        return r
    def pub():
        return json.loads((registry.CACHE / "index.json").read_text())
    out = {}
""")

APPLE = sys.platform == "darwin"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="sw")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state = self.tmp / "state"
        self.cfg = self.tmp / "config"
        self.reg = self.cfg / "projects"
        self.reg.mkdir(parents=True)
        self.svc = self.tmp / "services"
        self.settings = {"v": 1, "registry_dir": "projects", "owner": {"address": "owner", "tag": "owner"},
                         "services_root": str(self.svc)}
        self.write_settings()
        self.env = {**{k: v for k, v in os.environ.items()
                       if not k.startswith(("AGENT_HUB_", "BRUNNA_")) or k in ("AGENT_HUB_PYTHON", "BRUNNA_PYTHON")},
                    "HOME": str(self.tmp / "home"), "AGENT_HUB_CONFIG": str(self.cfg),
                    "AGENT_HUB_STATE": str(self.state), "AGENT_HUB_LANG_UI": "en"}

    def write_settings(self):
        (self.cfg / "hub.json").write_text(json.dumps(self.settings))

    def ws(self, name, make=True) -> pathlib.Path:
        p = self.tmp / "ws" / name
        if make:
            p.mkdir(parents=True, exist_ok=True)
        return p

    def entry(self, name, ws=None, on=True, extra=""):
        ws = ws if ws is not None else self.ws(name)
        enf = "enforce:\n  sandbox: true\n  git: platform\n" if on else "enforce:\n  sandbox: true\n"
        (self.reg / f"{name}.yaml").write_text(f"v: 1\nname: {name}\npaths:\n  workspace: {ws}\n{enf}{extra}")

    def run_py(self, body: str, ok=True) -> dict:
        r = subprocess.run([sys.executable, "-c", PRELUDE + textwrap.dedent(body) + "\nprint(json.dumps(out, default=str))",
                            str(BIN)], env=self.env, capture_output=True, text=True, timeout=120)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            self.fail(r.stdout + r.stderr)


class RegistryEdit(Base):
    """A registry edit alone never unfences a recorded project."""

    def check_fenced(self, body_before: str = ""):
        got = self.run_py(body_before + """
            i = registry.refresh()
            d = i["projects"].get("pa")
            out["doc"] = d
            out["sandboxed"] = isolation.sandboxed(d)
            out["git"] = policy.git_platform(d)
            out["switched"] = i.get("switched", {})
            out["errors"] = i.get("errors", {})
            out["published_switch"] = pub()["projects"]["pa"].get("switch")
            out["roster"] = hubconf.roster_projects().get("pa")
        """)
        self.assertTrue(got["sandboxed"], got)
        self.assertTrue(got["git"], got)
        self.assertEqual(got["doc"]["enforce"]["git"], "platform")
        self.assertIsNotNone(got["published_switch"])
        self.assertEqual(got["roster"]["enforce"], {"sandbox": True, "git": "platform"} | {
            k: v for k, v in got["roster"]["enforce"].items() if k not in ("sandbox", "git")})
        self.assertTrue(got["roster"]["switch"])
        return got

    def setUp(self):
        super().setUp()
        self.entry("pa")
        self.run_py(f"rec('pa', {str(self.ws('pa'))!r})\nregistry.refresh()")

    def test_switched_off_in_the_yaml(self):
        self.entry("pa", on=False)
        got = self.check_fenced()
        self.assertIn("git-broker off pa", got["switched"]["pa"])

    def test_enforce_removed(self):
        (self.reg / "pa.yaml").write_text(f"v: 1\nname: pa\npaths:\n  workspace: {self.ws('pa')}\n")
        got = self.check_fenced()
        self.assertIn("git-broker off pa", got["switched"]["pa"])

    def test_exempt(self):
        self.settings["service_sandbox_exempt"] = ["pa"]
        self.write_settings()
        self.entry("pa", extra="purpose: exempt now\n")
        got = self.check_fenced()
        self.assertNotIn("pa", got["errors"])   # the exempt rule is skipped for a recorded name: it validates
        self.assertIn("service_sandbox_exempt", got["switched"]["pa"])
        # valid only because the record stands: never the cached last valid entry
        self.assertNotIn("purpose", json.loads((self.state / "shared" / "registry" / "pa.json").read_text()))
        got = self.run_py("""out["letter"] = registry.validate({"v": 1, "name": "pa", "paths": {"workspace": "/x"},
                                                            "enforce": {"sandbox": True, "git": "platform"}}, "pa")""")
        self.assertEqual(got["letter"], [])   # outside a refresh (manifest.update), the record decides too

    def test_file_removed(self):
        (self.reg / "pa.yaml").unlink()
        self.entry("pb")   # wrong_registry: a registry with no files is never rebuilt from
        got = self.check_fenced()
        self.assertIn("gone", got["switched"]["pa"])
        self.assertTrue((self.state / "shared" / "registry" / "pa.json").exists())   # the cache loop spares it

    def test_file_invalid(self):
        (self.reg / "pa.yaml").write_text("v: 1\nname: pa\nnot a key: [\n")
        self.check_fenced()

    def test_off_then_the_same_edit_unfences(self):
        self.entry("pa", on=False)
        got = self.run_py("""
            with registry.switch_lock():
                out["published"] = registry.publish_switch(without={"pa"}) is not None
                out["removed"] = switch_state.remove("pa", STATE)
            d = registry.refresh()["projects"]["pa"]
            out["sandboxed_git"] = policy.git_platform(d)
            out["switch"] = d.get("switch")
        """)
        self.assertTrue(got["published"] and got["removed"])
        self.assertFalse(got["sandboxed_git"])
        self.assertIsNone(got["switch"])


class Paths(Base):
    def test_a_path_edit_is_an_error_and_the_recorded_paths_stay(self):
        a, b = self.ws("pa"), self.ws("pa2")
        self.entry("pa", ws=a)
        self.run_py(f"rec('pa', {str(a)!r})")
        for ws, err in ((b, True), (a, False)):   # A -> B -> A
            self.entry("pa", ws=ws)
            got = self.run_py("""
                i = registry.refresh()
                out["ws"] = i["projects"]["pa"]["paths"]["workspace"]
                out["errors"] = i["errors"].get("pa", [])
            """)
            self.assertEqual(got["ws"], str(a))
            self.assertEqual(bool(got["errors"]), err, got)

    def test_a_runtime_folder_missing_or_another(self):
        a = self.ws("pa")
        self.entry("pa", ws=a, extra="runtime: {}\n")
        (self.svc / "pa").mkdir(parents=True)
        self.run_py(f"rec('pa', {str(a)!r}, {str(self.svc / 'pa')!r})")
        self.entry("pa", ws=a)   # runtime: dropped
        got = self.run_py("""
            i = registry.refresh()
            out["errors"] = i["errors"].get("pa", [])
            out["runtime"] = str(registry.dirs({**i["projects"]["pa"], "name": "pa"})["runtime"])
            out["letter"] = registry.letter_errors({"name": "pa"}, {"name": "pa", "runtime": {}}, "pa", None)
        """)
        self.assertTrue([e for e in got["errors"] if "runtime" in e], got)
        self.assertEqual(got["runtime"], str(self.svc / "pa"))   # dirs() prefers the record's
        self.assertTrue(got["letter"], got)   # manifest.update can't drop runtime:
        self.entry("pa", ws=a, extra="runtime: {}\n")
        self.settings["services_root"] = str(self.tmp / "elsewhere")   # the root moved: the same error
        self.write_settings()
        got = self.run_py("""out["errors"] = registry.refresh(computed=True)["errors"].get("pa", [])""")
        self.assertTrue([e for e in got["errors"] if "runtime folder" in e], got)


class Overlap(Base):
    """Another entry whose folders are, hold or sit inside a recorded folder is published disabled, never from its last
    valid doc; folders compared by identity."""

    def setUp(self):
        super().setUp()
        self.a = self.ws("Alpha")
        self.entry("pa", ws=self.a)

    def record(self):
        self.run_py(f"rec('pa', {str(self.a)!r})")

    def published(self, name="pb") -> dict:
        return self.run_py(f"""
            i = registry.refresh()
            out["doc"] = i["projects"].get({name!r})
            out["errors"] = i["errors"].get({name!r}, [])
        """)

    def assert_disabled(self, got):
        self.assertEqual(got["doc"].get("disabled"), {"overlaps": ["pa"]}, got)
        self.assertNotIn("paths", got["doc"])
        self.assertNotIn("allow_write", got["doc"])
        self.assertTrue(got["errors"])

    def test_a_copy_under_a_new_name_and_inside_and_around(self):
        self.record()
        for ws in (self.a, self.a / "sub", self.a.parent):
            self.entry("pb", ws=ws, on=False)
            self.assert_disabled(self.published())

    @unittest.skipUnless(APPLE, "APFS: case-insensitive, normalization-insensitive, firmlinked")
    def test_another_case_normalization_and_firmlink(self):
        nfd = self.ws(unicodedata.normalize("NFD", "Café"))
        self.entry("pa", ws=nfd)
        self.a = nfd
        self.record()
        for ws in (str(nfd.parent / "CAFÉ"),
                   str(nfd.parent / unicodedata.normalize("NFC", "Café")),
                   "/System/Volumes/Data" + str(nfd)):
            self.entry("pb", ws=ws, on=False)
            self.assert_disabled(self.published())
            self.assertTrue(switch_state.new_project_refusal("pc", [ws], self.state), ws)

    def test_an_overlap_that_predates_the_rebuild_is_never_its_last_valid_doc(self):
        b = self.ws("pb")
        self.entry("pb", ws=b, on=False, extra=f"allow_write:\n  - {self.a}\n")
        self.published()   # pb published (and cached) while A had no record
        self.record()
        self.assert_disabled(self.published())

    def test_a_folder_replaced_by_a_link_under_an_unchanged_yaml(self):
        b = self.ws("pb")
        self.entry("pb", ws=b, on=False)
        self.record()
        self.assertEqual(self.published()["doc"]["paths"]["workspace"], str(b))
        shutil.rmtree(b)
        b.symlink_to(self.a)
        self.assert_disabled(self.published())

    def test_the_rebuild_precondition_refuses_while_one_stands(self):
        self.entry("pb", ws=self.a / "sub", on=False)
        got = self.run_py("""
            import git_rebuild as gr
            ps = registry.refresh()["projects"]
            out["refused"] = gr.overlapping("pa", {**ps["pa"], "name": "pa"}, ps)
        """)
        self.assertEqual(got["refused"], ["pb"])

    def test_lookups_through_the_overlapping_spelling_resolve_to_the_recorded_project(self):
        (self.a / "w").mkdir()
        self.entry("pb", ws=self.a, on=False)
        self.record()
        spelled = self.a.parent / self.a.name.lower() / "w" if APPLE else self.a / "w"
        got = self.run_py(f"""
            registry.refresh()
            import project_git
            out["holding"] = (project_git.holding({str(spelled)!r}) or [None])[0]
            out["at"] = (policy.project_at({str(self.a / 'w')!r}) or {{}}).get("name")
            out["fenced"] = policy.git_platform(project_git.holding({str(spelled)!r})[1])
        """)
        self.assertEqual(got["holding"], "pa")
        self.assertEqual(got["at"], "pa")
        self.assertTrue(got["fenced"])

    def test_two_recorded_projects_overlapping(self):
        self.entry("pb", ws=self.a / "sub")
        (self.a / "sub").mkdir()
        self.record()
        self.run_py(f"rec('pb', {str(self.a / 'sub')!r})")
        got = self.run_py("""
            i = registry.refresh()
            out["a"], out["b"] = i["projects"]["pa"].get("switch"), i["projects"]["pb"].get("switch")
            out["errors"] = i["errors"]
        """)
        self.assertTrue(got["a"] and got["b"])
        self.assertTrue(got["errors"].get("pa") and got["errors"].get("pb"))


class Missing(Base):
    def test_missing_folders_are_compared_from_their_nearest_ancestor(self):
        a = self.ws("pa")
        rec = switch_state.folders(switch_state.record("rebuilt", a))
        self.assertFalse(switch_state.overlap(self.tmp / "ws" / "idea-new", rec))       # a new idea sandbox
        self.assertFalse(switch_state.overlap(self.tmp / "ws" / "new" / "deeper", rec))  # onboarding into a new folder
        self.assertTrue(switch_state.overlap(a / "not" / "yet", rec))                    # inside a recorded one
        # a recorded runtime folder not made yet: an entry next to it isn't refused, one below it is
        rt = switch_state.folders(switch_state.record("rebuilt", a, self.svc / "pa"))
        self.assertFalse(switch_state.overlap(self.svc / "pb", rt))
        self.assertTrue(switch_state.overlap(self.svc / "pa" / "x", rt))

    def test_other_errors_count_as_overlapping(self):
        a = self.ws("pa")
        rec = switch_state.folders(switch_state.record("rebuilt", a))
        for code in (errno.EPERM, errno.ELOOP):
            def st(p, code=code):
                if p == str(self.tmp / "ws" / "pb"):
                    raise OSError(code, os.strerror(code))
                return os.stat(p)
            self.assertTrue(switch_state.overlap(self.tmp / "ws" / "pb", rec, stat_=st))


class RosterInSandbox(unittest.TestCase):
    """The roster fallback takes a denied read of the records for none only where the platform's state can't be read at
    all (a sandbox); outside one it raises, never reads as no record."""

    def test_a_denied_read(self):
        import hubconf
        import isolation
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="swr")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        out = {"pa": {"name": "pa", "paths": {"workspace": "/w"}, "_roster": True}}
        denied = mock.patch.object(hubconf.os, "lstat", side_effect=PermissionError(errno.EPERM, "denied"))
        with denied, mock.patch.object(isolation, "platform_readable", lambda: False):
            self.assertEqual(hubconf.roster_switch(dict(out), tmp), out)
        with denied, mock.patch.object(isolation, "platform_readable", lambda: True):
            with self.assertRaises(OSError):
                hubconf.roster_switch(dict(out), tmp)
        (tmp / "git-broker").mkdir()
        listing = mock.patch.object(switch_state, "listing", side_effect=PermissionError(errno.EPERM, "denied"))
        with listing, mock.patch.object(isolation, "platform_readable", lambda: False):
            self.assertEqual(hubconf.roster_switch(dict(out), tmp), out)
        with listing, mock.patch.object(isolation, "platform_readable", lambda: True):
            with self.assertRaises(OSError):
                hubconf.roster_switch(dict(out), tmp)


class Identity(unittest.TestCase):
    @unittest.skipUnless(APPLE, "APFS: the System and Data volumes")
    def test_the_system_volume_then_a_data_volume_folder(self):
        """Looked up in this order, the Data folder still gets its own volume's UUID (no cache keyed by st_dev)."""
        sys_id = switch_state.identity("/")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="swi")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        data_id = switch_state.identity(tmp)
        self.assertNotEqual(sys_id.split(":")[0], data_id.split(":")[0])
        self.assertEqual(data_id.split(":")[0], switch_state.identity("/System/Volumes/Data" + str(tmp)).split(":")[0])

    def test_a_path_that_cant_be_stated_has_no_identity(self):
        self.assertIsNone(switch_state.identity("/no\0such"))
        self.assertIsNone(switch_state.identity("/nonexistent/x"))


class Records(Base):
    def test_absent_only_on_enoent_and_enotdir(self):
        self.assertIsNone(switch_state.read("pa", self.state))
        (self.state / "git-broker").mkdir(parents=True)
        (self.state / "git-broker" / "pa").write_text("a file")   # ENOTDIR
        self.assertIsNone(switch_state.read("pa", self.state))
        (self.state / "git-broker" / "pa").unlink()
        f = switch_state.path("pa", self.state)
        f.parent.mkdir()
        f.write_text("{torn")
        self.assertIs(switch_state.read("pa", self.state), switch_state.UNREADABLE)
        with mock.patch.object(switch_state.os, "open", side_effect=PermissionError(errno.EPERM, "denied")):
            self.assertIs(switch_state.read("pa", self.state), switch_state.UNREADABLE)

    def test_an_unreadable_record_is_fenced_with_no_folders(self):
        self.entry("pa")
        f = switch_state.path("pa", self.state)
        f.parent.mkdir(parents=True)
        f.write_text("{torn")
        got = self.run_py("""
            import git_broker
            i = registry.refresh()
            d = i["projects"]["pa"]
            out["fenced"], out["ws"] = isolation.sandboxed(d), (d.get("paths") or {}).get("workspace")
            out["state"] = git_broker.switch_state("pa")
        """)
        self.assertTrue(got["fenced"])
        self.assertIsNone(got["ws"])
        self.assertEqual(got["state"], "recorded, mismatch")

    def test_an_unreadable_record_keeps_its_folders_claimed(self):
        a = self.ws("pa")
        self.entry("pa")
        self.run_py(f"rec('pa', {str(a)!r})\nregistry.refresh()")
        switch_state.path("pa", self.state).write_text("{torn")
        self.entry("pb", ws=a / "copy", on=False)   # a copy claiming the folder while the record can't be read
        got = self.run_py("""
            out["first"] = registry.refresh()["projects"]["pb"].get("disabled")
            out["second"] = registry.refresh()["projects"]["pb"].get("disabled")   # still, a refresh later
            out["pa_ws"] = (pub()["projects"]["pa"].get("paths") or {}).get("workspace")
        """)
        self.assertEqual(got["first"], {"overlaps": ["pa"]})
        self.assertEqual(got["second"], {"overlaps": ["pa"]})
        self.assertIsNone(got["pa_ws"])

    def test_no_runtime_folder_recorded_no_runtime_published(self):
        a = self.ws("pa")
        self.entry("pa", extra="runtime: {}\n")
        got = self.run_py(f"""
            rec('pa', {str(a)!r})
            d = registry.refresh()["projects"]["pa"]
            out["runtime"] = "runtime" in d
            out["dir"] = registry.dirs({{**d, "name": "pa"}})["runtime"]
        """)
        self.assertEqual(got, {"runtime": False, "dir": None})

    def test_no_old_doc_publishes_the_minimal_fenced_doc(self):
        self.entry("pb")
        a = self.ws("pa")
        got = self.run_py(f"""
            rec('pa', {str(a)!r}, state="rebuilding")
            d = registry.refresh()["projects"]["pa"]
            out["doc"] = d
        """)
        self.assertEqual(got["doc"]["paths"], {"workspace": str(a)})
        self.assertEqual(got["doc"]["enforce"], {"sandbox": True, "git": "platform"})
        self.assertNotIn("services", got["doc"])

    @unittest.skipIf(os.geteuid() == 0, "root reads a folder whatever its mode")
    def test_a_listing_that_fails_keeps_the_old_index(self):
        self.entry("pa")
        self.run_py("registry.refresh()")
        before = (self.state / "shared" / "registry" / "index.json").read_text()
        (self.state / "git-broker").mkdir(parents=True, exist_ok=True)
        os.chmod(self.state / "git-broker", 0)
        self.addCleanup(os.chmod, self.state / "git-broker", 0o700)
        self.entry("pa", on=False)
        self.run_py("registry.refresh()")
        self.assertEqual((self.state / "shared" / "registry" / "index.json").read_text(), before)

    def test_an_overlay_that_doesnt_validate_keeps_the_last_valid_fenced_doc(self):
        """The YAML valid (switched off), its overlaid doc not: the doc published last (old["projects"]) is kept, fenced."""
        self.entry("pa", extra="purpose: first\n")
        a = self.ws("pa")
        got = self.run_py(f"""
            rec('pa', {str(a)!r})
            registry.refresh()
            real = registry.validate
            def validate(doc, stem):
                enf = doc.get("enforce") or {{}}
                if stem == "pa" and doc.get("purpose") == "second" and enf.get("git") == "platform":
                    return ["no (the overlaid doc only)"]
                return real(doc, stem)
            registry.validate = validate
            p = pathlib.Path({str(self.reg / 'pa.yaml')!r})
            p.write_text(p.read_text().replace("first", "second").replace("  git: platform\\n", ""))
            i = registry.refresh()
            out["purpose"] = i["projects"]["pa"].get("purpose")
            out["fenced"] = isolation.sandboxed(i["projects"]["pa"]) and policy.git_platform(i["projects"]["pa"])
            out["errors"] = i["errors"].get("pa")
            out["cached"] = json.loads((registry.CACHE / "pa.json").read_text()).get("purpose")
        """)
        self.assertTrue(got["fenced"])
        self.assertEqual(got["purpose"], "first", got)
        self.assertEqual(got["cached"], "second")   # the YAML itself was valid: its cache is the new one
        self.assertTrue([e for e in got["errors"] if "doesn't validate" in e], got)

    def test_the_format(self):
        """3 only when the index carries an overlay; older code (which reads at most 2) keeps every plain index."""
        self.entry("pa")
        got = self.run_py(f"""
            registry.refresh()
            out["plain"] = pub()["format"]
            rec('pa', {str(self.ws('pa'))!r})
            registry.refresh()
            out["format"] = pub()["format"]
            registry.INDEX_FORMAT, registry.PLAIN_FORMAT = 2, 2   # older code
            try:
                registry.published()
            except registry.NoIndex as e:
                out["published"] = str(e)
            try:
                registry.refresh()
            except registry.NoIndex as e:
                out["refresh"] = str(e)
        """)
        self.assertEqual((got["plain"], got["format"]), (2, 3))
        self.assertIn("newer code", got["published"])
        self.assertIn("newer code", got["refresh"])

    def test_states(self):
        a = self.ws("pa")
        (a / ".git").mkdir()
        self.entry("pa")
        got = self.run_py(f"""
            import git_broker
            out["none"] = git_broker.switch_state("pa", {{"enforce": {{"sandbox": True, "git": "platform"}}}})
            out["off"] = git_broker.switch_state("pa", {{"enforce": {{"sandbox": True}}}})
            rec('pa', {str(a)!r}, state="rebuilding")
            out["rebuilding"] = git_broker.switch_state("pa")
            rec('pa', {str(a)!r})
            out["rebuilt"] = git_broker.switch_state("pa")
            os.rename({str(a / '.git')!r}, {str(a / 'old')!r}); os.mkdir({str(a / '.git')!r})
            out["git"] = git_broker.switch_state("pa")
        """)
        self.assertEqual(got, {"none": "on, not rebuilt", "off": "off", "rebuilding": "on, not rebuilt",
                               "rebuilt": "rebuilt", "git": "recorded, mismatch"})


class Commands(Base):
    """The rebuild's two writes and off, against the registry, under its lock."""

    def setUp(self):
        super().setUp()
        self.a = self.ws("pa")
        (self.a / ".git").mkdir()
        self.entry("pa")

    def test_off_publishes_before_it_unlinks_and_renders_after_the_lock(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            rec('pa', {str(self.a)!r})
            registry.refresh()
            seen = []
            def render(p):
                with registry.refresh_lock(exclusive=True, wait_s=0) as held:
                    seen.append(bool(held))
                seen.append(switch_state.read("pa") is None)
                return 0
            real = registry.publish_switch
            def publish(without=frozenset()):
                seen.append(switch_state.read("pa") is not None)   # the record still there while it publishes
                return real(without)
            registry.publish_switch = publish
            out["code"] = w.off_command("pa", ask=lambda q: "y", render=render)
            out["seen"] = seen
            out["switch"] = pub()["projects"]["pa"].get("switch")
            out["again"] = w.off_command("pa", ask=lambda q: "y", render=lambda p: 0)   # idempotent
        """)
        self.assertEqual(got["code"], 0)
        self.assertEqual(got["seen"][:3], [True, True, True])
        self.assertIsNone(got["switch"])
        self.assertEqual(got["again"], 0)

    def test_off_with_a_publish_that_fails_keeps_the_record(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            rec('pa', {str(self.a)!r})
            registry.publish_switch = lambda without=frozenset(): None
            out["code"] = w.off_command("pa", ask=lambda q: "y", render=lambda p: 0)
            out["kept"] = switch_state.read("pa") is not None
        """)
        self.assertEqual(got, {"code": 1, "kept": True})

    def test_off_from_a_linked_worktree_refuses(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            rec('pa', {str(self.a)!r})
            hubconf.worktree_lookup = lambda: True
            out["code"] = w.off_command("pa", ask=lambda q: "y", render=lambda p: 0)
            out["kept"] = switch_state.read("pa") is not None
        """)
        self.assertEqual(got, {"code": 1, "kept": True})

    def test_the_rebuild_against_a_registry_edit(self):
        b = self.ws("pb")
        got = self.run_py(f"""
            import git_rebuild_write as w, git_broker
            sw = w.Switch()
            pinned = sw.begin("pa")
            out["begin"] = pub()["projects"]["pa"]["switch"]["state"]
            out["state"] = git_broker.switch_state("pa")
            p = pathlib.Path({str(self.reg / 'pa.yaml')!r})
            p.write_text(p.read_text().replace({str(self.a)!r}, {str(b)!r}))   # a path edit mid-rebuild
            out["pinned_ws"] = registry.refresh()["projects"]["pa"]["paths"]["workspace"]
            try:
                sw.finish("pa", pinned, "20261204-000000")
            except w.Refused as e:
                out["finish"] = str(e)
            out["after"] = switch_state.read("pa")["state"]
        """)
        self.assertEqual(got["begin"], "rebuilding")
        self.assertEqual(got["state"], "on, not rebuilt")
        self.assertEqual(got["pinned_ws"], str(self.a))
        self.assertIn("changed its folders", got["finish"])
        self.assertEqual(got["after"], "rebuilding")

    def test_a_new_overlapping_entry_mid_rebuild(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            sw = w.Switch()
            pinned = sw.begin("pa")
            pathlib.Path({str(self.reg / 'pb.yaml')!r}).write_text("v: 1\\nname: pb\\npaths:\\n  workspace: {self.a / 'x'}\\n")
            out["pb"] = registry.refresh()["projects"]["pb"].get("disabled")
            try:
                sw.finish("pa", pinned, "t")
            except w.Refused as e:
                out["finish"] = str(e)
            out["after"] = switch_state.read("pa")["state"]
        """)
        self.assertEqual(got["pb"], {"overlaps": ["pa"]})
        self.assertIn("overlap", got["finish"])
        self.assertEqual(got["after"], "rebuilding")

    def test_the_rebuild_writes_rebuilt_last(self):
        got = self.run_py("""
            import git_rebuild_write as w, git_broker
            sw = w.Switch()
            pinned = sw.begin("pa")
            r = sw.finish("pa", pinned, "20261204-000000")
            out["state"] = git_broker.switch_state("pa")
            out["published"] = pub()["projects"]["pa"]["switch"]["state"]
        """)
        self.assertEqual(got, {"state": "rebuilt", "published": "rebuilt"})

    def test_a_begin_whose_publish_fails_takes_the_record_back(self):
        got = self.run_py("""
            import git_rebuild_write as w
            registry.publish_switch = lambda without=frozenset(): None
            try:
                w.Switch().begin("pa")
            except w.Refused as e:
                out["why"] = str(e)
            out["record"] = switch_state.read("pa")
        """)
        self.assertIn("taken back", got["why"])
        self.assertIsNone(got["record"])

    def test_a_begin_whose_publish_raises_takes_the_record_back(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            prev = rec('pa', {str(self.a)!r})
            def boom(without=frozenset()):
                raise RuntimeError("disk full")
            registry.publish_switch = boom
            try:
                w.Switch().begin("pa")
            except w.Refused as e:
                out["why"] = str(e)
            out["same"] = switch_state.read("pa") == prev
        """)
        self.assertIn("disk full", got["why"])
        self.assertTrue(got["same"])

    def test_the_precondition_and_a_record_standing(self):
        got = self.run_py(f"""
            import git_rebuild as gr
            rec('pa', {str(self.a)!r})
            ps = registry.refresh()["projects"]
            own = gr.own_entry("pa", {{**ps["pa"], "name": "pa"}})
            out["match"] = gr.switch_refusals("pa", own, ps, STATE)
            os.rename({str(self.a / '.git')!r}, {str(self.a / 'g2')!r}); os.mkdir({str(self.a / '.git')!r})
            out["git_only"] = gr.switch_refusals("pa", own, ps, STATE)   # only the .git differs: rebuilt over
            rec('pa', {str(self.a)!r}, state="rebuilding")
            out["leftover"] = gr.switch_refusals("pa", own, ps, STATE)
            rec('pa', {str(self.ws('elsewhere'))!r})
            out["paths"] = gr.switch_refusals("pa", own, ps, STATE)
            switch_state.path("pa").write_text("{{torn")
            out["unreadable"] = gr.switch_refusals("pa", own, ps, STATE)
            p = pathlib.Path({str(self.reg / 'pa.yaml')!r})
            p.write_text(p.read_text().replace("  git: platform\\n", ""))
            rec('pa', {str(self.a)!r})
            ps = registry.refresh()["projects"]
            out["yaml_off"] = policy.git_platform(gr.own_entry("pa", {{**ps["pa"], "name": "pa"}}))
            out["published_on"] = policy.git_platform(ps["pa"])
        """)
        self.assertEqual(got["match"], [])
        self.assertEqual(got["git_only"], [])
        self.assertEqual(got["leftover"], [])
        self.assertTrue(got["paths"] and "git-broker off" in got["paths"][0])
        self.assertTrue(got["unreadable"])
        self.assertFalse(got["yaml_off"])        # S7: a record alone doesn't make it eligible
        self.assertTrue(got["published_on"])


class Refusals(Base):
    def test_uninstall_renames_and_new_names(self):
        a = self.ws("pa")
        self.entry("pa")
        got = self.run_py(f"""
            rec('pa', {str(a)!r})
            import importlib.util
            spec = importlib.util.spec_from_file_location("uninstall", os.path.join(sys.argv[1], "uninstall.py"))
            u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)
            out["uninstall"] = u.switch_records_refusal()
            out["new_name"] = switch_state.new_project_refusal("pa", [])
            out["new_folder"] = switch_state.new_project_refusal("pz", [{str(a / 'inner')!r}])
            out["fine"] = switch_state.new_project_refusal("pz", [{str(self.tmp / 'ws' / 'pz')!r}])
        """)
        self.assertIn("git-broker off", got["uninstall"])
        self.assertTrue(got["new_name"] and got["new_folder"])
        self.assertIsNone(got["fine"])
        r = subprocess.run([sys.executable, str(BIN / "switch_state.py"), "recorded", "pa", "pq"], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "pa"))   # rename-project.sh's question
        r = subprocess.run([sys.executable, str(BIN / "project-rename.py"), "pa", "pq", "--json"], env=self.env,
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("\"busy\"", r.stdout + r.stderr)   # 409 in the lease runner's contract; the detail says why
        self.assertIn("switch record", r.stdout + r.stderr)

    def test_doctor_names_the_escape(self):
        (self.state / "git-broker" / "pa").mkdir(parents=True)
        (self.state / "git-broker" / "pa" / "repos.json").write_text(json.dumps({"repos": [{"git": "/x/.git",
                                                                                            "workspace": True}]}))
        self.entry("pa")
        got = self.run_py("""
            registry.refresh()
            from importlib.machinery import SourceFileLoader
            import importlib.util
            loader = SourceFileLoader("agenthub_cli", os.path.join(sys.argv[1], "agenthub"))
            spec = importlib.util.spec_from_loader("agenthub_cli", loader)
            m = importlib.util.module_from_spec(spec); loader.exec_module(m)
            rows = []
            m.doctor_switch_records(lambda level, text, fix=None: rows.append([level, text]))
            out["rows"] = rows
        """)
        self.assertTrue([r for r in got["rows"] if "no switch record" in r[1]], got)


class Consumers(Base):
    """A disabled doc, a minimal fenced doc and an unreadable record's doc (sandbox on, no workspace) go through
    everything that reads the index without breaking it, and give nothing a workspace or a service."""

    def test_the_odd_docs_through_their_readers(self):
        a = self.ws("pa")
        self.entry("pa")
        self.entry("pb", ws=a / "inside", on=False, extra="services:\n  - {name: s, run: sleep 1, keepalive: true}\n")
        self.entry("pz")
        f = switch_state.path("pc", self.state)
        f.parent.mkdir(parents=True)
        f.write_text("{torn")   # an unreadable record of a project with no entry
        got = self.run_py(f"""
            import importlib.util, git_broker
            rec('pa', {str(a)!r}, state="rebuilding")
            rec('pm', {str(self.ws('pm'))!r})   # a record with no entry and no old doc: the minimal fenced doc
            i = registry.refresh()
            ps = i["projects"]
            out["kinds"] = {{n: ("disabled" if ps[n].get("disabled") else "switch" if ps[n].get("switch") else "plain")
                             for n in ("pa", "pb", "pc", "pm", "pz")}}
            out["pc_ws"] = (ps["pc"].get("paths") or {{}}).get("workspace")
            pols = {{}}
            for n in ("pb", "pc", "pm"):
                try:
                    pol = policy.policy(n, {{**ps[n], "name": n}}, i)
                    pols[n] = str(pol.get("workspace"))
                except Exception as e:
                    pols[n] = type(e).__name__ + ": " + str(e)[:200]
            out["policy"] = pols
            spec = importlib.util.spec_from_file_location("rs", os.path.join(sys.argv[1], "render-services.py"))
            rs = importlib.util.module_from_spec(spec); spec.loader.exec_module(rs)
            want, problems, keep, _k = rs._desired(i)
            out["labels"] = sorted(want)
            jobs, _skipped, _renames = registry.scheduler_jobs(i, set())
            out["jobs"] = sorted(j["name"] for j in jobs if j["name"].split("/")[0] in ("pb", "pc", "pm"))
            b = git_broker.Broker(STATE, STATE / "sh", projects=lambda: ps)
            out["overlap"] = {{n: b.overlap(n, {{**ps[n], "name": n}}, ps) for n in ("pa", "pm")}}
        """)
        self.assertEqual(got["kinds"], {"pa": "switch", "pb": "disabled", "pc": "switch", "pm": "switch",
                                        "pz": "plain"})
        self.assertIsNone(got["pc_ws"])
        self.assertFalse([l for l in got["labels"] if ".pb." in l or l.endswith(".pb")], got["labels"])
        self.assertEqual(got["jobs"], [])
        # a workspace in the temp area every sandboxed project writes (a clone's temp folders on CI) is refused for that
        # alone; elsewhere neither record is another project's overlap
        import isolation
        want = {n: (f"{n} isn't served: its workspace is in the temp area every sandboxed project writes; nothing was run"
                    if isolation.in_system_tmp(self.tmp) else None) for n in ("pa", "pm")}
        self.assertEqual(got["overlap"], want)
        for n, v in got["policy"].items():   # no workspace: refused or empty, never another project's folder
            self.assertNotIn(str(a), v, (n, v))
        r = subprocess.run([sys.executable, str(BIN / "render-project-settings.py"), "--report"], env=self.env,
                           capture_output=True, text=True, timeout=120)
        self.assertNotIn("Traceback", r.stdout + r.stderr)


class MoreRefusals(Base):
    def setUp(self):
        super().setUp()
        self.a = self.ws("pa")
        self.entry("pa")
        self.run_py(f"rec('pa', {str(self.a)!r})")

    def test_a_folder_of_projects_isnt_refused_for_holding_a_recorded_one(self):
        """connect asks the folder it is given with contains=False (each project in it is asked on its own, whole)."""
        got = self.run_py(f"""
            out["named"] = switch_state.new_project_refusal("ws", [{str(self.a.parent)!r}], contains=False)
            out["whole"] = switch_state.new_project_refusal("ws", [{str(self.a.parent)!r}])
            out["inside"] = switch_state.new_project_refusal("x", [{str(self.a / 'x')!r}], contains=False)
        """)
        self.assertIsNone(got["named"])
        self.assertIn("switch record", got["whole"] or "")
        self.assertIn("switch record", got["inside"] or "")

    def test_create_idea_sandbox_refuses_a_recorded_name(self):
        self.settings["workspace_root"] = str(self.tmp / "ws")
        self.write_settings()
        self.run_py(f"rec('pq', {str(self.tmp / 'elsewhere')!r})")   # not registered, but recorded
        (self.tmp / "elsewhere").mkdir()
        r = subprocess.run([sys.executable, str(BIN / "create-idea-sandbox.py"), "pq", "an idea"], env=self.env,
                           capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("switch record", r.stdout + r.stderr)

    def test_onboard_refuses_a_folder_inside_a_recorded_one_before_writing(self):
        inner = self.a / "inner"
        r = subprocess.run(["bash", str(BIN / "onboard-project.sh"), "--no-remote", str(inner)], env=self.env,
                           capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(inner.exists(), r.stdout + r.stderr)

    def test_uninstall_refuses_when_the_records_cant_be_listed(self):
        got = self.run_py("""
            import importlib.util
            spec = importlib.util.spec_from_file_location("uninstall", os.path.join(sys.argv[1], "uninstall.py"))
            u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)
            switch_state.listing = lambda state=None: (_ for _ in ()).throw(PermissionError(1, "denied"))
            out["why"] = u.switch_records_refusal()
        """)
        self.assertIn("can't be listed", got["why"])

    def test_doctor_names_a_leftover_rebuilding_record(self):
        (self.reg / "pa.yaml").unlink()
        self.entry("pb")
        got = self.run_py(f"""
            rec('pa', {str(self.a)!r}, state="rebuilding")
            registry.refresh()
            from importlib.machinery import SourceFileLoader
            import importlib.util
            loader = SourceFileLoader("agenthub_cli", os.path.join(sys.argv[1], "agenthub"))
            spec = importlib.util.spec_from_loader("agenthub_cli", loader)
            m = importlib.util.module_from_spec(spec); loader.exec_module(m)
            rows = []
            m.doctor_switch_records(lambda level, text, fix=None: rows.append([level, text]))
            out["rows"] = rows
        """)
        self.assertTrue([r for r in got["rows"] if "never finished" in r[1]], got)

    def test_a_runtime_folder_made_after_the_rebuild_is_the_same_folder(self):
        self.entry("pa", extra="runtime: {}\n")
        (self.a / ".git").mkdir()
        got = self.run_py(f"""
            import git_broker
            rec('pa', {str(self.a)!r}, {str(self.svc / 'pa')!r})
            os.makedirs({str(self.svc / 'pa')!r})
            out["state"] = git_broker.switch_state("pa")
        """)
        self.assertEqual(got["state"], "rebuilt")

    def test_a_publish_that_doesnt_happen_inside_refresh(self):
        """publish_switch returns None when _refresh returns normally without publishing (here: wrong_registry)."""
        self.run_py("registry.refresh()")
        (self.reg / "pa.yaml").unlink()   # a registry with no files: an index with projects isn't rebuilt from it
        got = self.run_py("""
            import git_rebuild_write as w
            out["code"] = w.off_command("pa", ask=lambda q: "y", render=lambda p: 0)
            out["kept"] = switch_state.read("pa") is not None
        """)
        self.assertEqual(got, {"code": 1, "kept": True})

    def test_upgrade_idea_rename_refuses_a_recorded_name(self):
        r = subprocess.run([sys.executable, str(BIN / "upgrade-idea.py"), "pa", "--rename", "pq", "--json"],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("switch record", r.stdout + r.stderr)

    def test_roster_fallback_disables_an_overlapping_entry(self):
        self.entry("pb", ws=self.a / "x", on=False)
        got = self.run_py("""out["pb"] = hubconf.roster_projects()["pb"]""")
        self.assertEqual(got["pb"]["disabled"], {"overlaps": ["pa"]})
        self.assertEqual(got["pb"]["paths"], {})


class Backups(unittest.TestCase):
    def test_a_backup_leaves_the_record_out_and_a_restore_drops_one(self):
        import backup
        import hubconf
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="swb")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with mock.patch.object(hubconf, "STATE", tmp / "state"), \
                mock.patch.object(backup, "owner_included", lambda: [tmp / "state"]):
            self.assertIn(f"{tmp / 'state'}/git-broker/*/switch.json", backup.switch_excludes())
        # restic refuses --include and --exclude together: never both
        self.assertEqual(backup.restore_args("/r")[-2:], ["--exclude", "**/git-broker/*/switch.json"])
        self.assertNotIn("--exclude", backup.restore_args("/r", "x"))
        # with --include, the records it brought are removed afterwards: only new ones, never in the live state
        tgt = tmp / "restored"
        old = tgt / "a" / "git-broker" / "pa" / "switch.json"
        old.parent.mkdir(parents=True)
        old.write_text("{}")
        before = backup.switch_records_under(tgt)
        new = tgt / "b" / "git-broker" / "pb" / "switch.json"
        new.parent.mkdir(parents=True)
        new.write_text("{}")
        (new.parent / "repos.json").write_text("{}")
        with mock.patch.object(hubconf, "STATE", tmp / "state"):
            self.assertEqual(backup.restored_records(tgt, before), [new])
        self.assertTrue(old.exists() and (new.parent / "repos.json").exists())
        new.write_text("{}")
        with mock.patch.object(hubconf, "STATE", tgt / "b"):   # a target holding the live state: nothing removed
            self.assertEqual(backup.restored_records(tgt, before), [])

    @unittest.skipUnless(shutil.which("restic"), "needs restic")
    def test_restic_takes_the_arguments(self):
        import backup
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="swr")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        src = tmp / "src"
        (src / "git-broker" / "pa").mkdir(parents=True)
        (src / "git-broker" / "pa" / "switch.json").write_text("{}")
        (src / "git-broker" / "pa" / "repos.json").write_text("{}")
        env = {**os.environ, "RESTIC_REPOSITORY": str(tmp / "repo"), "RESTIC_PASSWORD": "test",
               "RESTIC_CACHE_DIR": str(tmp / "cache")}
        run = lambda *a: subprocess.run(["restic", "--quiet", *a], env=env, capture_output=True, text=True)
        self.assertEqual(run("init").returncode, 0)
        self.assertEqual(run("backup", str(src)).returncode, 0)
        for include, dest in ((None, tmp / "d1"), (str(src / "git-broker"), tmp / "d2")):
            r = run(*backup.restore_args(str(dest), include))
            self.assertEqual(r.returncode, 0, r.stderr)
            got = backup.switch_records_under(dest)
            if include:   # restored, then taken out by the command
                self.assertEqual(len(got), 1)
                backup.restored_records(dest, set())
                got = backup.switch_records_under(dest)
            self.assertEqual(got, set(), include)
            self.assertTrue(list(dest.rglob("repos.json")), include)


class Accessor(unittest.TestCase):
    def test_every_reader_of_rebuilt_goes_through_switch_state(self):
        """"Is this project rebuilt?" is asked only through git_broker.switch_state (or rebuilt_at); the broker's
        repos.json is read for which repos it owns, never for that question, outside the files that keep it."""
        keepers = {"git_broker.py", "git_rebuild_write.py", "agenthub"}
        bad = []
        for f in sorted(BIN.iterdir()):
            if not f.is_file() or f.suffix not in ("", ".py") or f.name == "switch_state.py":
                continue
            try:
                text = f.read_text()
            except UnicodeDecodeError:
                continue
            if "git_broker.rebuilt(" in text or "def rebuilt(" in text:
                bad.append(f"{f.name}: rebuilt()")
            code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
            if ("repos_file(" in code or "repos.json\"" in code or "'repos.json" in code) and f.name not in keepers:
                bad.append(f"{f.name}: reads repos.json")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
